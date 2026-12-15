"""FastAPI webhook server with Meta HMAC-SHA256 verification and non-blocking message handling."""

from __future__ import annotations

import asyncio
from contextlib import asynccontextmanager
from typing import Any

import httpx
from fastapi import BackgroundTasks, FastAPI, Header, HTTPException, Query, Request
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from adapters.base_channel import OutgoingMessage
from adapters.meta_cloud_adapter import MetaCloudAdapter, mask_phone
from config import Settings
from core.ai_engine import ConversationalAIEngine
from core.catalog_manager import CatalogManager
from core.database import DatabaseManager
from core.orchestrator import MessageOrchestrator, SlidingWindowRateLimiter
from utils.logger import setup_logger


MAX_WEBHOOK_BODY_BYTES = 256 * 1024  # 256 KB hard cap against RAM DoS


class MetaWebhookPayload(BaseModel):
    """Validated top-level schema for Meta WhatsApp Cloud API webhook events."""

    model_config = ConfigDict(extra="allow")

    object: str = Field(..., min_length=1)
    entry: list[dict[str, Any]] = Field(default_factory=list)


def create_app(
    settings: Settings | None = None,
    db: DatabaseManager | None = None,
    catalog_manager: CatalogManager | None = None,
    ai_engine: ConversationalAIEngine | None = None,
    orchestrator: MessageOrchestrator | None = None,
    meta_adapter: MetaCloudAdapter | None = None,
    enable_file_logging: bool = True,
) -> FastAPI:
    """Application factory enabling clean dependency injection and fail-closed security."""
    cfg = settings or Settings.from_env()
    cfg.validate_server_security()

    logger = setup_logger(
        name="whatsapp_concierge.api",
        log_dir=cfg.log_dir if enable_file_logging else None,
        level=cfg.log_level,
        enable_console=True,
    )

    owns_db = db is None
    database = db or DatabaseManager(cfg.db_path)
    catalog = catalog_manager or CatalogManager(database, currency=cfg.currency)
    catalog.ensure_seeded(cfg.sample_catalog_path)

    engine = ai_engine or ConversationalAIEngine(
        catalog_manager=catalog,
        api_key=cfg.gemini_api_key,
        model_name=cfg.gemini_model,
        business_name=cfg.business_name,
        currency=cfg.currency,
        max_output_tokens=cfg.gemini_max_output_tokens,
        timeout_seconds=cfg.gemini_timeout_seconds,
        max_message_chars=cfg.max_message_chars,
        logger=logger,
    )

    rate_limiter = SlidingWindowRateLimiter(
        max_messages=cfg.rate_limit_max_messages,
        window_seconds=cfg.rate_limit_window_seconds,
    )

    orch = orchestrator or MessageOrchestrator(
        db=database,
        catalog_manager=catalog,
        ai_engine=engine,
        handoff_keywords=cfg.handoff_keywords,
        rate_limiter=rate_limiter,
        history_window_size=cfg.history_window_size,
        max_message_chars=cfg.max_message_chars,
        logger=logger,
    )

    adapter = meta_adapter or MetaCloudAdapter(
        verify_token=cfg.whatsapp_verify_token,
        app_secret=cfg.whatsapp_app_secret,
        access_token=cfg.whatsapp_access_token,
        phone_number_id=cfg.whatsapp_phone_number_id,
        api_version=cfg.whatsapp_api_version,
        enforce_strict_security=cfg.is_production,
        logger=logger,
    )

    @asynccontextmanager
    async def lifespan(application: FastAPI):
        application.state.http_client = httpx.AsyncClient(timeout=adapter.timeout_seconds)
        try:
            yield
        finally:
            await application.state.http_client.aclose()
            if owns_db:
                database.close()

    docs_url = None if cfg.is_production else "/docs"
    redoc_url = None if cfg.is_production else "/redoc"
    openapi_url = None if cfg.is_production else "/openapi.json"

    app = FastAPI(
        title=f"{cfg.business_name} — WhatsApp AI Concierge API",
        version="1.1.0",
        description="Modular WhatsApp customer support & sales automation webhook server.",
        docs_url=docs_url,
        redoc_url=redoc_url,
        openapi_url=openapi_url,
        lifespan=lifespan,
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.catalog_manager = catalog
    app.state.orchestrator = orch
    app.state.meta_adapter = adapter
    app.state.http_client = None

    @app.get("/health")
    async def health_check() -> dict[str, Any]:
        if cfg.is_production:
            return {"status": "ok"}
        catalog_items = await asyncio.to_thread(database.count_catalog_items)
        return {
            "status": "ok",
            "business_name": cfg.business_name,
            "ai_engine": "gemini" if engine.is_gemini_enabled else "fallback_local",
            "catalog_items": catalog_items,
        }

    @app.get("/webhook", response_class=PlainTextResponse)
    async def verify_webhook(
        hub_mode: str | None = Query(default=None, alias="hub.mode"),
        hub_verify_token: str | None = Query(default=None, alias="hub.verify_token"),
        hub_challenge: str | None = Query(default=None, alias="hub.challenge"),
    ) -> PlainTextResponse:
        challenge = adapter.verify_webhook(
            mode=hub_mode,
            token=hub_verify_token,
            challenge=hub_challenge,
        )
        if challenge is None:
            logger.warning("Webhook verification failed for mode=%s", hub_mode)
            raise HTTPException(status_code=403, detail="Webhook verification failed.")
        logger.info("Webhook verified successfully.")
        return PlainTextResponse(content=challenge, status_code=200)

    async def _dispatch_outbound(outgoing: OutgoingMessage) -> None:
        try:
            http_client = getattr(app.state, "http_client", None)
            if http_client is not None:
                await adapter.send_message_async(outgoing, client=http_client)
            else:
                await adapter.send_message_async(outgoing)
        except Exception as exc:  # pragma: no cover - network error safeguard
            logger.error(
                "Failed to dispatch outbound WhatsApp reply to %s (%s)",
                mask_phone(outgoing.user_id),
                type(exc).__name__,
            )

    @app.post("/webhook")
    async def receive_webhook(
        request: Request,
        background_tasks: BackgroundTasks,
        x_hub_signature_256: str | None = Header(default=None, alias="X-Hub-Signature-256"),
    ) -> dict[str, Any]:
        # Hard body size limit before buffering to prevent RAM exhaustion DoS
        content_length_hdr = request.headers.get("content-length")
        if content_length_hdr:
            try:
                if int(content_length_hdr) > MAX_WEBHOOK_BODY_BYTES:
                    raise HTTPException(status_code=413, detail="Webhook payload too large.")
            except ValueError:
                raise HTTPException(status_code=400, detail="Invalid Content-Length header.")

        chunks: list[bytes] = []
        total_bytes = 0
        async for chunk in request.stream():
            total_bytes += len(chunk)
            if total_bytes > MAX_WEBHOOK_BODY_BYTES:
                raise HTTPException(status_code=413, detail="Webhook payload too large.")
            chunks.append(chunk)
        raw_body = b"".join(chunks)

        # Fail-closed HMAC-SHA256 verification for every incoming webhook POST
        if not adapter.app_secret:
            logger.error("Rejected POST /webhook: WHATSAPP_APP_SECRET is not configured.")
            raise HTTPException(
                status_code=403,
                detail="Webhook signature verification is not configured.",
            )
        if not adapter.verify_signature(raw_body, x_hub_signature_256):
            logger.warning("Rejected POST /webhook with missing or invalid X-Hub-Signature-256.")
            raise HTTPException(status_code=403, detail="Invalid webhook signature.")

        try:
            validated_payload = MetaWebhookPayload.model_validate_json(raw_body)
        except ValidationError as exc:
            logger.warning("Rejected malformed webhook payload: %s", exc.error_count())
            raise HTTPException(status_code=422, detail="Invalid webhook payload structure.") from exc

        incoming_messages = adapter.receive_message(validated_payload.model_dump())
        if not incoming_messages:
            return {"status": "ignored", "processed_count": 0}

        processed_count = 0
        for incoming in incoming_messages:
            # Idempotency / deduplication on Meta's wamid
            if incoming.message_id:
                is_new = await asyncio.to_thread(
                    database.register_webhook_message,
                    incoming.message_id,
                )
                if not is_new:
                    logger.info("Skipping duplicate webhook message_id=%s", incoming.message_id)
                    continue

            # Offload blocking SQLite + Gemini execution from the asyncio event loop
            result = await asyncio.to_thread(
                orch.process_message,
                user_id=incoming.user_id,
                text=incoming.text,
                channel=incoming.channel,
                customer_name=incoming.customer_name,
            )
            processed_count += 1

            # Avoid dispatching outbound replies for throttled burst requests
            if result.status == "rate_limited":
                continue

            outgoing = OutgoingMessage(
                user_id=result.user_id,
                text=result.reply,
                metadata={
                    "intent": result.intent,
                    "engine_used": result.engine_used,
                    "status": result.status,
                    "lead_id": result.lead_id,
                },
            )
            background_tasks.add_task(_dispatch_outbound, outgoing)

        return {
            "status": "ok",
            "processed_count": processed_count,
        }

    return app
