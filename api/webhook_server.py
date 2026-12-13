"""FastAPI webhook server with Meta token verification and asynchronous message handling."""

from __future__ import annotations

from typing import Any

from fastapi import BackgroundTasks, FastAPI, HTTPException, Query
from fastapi.responses import PlainTextResponse

from adapters.base_channel import OutgoingMessage
from adapters.meta_cloud_adapter import MetaCloudAdapter
from config import Settings
from core.ai_engine import ConversationalAIEngine
from core.catalog_manager import CatalogManager
from core.database import DatabaseManager
from core.orchestrator import MessageOrchestrator, SlidingWindowRateLimiter
from utils.logger import setup_logger


def create_app(
    settings: Settings | None = None,
    db: DatabaseManager | None = None,
    catalog_manager: CatalogManager | None = None,
    ai_engine: ConversationalAIEngine | None = None,
    orchestrator: MessageOrchestrator | None = None,
    meta_adapter: MetaCloudAdapter | None = None,
    enable_file_logging: bool = True,
) -> FastAPI:
    """Application factory enabling clean dependency injection for production and tests."""
    cfg = settings or Settings.from_env()
    logger = setup_logger(
        name="whatsapp_concierge.api",
        log_dir=cfg.log_dir if enable_file_logging else None,
        level=cfg.log_level,
        enable_console=True,
    )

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
        logger=logger,
    )

    adapter = meta_adapter or MetaCloudAdapter(
        verify_token=cfg.whatsapp_verify_token,
        access_token=cfg.whatsapp_access_token,
        phone_number_id=cfg.whatsapp_phone_number_id,
        api_version=cfg.whatsapp_api_version,
        logger=logger,
    )

    app = FastAPI(
        title=f"{cfg.business_name} — WhatsApp AI Concierge API",
        version="1.0.0",
        description="Modular WhatsApp customer support & sales automation webhook server.",
    )
    app.state.settings = cfg
    app.state.db = database
    app.state.catalog_manager = catalog
    app.state.orchestrator = orch
    app.state.meta_adapter = adapter

    @app.get("/health")
    async def health_check() -> dict[str, Any]:
        return {
            "status": "ok",
            "business_name": cfg.business_name,
            "ai_engine": "gemini" if engine.is_gemini_enabled else "fallback_local",
            "catalog_items": database.count_catalog_items(),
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
            await adapter.send_message_async(outgoing)
        except Exception as exc:  # pragma: no cover - network error safeguard
            logger.error("Failed to dispatch outbound WhatsApp reply to %s: %s", outgoing.user_id, exc)

    @app.post("/webhook")
    async def receive_webhook(
        payload: dict[str, Any],
        background_tasks: BackgroundTasks,
    ) -> dict[str, Any]:
        incoming_messages = adapter.receive_message(payload)
        if not incoming_messages:
            return {"status": "ignored", "processed_count": 0, "results": []}

        processed_results: list[dict[str, Any]] = []
        for incoming in incoming_messages:
            result = orch.process_message(
                user_id=incoming.user_id,
                text=incoming.text,
                channel=incoming.channel,
                customer_name=incoming.customer_name,
            )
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
            processed_results.append(
                {
                    "user_id": result.user_id,
                    "conversation_id": result.conversation_id,
                    "status": result.status,
                    "intent": result.intent,
                    "engine_used": result.engine_used,
                    "handoff_triggered": result.handoff_triggered,
                    "lead_created": result.lead_created,
                    "lead_id": result.lead_id,
                    "reply": result.reply,
                }
            )

        return {
            "status": "received",
            "processed_count": len(processed_results),
            "results": processed_results,
        }

    return app
