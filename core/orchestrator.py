"""Message orchestrator: rate limiting, intent detection, handoff routing, and lead capture."""

from __future__ import annotations

import logging
import re
import time
from collections import defaultdict, deque
from dataclasses import dataclass, field
from typing import Callable

from core.ai_engine import CATALOG_TRIGGERS, GREETING_TRIGGERS, ConversationalAIEngine
from core.catalog_manager import CatalogManager, normalize_text
from core.database import DatabaseManager

PURCHASE_TRIGGERS: tuple[str, ...] = (
    "comprar",
    "quiero comprar",
    "me llevo",
    "reservar",
    "pedir",
    "hacer pedido",
    "ordenar",
    "encargar",
    "cotizar",
    "buy",
    "order",
)

FAQ_TRIGGERS: tuple[str, ...] = (
    "horario",
    "horarios",
    "abierto",
    "pago",
    "pagos",
    "pagar",
    "tarjeta",
    "transferencia",
    "paypal",
    "envio",
    "envios",
    "delivery",
    "domicilio",
    "garantia",
    "devolucion",
    "ubicacion",
    "direccion",
    "sucursal",
)

RESUME_TRIGGERS: tuple[str, ...] = (
    "/reanudar",
    "/resume",
    "volver al bot",
    "reactivar bot",
    "reanudar bot",
)


@dataclass
class OrchestratorResult:
    """Complete outcome of processing a single incoming customer message."""

    reply: str
    user_id: str
    conversation_id: int
    status: str
    intent: str
    engine_used: str
    handoff_triggered: bool = False
    lead_created: bool = False
    lead_id: int | None = None
    matched_skus: list[str] = field(default_factory=list)


class SlidingWindowRateLimiter:
    """In-memory per-user sliding window rate limiter."""

    def __init__(
        self,
        max_messages: int = 10,
        window_seconds: int = 60,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        self._time_fn = time_fn or time.monotonic
        self._buckets: dict[str, deque[float]] = defaultdict(deque)

    def allow(self, user_id: str) -> bool:
        """Return True if `user_id` is within rate limits, False if throttled."""
        now = self._time_fn()
        bucket = self._buckets[user_id]
        cutoff = now - self.window_seconds
        while bucket and bucket[0] <= cutoff:
            bucket.popleft()
        if len(bucket) >= self.max_messages:
            return False
        bucket.append(now)
        return True

    def reset(self, user_id: str | None = None) -> None:
        """Clear rate-limit counters for one user or all users."""
        if user_id is None:
            self._buckets.clear()
        else:
            self._buckets.pop(user_id, None)


class MessageOrchestrator:
    """Coordinates persistence, rate-limiting, intent classification, handoff, and AI responses."""

    def __init__(
        self,
        db: DatabaseManager,
        catalog_manager: CatalogManager,
        ai_engine: ConversationalAIEngine,
        handoff_keywords: tuple[str, ...] = ("asesor", "humano", "soporte"),
        rate_limiter: SlidingWindowRateLimiter | None = None,
        history_window_size: int = 10,
        logger: logging.Logger | None = None,
    ) -> None:
        self.db = db
        self.catalog_manager = catalog_manager
        self.ai_engine = ai_engine
        self.handoff_keywords = tuple(normalize_text(kw).strip() for kw in handoff_keywords if kw.strip())
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self.history_window_size = history_window_size
        self.logger = logger or logging.getLogger("whatsapp_concierge")

    def process_message(
        self,
        user_id: str,
        text: str,
        channel: str = "cli",
        customer_name: str | None = None,
    ) -> OrchestratorResult:
        """Process an incoming user message end-to-end and return the structured result."""
        clean_text = (text or "").strip()
        conversation = self.db.get_or_create_conversation(
            user_id=user_id,
            channel=channel,
            customer_name=customer_name,
        )
        conv_id = int(conversation["id"])

        # 1. Rate limiting check
        if not self.rate_limiter.allow(user_id):
            self.logger.warning("Rate limit exceeded for user_id=%s on channel=%s", user_id, channel)
            return OrchestratorResult(
                reply=(
                    "⏳ Has enviado demasiados mensajes en poco tiempo. "
                    "Por favor espera unos segundos antes de volver a escribir."
                ),
                user_id=user_id,
                conversation_id=conv_id,
                status="rate_limited",
                intent="rate_limited",
                engine_used="system_rule",
            )

        if not clean_text:
            return OrchestratorResult(
                reply="Recibí un mensaje vacío. ¿En qué producto o consulta puedo ayudarte?",
                user_id=user_id,
                conversation_id=conv_id,
                status=conversation["status"],
                intent="general",
                engine_used="system_rule",
            )

        # Fetch prior history before storing the new turn so LLM prompt avoids duplicating it
        prior_history = self.db.get_recent_messages(conv_id, limit=self.history_window_size)

        # 2. Check if conversation is paused awaiting human handoff
        if conversation["status"] == "needs_human_handoff":
            if self._is_resume_request(clean_text):
                self.db.add_message(conv_id, "user", clean_text, intent="resume_bot")
                self.db.update_conversation_status(user_id, "active", handoff_reason=None)
                reply = (
                    "✅ He reactivado el asistente virtual automático. "
                    "¿En qué te puedo ayudar ahora?"
                )
                self.db.add_message(conv_id, "assistant", reply, intent="resume_bot", engine_used="system_rule")
                return OrchestratorResult(
                    reply=reply,
                    user_id=user_id,
                    conversation_id=conv_id,
                    status="active",
                    intent="resume_bot",
                    engine_used="system_rule",
                )

            self.db.add_message(conv_id, "user", clean_text, intent="human_handoff_pending")
            reply = (
                "👨‍💼 Tu conversación ya está asignada a un asesor humano y las respuestas automáticas "
                "están pausadas. En breve te atenderemos. Si prefieres volver con el bot, escribe **'/reanudar'**."
            )
            self.db.add_message(
                conv_id, "assistant", reply, intent="human_handoff_pending", engine_used="system_rule"
            )
            return OrchestratorResult(
                reply=reply,
                user_id=user_id,
                conversation_id=conv_id,
                status="needs_human_handoff",
                intent="human_handoff_pending",
                engine_used="system_rule",
                handoff_triggered=False,
            )

        # 3. Detect human handoff escalation keywords
        matched_handoff_kw = self._detect_handoff_keyword(clean_text)
        if matched_handoff_kw is not None:
            self.db.add_message(conv_id, "user", clean_text, intent="human_handoff")
            reason = f"Keyword detected: {matched_handoff_kw}"
            self.db.update_conversation_status(
                user_id=user_id,
                status="needs_human_handoff",
                handoff_reason=reason,
            )
            reply = (
                "🤝 Entendido. He escalado tu conversación a un **asesor humano** y pausado las respuestas "
                "automáticas para que puedan atenderte personalmente. "
                "(Si deseas volver al asistente automático en cualquier momento, escribe **'/reanudar'**)."
            )
            self.db.add_message(
                conv_id, "assistant", reply, intent="human_handoff", engine_used="system_rule"
            )
            self.logger.info("Escalated user_id=%s to human handoff (%s)", user_id, reason)
            return OrchestratorResult(
                reply=reply,
                user_id=user_id,
                conversation_id=conv_id,
                status="needs_human_handoff",
                intent="human_handoff",
                engine_used="system_rule",
                handoff_triggered=True,
            )

        # 4. Classify intent and store incoming user message
        intent = self.detect_intent(clean_text)
        self.db.add_message(conv_id, "user", clean_text, intent=intent)

        # 5. Generate AI or deterministic fallback response
        ai_response = self.ai_engine.generate_response(
            user_message=clean_text,
            history=prior_history,
            customer_name=conversation.get("customer_name") or customer_name,
            intent=intent,
        )

        # 6. Automatic lead capture on purchase intent
        lead_id: int | None = None
        if intent == "purchase":
            lead_id = self._capture_lead_from_message(
                conversation_id=conv_id,
                user_id=user_id,
                customer_name=conversation.get("customer_name") or customer_name,
                text=clean_text,
                matched_skus=ai_response.matched_skus,
            )

        # 7. Persist assistant reply
        self.db.add_message(
            conv_id,
            "assistant",
            ai_response.text,
            intent=ai_response.intent,
            engine_used=ai_response.engine,
        )

        self.logger.info(
            "Processed message user_id=%s channel=%s intent=%s engine=%s lead_id=%s",
            user_id,
            channel,
            ai_response.intent,
            ai_response.engine,
            lead_id,
        )

        return OrchestratorResult(
            reply=ai_response.text,
            user_id=user_id,
            conversation_id=conv_id,
            status="active",
            intent=ai_response.intent,
            engine_used=ai_response.engine,
            handoff_triggered=False,
            lead_created=lead_id is not None,
            lead_id=lead_id,
            matched_skus=ai_response.matched_skus,
        )

    def _detect_handoff_keyword(self, text: str) -> str | None:
        norm = normalize_text(text)
        for kw in self.handoff_keywords:
            if re.search(rf"\b{re.escape(kw)}\b", norm):
                return kw
        return None

    @staticmethod
    def _is_resume_request(text: str) -> bool:
        stripped = text.strip().lower()
        norm = normalize_text(text).strip()
        return stripped in RESUME_TRIGGERS or any(trigger in norm for trigger in RESUME_TRIGGERS)

    def detect_intent(self, text: str) -> str:
        """Lightweight rule-based intent detector for analytics, routing, and lead capture."""
        norm = normalize_text(text).strip()
        if any(trigger in norm for trigger in PURCHASE_TRIGGERS):
            return "purchase"
        if any(trigger in norm for trigger in FAQ_TRIGGERS):
            return "faq"
        if any(trigger in norm for trigger in CATALOG_TRIGGERS):
            matched_products = self.catalog_manager.search(text, item_type="product", limit=1, min_score=1.5)
            return "product_inquiry" if matched_products else "catalog"
        if any(norm == g or norm.startswith(f"{g} ") for g in GREETING_TRIGGERS):
            return "greeting"
        matched_products = self.catalog_manager.search(text, item_type="product", limit=1, min_score=0.9)
        if matched_products:
            return "product_inquiry"
        return "general"

    @staticmethod
    def _extract_quantity(text: str) -> int:
        match = re.search(r"\b(\d{1,2})\b", text)
        if match:
            qty = int(match.group(1))
            if 1 <= qty <= 50:
                return qty
        return 1

    def _capture_lead_from_message(
        self,
        conversation_id: int,
        user_id: str,
        customer_name: str | None,
        text: str,
        matched_skus: list[str],
    ) -> int:
        product = self.catalog_manager.get_by_sku(matched_skus[0]) if matched_skus else None
        quantity = self._extract_quantity(text)
        estimated_total = round(float(product["price"]) * quantity, 2) if product else 0.0
        status = "new" if (product and product.get("stock", 0) > 0) else "waitlist"
        return self.db.create_lead(
            conversation_id=conversation_id,
            user_id=user_id,
            customer_name=customer_name,
            interested_sku=product["sku"] if product else None,
            product_name=product["name"] if product else "Consulta general de compra",
            quantity=quantity,
            estimated_total=estimated_total,
            notes=text,
            status=status,
        )
