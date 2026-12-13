"""Hybrid conversational engine: Google Gemini API with deterministic local fallback."""

from __future__ import annotations

import logging
from dataclasses import dataclass, field
from typing import Any

from core.catalog_manager import CatalogManager, normalize_text

GREETING_TRIGGERS: tuple[str, ...] = (
    "hola",
    "buenos dias",
    "buenas tardes",
    "buenas noches",
    "buenas",
    "que tal",
    "hello",
    "hi",
    "hey",
    "saludos",
)

CATALOG_TRIGGERS: tuple[str, ...] = (
    "catalogo",
    "productos",
    "que venden",
    "que tienen",
    "lista",
    "menu",
    "inventario",
    "precios",
    "disponibles",
    "ver todo",
)

FAREWELL_TRIGGERS: tuple[str, ...] = (
    "gracias",
    "muchas gracias",
    "adios",
    "hasta luego",
    "chao",
    "bye",
    "nos vemos",
)


@dataclass
class AIResponse:
    """Structured response produced by the conversational engine."""

    text: str
    engine: str  # "gemini" | "fallback_local"
    matched_skus: list[str] = field(default_factory=list)
    intent: str = "general"


class ConversationalAIEngine:
    """Generates customer support and sales replies via Gemini or deterministic local rules."""

    def __init__(
        self,
        catalog_manager: CatalogManager,
        api_key: str = "",
        model_name: str = "gemini-4-hydrogen",
        business_name: str = "NovaTech Store",
        currency: str = "USD",
        max_output_tokens: int = 600,
        genai_client: Any | None = None,
        logger: logging.Logger | None = None,
    ) -> None:
        self.catalog_manager = catalog_manager
        self.api_key = (api_key or "").strip()
        self.model_name = model_name
        self.business_name = business_name
        self.currency = currency
        self.max_output_tokens = max_output_tokens
        self.logger = logger or logging.getLogger("whatsapp_concierge")
        self._client = genai_client

        if self._client is None and self.api_key:
            self._client = self._init_gemini_client(self.api_key)

    def _init_gemini_client(self, api_key: str) -> Any | None:
        try:
            from google import genai

            return genai.Client(api_key=api_key)
        except Exception as exc:  # pragma: no cover - defensive import fallback
            self.logger.warning(
                "Could not initialize google-genai client; falling back to local mode: %s",
                exc,
            )
            return None

    @property
    def is_gemini_enabled(self) -> bool:
        """Return True when a live or injected Gemini client is ready."""
        return self._client is not None

    def generate_response(
        self,
        user_message: str,
        history: list[dict[str, Any]] | None = None,
        customer_name: str | None = None,
        intent: str = "general",
    ) -> AIResponse:
        """Generate a response using Gemini when configured, or deterministic fallback otherwise."""
        history = history or []
        matched_products = self.catalog_manager.search(user_message, item_type="product", limit=4)
        matched_skus = [item["sku"] for item in matched_products]

        if self.is_gemini_enabled:
            try:
                text = self._call_gemini(
                    user_message=user_message,
                    history=history,
                    customer_name=customer_name,
                    intent=intent,
                )
                if text:
                    return AIResponse(
                        text=text,
                        engine="gemini",
                        matched_skus=matched_skus,
                        intent=intent,
                    )
            except Exception as exc:
                self.logger.warning(
                    "Gemini API call failed (%s). Degrading gracefully to local fallback.",
                    exc,
                )

        return self._generate_local_fallback(
            user_message=user_message,
            matched_products=matched_products,
            customer_name=customer_name,
            intent=intent,
        )

    def _build_system_instruction(self, query: str, customer_name: str | None) -> str:
        catalog_context = self.catalog_manager.build_catalog_context(query)
        customer_clause = (
            f"El cliente se llama {customer_name}." if customer_name else "Aún no conoces el nombre del cliente."
        )
        return (
            f"Eres el asistente virtual oficial de atención al cliente y ventas de {self.business_name} en WhatsApp.\n"
            f"{customer_clause}\n\n"
            "REGLAS ESTRICTAS (OBLIGATORIAS):\n"
            "1. Responde de forma cordial, clara y concisa (ideal para lectura rápida en WhatsApp).\n"
            "2. NUNCA inventes precios, productos, descuentos ni cantidades de stock. Usa ÚNICAMENTE los datos exactos del catálogo adjunto.\n"
            "3. Si un producto tiene stock 0, informa explícitamente que está agotado y sugiere una alternativa disponible si existe.\n"
            "4. Si el cliente pregunta por algo que no figura en el catálogo ni en las políticas, indícalo con transparencia y ofrece escribir 'asesor' para atención humana.\n"
            "5. Si el cliente expresa intención de compra, confirma el producto, su precio exacto y stock disponible, e indica que su solicitud de pedido fue registrada para confirmación.\n\n"
            f"{catalog_context}"
        )

    @staticmethod
    def _format_conversation_input(history: list[dict[str, Any]], user_message: str) -> str:
        if not history:
            return user_message

        lines = ["Historial reciente de la conversación:"]
        for msg in history:
            role_label = "Cliente" if msg.get("role") == "user" else "Asistente"
            lines.append(f"{role_label}: {msg.get('content', '')}")
        lines.append(f"Cliente: {user_message}")
        lines.append("Asistente:")
        return "\n".join(lines)

    def _call_gemini(
        self,
        user_message: str,
        history: list[dict[str, Any]],
        customer_name: str | None,
        intent: str,
    ) -> str:
        system_instruction = self._build_system_instruction(user_message, customer_name)
        prompt_input = self._format_conversation_input(history, user_message)

        interaction = self._client.interactions.create(
            model=self.model_name,
            system_instruction=system_instruction,
            input=prompt_input,
            generation_config={"max_output_tokens": self.max_output_tokens},
        )
        output_text = getattr(interaction, "output_text", None)
        return (output_text or "").strip()

    def _generate_local_fallback(
        self,
        user_message: str,
        matched_products: list[dict[str, Any]],
        customer_name: str | None,
        intent: str,
    ) -> AIResponse:
        norm_msg = normalize_text(user_message).strip()
        greeting_prefix = f"¡Hola, {customer_name}!" if customer_name else "¡Hola!"

        # 1. Explicit FAQ match when query is about policies/hours/shipping/payments
        matched_faqs = self.catalog_manager.search(user_message, item_type="faq", limit=2, min_score=0.8)
        if intent == "faq" or (matched_faqs and not matched_products):
            best_faq = matched_faqs[0] if matched_faqs else None
            if best_faq is not None:
                return AIResponse(
                    text=(
                        f"ℹ️ **{best_faq['name']}**\n"
                        f"{best_faq['description']}\n\n"
                        "¿Deseas consultar algún producto de nuestro catálogo?"
                    ),
                    engine="fallback_local",
                    matched_skus=[best_faq["sku"]],
                    intent="faq",
                )

        # 2. Catalog overview request
        if intent == "catalog" or (
            any(trigger in norm_msg for trigger in CATALOG_TRIGGERS) and not matched_products
        ):
            products = self.catalog_manager.list_products()
            lines = [f"📦 **Catálogo actual de {self.business_name} ({self.currency}):**"]
            for prod in products:
                stock_txt = f"Stock: {prod['stock']}" if prod["stock"] > 0 else "Agotado"
                lines.append(
                    f"• **{prod['name']}** (`{prod['sku']}`) — ${prod['price']:.2f} {self.currency} ({stock_txt})"
                )
            lines.append(
                "\nIndícame el nombre o SKU del producto que te interesa, o escribe *'quiero comprar <producto>'* para registrar tu pedido."
            )
            return AIResponse(
                text="\n".join(lines),
                engine="fallback_local",
                matched_skus=[p["sku"] for p in products],
                intent="catalog",
            )

        # 3. Matched products (price, stock, specs, or purchase intent)
        if matched_products:
            top = matched_products[0]
            if intent == "purchase":
                if top["stock"] > 0:
                    text = (
                        f"🛒 ¡Excelente elección! Tenemos **{top['name']}** (`{top['sku']}`) disponible.\n"
                        f"• Precio unitario: **${top['price']:.2f} {self.currency}**\n"
                        f"• Stock actual: **{top['stock']} unidades**\n\n"
                        "He registrado tu interés de compra en nuestro sistema. "
                        "Si deseas coordinar el pago y despacho con un agente, escribe **'asesor'**."
                    )
                else:
                    text = (
                        f"⚠️ Lo sentimos, **{top['name']}** (`{top['sku']}`) se encuentra **agotado** en este momento "
                        f"(precio de referencia: ${top['price']:.2f} {self.currency}).\n"
                        "He dejado constancia de tu interés para avisarte cuando vuelva a ingresar o puedes escribir **'catalogo'** para ver otras opciones."
                    )
                return AIResponse(
                    text=text,
                    engine="fallback_local",
                    matched_skus=[top["sku"]],
                    intent="purchase",
                )

            lines = [f"🔎 Encontré esta información en el catálogo de **{self.business_name}**:"]
            for prod in matched_products[:3]:
                stock_status = (
                    f"✅ Disponible ({prod['stock']} en stock)"
                    if prod["stock"] > 0
                    else "❌ Agotado temporalmente"
                )
                lines.append(
                    f"• **{prod['name']}** (`{prod['sku']}`)\n"
                    f"  Precio: **${prod['price']:.2f} {self.currency}** | {stock_status}\n"
                    f"  Detalle: {prod['description']}"
                )
            lines.append("\n¿Te gustaría reservar alguno? Escribe por ejemplo: *'quiero comprar " + top["name"] + "'*.")
            return AIResponse(
                text="\n".join(lines),
                engine="fallback_local",
                matched_skus=[p["sku"] for p in matched_products[:3]],
                intent="product_inquiry",
            )

        # 4. Greeting
        if any(
            norm_msg == trigger or norm_msg.startswith(f"{trigger} ")
            for trigger in GREETING_TRIGGERS
        ):
            return AIResponse(
                text=(
                    f"{greeting_prefix} Bienvenido a **{self.business_name}** 🤖\n"
                    "Puedo ayudarte al instante con:\n"
                    "• Consultar precios y stock (escribe **'catalogo'** o el nombre de un producto)\n"
                    "• Información de **horarios**, **métodos de pago**, **envíos** o **garantía**\n"
                    "• Registrar un pedido (ej. *'quiero comprar NovaBook Pro 14'*)\n"
                    "• Comunicarte con un humano escribiendo **'asesor'**"
                ),
                engine="fallback_local",
                matched_skus=[],
                intent="greeting",
            )

        # 5. Thanks / farewell
        if any(trigger in norm_msg for trigger in FAREWELL_TRIGGERS):
            return AIResponse(
                text=(
                    f"¡Con gusto! Gracias por escribir a **{self.business_name}**. "
                    "Cuando necesites consultar otro producto o hacer un pedido, aquí estaré."
                ),
                engine="fallback_local",
                matched_skus=[],
                intent="farewell",
            )

        # 6. Generic safe fallback
        return AIResponse(
            text=(
                f"No encontré una coincidencia exacta en el catálogo de **{self.business_name}** para tu consulta.\n"
                "Puedes escribir **'catalogo'** para ver todos los productos con precios y stock, preguntar por "
                "**horarios / pagos / envíos**, o escribir **'asesor'** para hablar con un representante humano."
            ),
            engine="fallback_local",
            matched_skus=[],
            intent="general",
        )
