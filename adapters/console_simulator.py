"""Interactive terminal simulator adapter for testing conversations without webhooks."""

from __future__ import annotations

from typing import Any, Callable

from adapters.base_channel import BaseChannelAdapter, IncomingMessage, OutgoingMessage
from core.orchestrator import MessageOrchestrator, OrchestratorResult


class ConsoleSimulatorAdapter(BaseChannelAdapter):
    """CLI channel adapter allowing zero-config local conversation testing."""

    def __init__(
        self,
        user_id: str = "+15550100100",
        customer_name: str = "Cliente Demo",
        input_fn: Callable[[str], str] = input,
        output_fn: Callable[[str], None] = print,
    ) -> None:
        self.user_id = user_id
        self.customer_name = customer_name
        self._input = input_fn
        self._output = output_fn
        self._session_counter = 1

    @property
    def channel_name(self) -> str:
        return "cli"

    def receive_message(self, payload: Any) -> list[IncomingMessage]:
        """Wrap raw terminal text into a normalized `IncomingMessage`."""
        text = str(payload).strip()
        if not text:
            return []
        return [
            IncomingMessage(
                user_id=self.user_id,
                text=text,
                channel=self.channel_name,
                customer_name=self.customer_name,
            )
        ]

    def send_message(self, message: OutgoingMessage) -> dict[str, Any]:
        """Render the bot's reply and diagnostic metadata to the terminal."""
        meta = message.metadata
        badge_parts = []
        if meta.get("engine_used"):
            badge_parts.append(f"engine={meta['engine_used']}")
        if meta.get("intent"):
            badge_parts.append(f"intent={meta['intent']}")
        if meta.get("status"):
            badge_parts.append(f"status={meta['status']}")
        if meta.get("lead_id"):
            badge_parts.append(f"lead=#{meta['lead_id']}")

        badge = f" [{' | '.join(badge_parts)}]" if badge_parts else ""
        self._output(f"\n🤖 Bot{badge}:\n{message.text}\n")
        return {"status": "printed", "channel": self.channel_name, "user_id": message.user_id}

    def run_interactive_loop(self, orchestrator: MessageOrchestrator) -> None:
        """Run an interactive REPL chat session against the provided orchestrator."""
        ai_mode = (
            f"Google Gemini ({orchestrator.ai_engine.model_name})"
            if orchestrator.ai_engine.is_gemini_enabled
            else "Fallback Local Determinístico (sin GEMINI_API_KEY)"
        )
        self._output("=" * 72)
        self._output(f"  💬 {orchestrator.ai_engine.business_name} — Simulador WhatsApp CLI")
        self._output(f"  Motor activo : {ai_mode}")
        self._output(f"  Usuario demo : {self.customer_name} ({self.user_id})")
        self._output("  Comandos     : /catalogo | /historial | /leads | /estado | /reanudar | /nuevo | /salir")
        self._output("=" * 72)
        self._output("Escribe un mensaje (ej: 'hola', 'precio laptop', 'horarios', 'quiero comprar teclado', 'asesor').\n")

        while True:
            try:
                raw = self._input(f"👤 {self.customer_name}> ").strip()
            except (EOFError, KeyboardInterrupt):
                self._output("\n👋 Sesión finalizada.")
                break

            if not raw:
                continue

            cmd = raw.lower()
            if cmd in {"/salir", "/exit", "/quit"}:
                self._output("👋 ¡Hasta pronto!")
                break
            if cmd in {"/help", "/ayuda"}:
                self._print_help()
                continue
            if cmd in {"/catalogo", "/catalog"}:
                self._print_catalog(orchestrator)
                continue
            if cmd in {"/historial", "/history"}:
                self._print_history(orchestrator)
                continue
            if cmd in {"/leads", "/pedidos"}:
                self._print_leads(orchestrator)
                continue
            if cmd in {"/estado", "/status"}:
                self._print_status(orchestrator)
                continue
            if cmd in {"/nuevo", "/reset"}:
                self._session_counter += 1
                self.user_id = f"+15550100{100 + self._session_counter}"
                self._output(f"\n🔄 Nueva sesión iniciada con usuario simulado: {self.user_id}\n")
                continue

            incoming_list = self.receive_message(raw)
            for incoming in incoming_list:
                result: OrchestratorResult = orchestrator.process_message(
                    user_id=incoming.user_id,
                    text=incoming.text,
                    channel=incoming.channel,
                    customer_name=incoming.customer_name,
                )
                self.send_message(
                    OutgoingMessage(
                        user_id=result.user_id,
                        text=result.reply,
                        metadata={
                            "engine_used": result.engine_used,
                            "intent": result.intent,
                            "status": result.status,
                            "lead_id": result.lead_id,
                        },
                    )
                )

    def _print_help(self) -> None:
        self._output(
            "\nComandos disponibles:\n"
            "  /catalogo   — Muestra productos, precios y stock desde SQLite\n"
            "  /historial  — Muestra el historial reciente guardado de esta sesión\n"
            "  /leads      — Lista los pedidos/leads capturados en SQLite\n"
            "  /estado     — Muestra estado de la sesión y motor de IA activo\n"
            "  /reanudar   — Reactiva el bot si la sesión fue escalada a un humano\n"
            "  /nuevo      — Inicia una sesión con un nuevo número simulado\n"
            "  /salir      — Cierra el simulador\n"
        )

    def _print_catalog(self, orchestrator: MessageOrchestrator) -> None:
        products = orchestrator.catalog_manager.list_products()
        self._output("\n📦 Catálogo en SQLite:")
        for p in products:
            self._output(
                f"  - [{p['sku']}] {p['name']} | ${p['price']:.2f} {orchestrator.catalog_manager.currency} | Stock: {p['stock']}"
            )
        self._output("")

    def _print_history(self, orchestrator: MessageOrchestrator) -> None:
        conv = orchestrator.db.get_conversation(self.user_id)
        if not conv:
            self._output("\n🗂️ Sin historial guardado todavía.\n")
            return
        messages = orchestrator.db.get_recent_messages(int(conv["id"]), limit=20)
        self._output(f"\n🗂️ Historial de {self.user_id} (estado: {conv['status']}):")
        for msg in messages:
            role = "Cliente" if msg["role"] == "user" else "Bot"
            engine = f" [{msg['engine_used']}]" if msg.get("engine_used") else ""
            self._output(f"  {role}{engine}: {msg['content']}")
        self._output("")

    def _print_leads(self, orchestrator: MessageOrchestrator) -> None:
        leads = orchestrator.db.get_leads()
        if not leads:
            self._output("\n📋 No hay leads/pedidos registrados todavía.\n")
            return
        self._output("\n📋 Leads / Pedidos capturados en SQLite:")
        for lead in leads:
            self._output(
                f"  - Lead #{lead['id']} | Usuario: {lead['user_id']} | "
                f"Producto: {lead['product_name']} ({lead['interested_sku'] or 'N/A'}) x{lead['quantity']} | "
                f"Total est.: ${lead['estimated_total']:.2f} | Estado: {lead['status']}"
            )
        self._output("")

    def _print_status(self, orchestrator: MessageOrchestrator) -> None:
        conv = orchestrator.db.get_conversation(self.user_id)
        status = conv["status"] if conv else "new"
        engine = "gemini" if orchestrator.ai_engine.is_gemini_enabled else "fallback_local"
        self._output(
            f"\n📊 Estado actual | Usuario: {self.user_id} | Sesión: {status} | Motor: {engine}\n"
        )
