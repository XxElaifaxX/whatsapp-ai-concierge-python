"""Message orchestrator: rate limiting, intent detection, handoff routing, and lead capture."""

from __future__ import annotations

import logging
import re
import threading
import time
from collections import OrderedDict, deque
from dataclasses import dataclass, field
from typing import Callable

from adapters.meta_cloud_adapter import mask_phone
from core.ai_engine import (
    CATALOG_TRIGGERS,
    DEFAULT_MAX_MESSAGE_CHARS,
    GREETING_TRIGGERS,
    ConversationalAIEngine,
    sanitize_customer_name,
    sanitize_user_message,
)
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

# Spec/model patterns that should never be mistaken for purchase quantities
_SPEC_NUMBER_RE = re.compile(
    r"\b(?:"
    r"\d+(?:[.,]\d+)?\s*(?:k|w|gb|tb|mb|hz|ghz|mhz|mm|cm|ml|g|kg|mah|v|a|p|%|in|pulgadas?)\b|"
    r"(?:pro|air|max|plus|ultra|mini|gen|mk|serie|series|modelo|model|usb|hdmi|bt|wifi)\s*[-#]?\s*\d+\b|"
    r"v\d+\b"
    r")",
    re.IGNORECASE,
)

_EXPLICIT_QTY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(r"\b(\d{1,2})\s*(?:unidades?|uds?\.?|piezas?|pzas?\.?|equipos?|cajas?|paquetes?)\b", re.IGNORECASE),
    re.compile(r"\b(?:x|por)\s*(\d{1,2})\b|\b(\d{1,2})\s*x\b", re.IGNORECASE),
    re.compile(
        r"\b(?:comprar|quiero|llevo|pedir|ordenar|reservar|encargar|cotizar|dame|necesito|buy|order)\s+(\d{1,2})\b",
        re.IGNORECASE,
    ),
)


def _matches_any_trigger(normalized_text: str, triggers: tuple[str, ...]) -> bool:
    """Match triggers on whole word boundaries so 'despedir' does not match 'pedir'."""
    for trigger in triggers:
        if re.search(rf"\b{re.escape(trigger)}\b", normalized_text):
            return True
    return False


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
    """Thread-safe, memory-bounded per-user sliding window rate limiter."""

    def __init__(
        self,
        max_messages: int = 10,
        window_seconds: int = 60,
        max_tracked_users: int = 10_000,
        time_fn: Callable[[], float] | None = None,
    ) -> None:
        self.max_messages = max_messages
        self.window_seconds = window_seconds
        self.max_tracked_users = max(1, int(max_tracked_users))
        self._time_fn = time_fn or time.monotonic
        self._lock = threading.Lock()
        self._buckets: OrderedDict[str, deque[float]] = OrderedDict()

    def _evict_if_needed(self, cutoff: float) -> None:
        if len(self._buckets) < self.max_tracked_users:
            return
        # First drop expired buckets
        stale_keys = [
            uid
            for uid, b in self._buckets.items()
            if not b or b[-1] <= cutoff
        ]
        for key in stale_keys:
            self._buckets.pop(key, None)
        # If still at capacity, evict least-recently-used entries
        while len(self._buckets) >= self.max_tracked_users:
            self._buckets.popitem(last=False)

    def allow(self, user_id: str) -> bool:
        """Return True if `user_id` is within rate limits, False if throttled."""
        now = self._time_fn()
        cutoff = now - self.window_seconds
        with self._lock:
            bucket = self._buckets.get(user_id)
            if bucket is None:
                self._evict_if_needed(cutoff)
                bucket = deque()
                self._buckets[user_id] = bucket
            else:
                self._buckets.move_to_end(user_id)

            while bucket and bucket[0] <= cutoff:
                bucket.popleft()
            if len(bucket) >= self.max_messages:
                return False
            bucket.append(now)
            return True

    def reset(self, user_id: str | None = None) -> None:
        """Clear rate-limit counters for one user or all users."""
        with self._lock:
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
        max_message_chars: int = DEFAULT_MAX_MESSAGE_CHARS,
        logger: logging.Logger | None = None,
    ) -> None:
        self.db = db
        self.catalog_manager = catalog_manager
        self.ai_engine = ai_engine
        self.handoff_keywords = tuple(normalize_text(kw).strip() for kw in handoff_keywords if kw.strip())
        self.rate_limiter = rate_limiter or SlidingWindowRateLimiter()
        self.history_window_size = history_window_size
        self.max_message_chars = max(64, int(max_message_chars))
        self.logger = logger or logging.getLogger("whatsapp_concierge")

    def process_message(
        self,
        user_id: str,
        text: str,
        channel: str = "cli",
        customer_name: str | None = None,
    ) -> OrchestratorResult:
        """Process an incoming user message end-to-end and return the structured result."""
        masked_uid = mask_phone(user_id)

        # 1. Rate limiting check BEFORE touching SQLite to avoid write amplification under abuse
        if not self.rate_limiter.allow(user_id):
            self.logger.warning("Rate limit exceeded for user=%s on channel=%s", masked_uid, channel)
            existing_conv = self.db.get_conversation(user_id)
            return OrchestratorResult(
                reply=(
                    "⏳ Has enviado demasiados mensajes en poco tiempo. "
                    "Por favor espera unos segundos antes de volver a escribir."
                ),
                user_id=user_id,
                conversation_id=int(existing_conv["id"]) if existing_conv else 0,
                status="rate_limited",
                intent="rate_limited",
                engine_used="system_rule",
            )

        clean_text = sanitize_user_message(text, max_chars=self.max_message_chars)
        safe_name = sanitize_customer_name(customer_name)

        conversation = self.db.get_or_create_conversation(
            user_id=user_id,
            channel=channel,
            customer_name=safe_name,
        )
        conv_id = int(conversation["id"])
        effective_name = sanitize_customer_name(conversation.get("customer_name")) or safe_name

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
            self.logger.info("Escalated user=%s to human handoff (%s)", masked_uid, reason)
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
            customer_name=effective_name,
            intent=intent,
        )

        # 6. Automatic lead capture on purchase intent
        lead_id: int | None = None
        if intent == "purchase":
            lead_id = self._capture_lead_from_message(
                conversation_id=conv_id,
                user_id=user_id,
                customer_name=effective_name,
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
            "Processed message user=%s channel=%s intent=%s engine=%s lead_id=%s",
            masked_uid,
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
        """Lightweight rule-based intent detector using word boundaries."""
        norm = normalize_text(text).strip()
        if _matches_any_trigger(norm, PURCHASE_TRIGGERS):
            return "purchase"
        if _matches_any_trigger(norm, FAQ_TRIGGERS):
            return "faq"
        if _matches_any_trigger(norm, CATALOG_TRIGGERS):
            matched_products = self.catalog_manager.search(text, item_type="product", limit=1, min_score=1.5)
            return "product_inquiry" if matched_products else "catalog"
        if any(norm == g or norm.startswith(f"{g} ") for g in GREETING_TRIGGERS):
            return "greeting"
        matched_products = self.catalog_manager.search(text, item_type="product", limit=1, min_score=0.9)
        if matched_products:
            return "product_inquiry"
        return "general"

    @staticmethod
    def _extract_quantity(
        text: str,
        product_name: str | None = None,
        product_sku: str | None = None,
    ) -> int:
        """Extract purchase quantity while ignoring numbers embedded in product names, SKUs, or specs.

        Examples:
            "quiero comprar NovaBook Pro 14" (product="NovaBook Pro 14") -> 1
            "quiero comprar 3 NovaBook Pro 14" (product="NovaBook Pro 14") -> 3
            "me llevo VisionView 27 4K" (product="VisionView 27 4K USB-C") -> 1
            "quiero comprar 2 KeyForge Mechanical 75%" -> 2
        """
        working = normalize_text(text)

        # 1. Remove SKU and matched product name (including partial multi-word suffixes with numbers)
        if product_sku:
            norm_sku = normalize_text(product_sku).strip()
            if norm_sku:
                working = re.sub(re.escape(norm_sku), " ", working)

        if product_name:
            norm_prod = normalize_text(product_name).strip()
            if norm_prod:
                # Strip exact full product name first
                working = re.sub(re.escape(norm_prod), " ", working)
                # Strip any contiguous sub-phrase containing a digit from the product name
                # e.g., for "VisionView 27 4K USB-C", also strips "visionview 27 4k" or "27 4k"
                prod_tokens = [tok for tok in norm_prod.split() if tok]
                for idx, tok in enumerate(prod_tokens):
                    if re.search(r"\d", tok):
                        # Remove "<prev_word> <num_token>" and "<num_token> <next_word>" pairs
                        if idx > 0:
                            pair_prev = f"{prod_tokens[idx - 1]} {tok}"
                            working = re.sub(rf"\b{re.escape(pair_prev)}\b", " ", working)
                        if idx + 1 < len(prod_tokens):
                            pair_next = f"{tok} {prod_tokens[idx + 1]}"
                            working = re.sub(rf"\b{re.escape(pair_next)}\b", " ", working)
                        # If the numeric token itself is alphanumeric (like "4k", "100w", "75%"), strip it
                        if not tok.isdigit():
                            working = re.sub(re.escape(tok), " ", working)

        # 2. Remove common hardware/spec tokens (100W, 4K, 75%, Pro 14, Gen 2, 16GB, etc.)
        working = _SPEC_NUMBER_RE.sub(" ", working)
        working = re.sub(r"\s+", " ", working).strip()

        # 3. Prefer explicit quantity patterns ("2 unidades", "x3", "comprar 2", etc.)
        for pattern in _EXPLICIT_QTY_PATTERNS:
            match = pattern.search(working)
            if match:
                raw_num = next((g for g in match.groups() if g), None)
                if raw_num:
                    qty = int(raw_num)
                    if 1 <= qty <= 50:
                        return qty

        # 4. Fallback to remaining standalone 1-2 digit numbers not belonging to product name/specs
        fallback_match = re.search(r"\b(\d{1,2})\b", working)
        if fallback_match:
            qty = int(fallback_match.group(1))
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
        quantity = self._extract_quantity(
            text=text,
            product_name=product["name"] if product else None,
            product_sku=product["sku"] if product else None,
        )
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
