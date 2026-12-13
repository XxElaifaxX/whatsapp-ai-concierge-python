"""Unit tests for hybrid Gemini/Fallback AI engine, handoff, leads, and rate limiting."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from adapters.console_simulator import ConsoleSimulatorAdapter
from adapters.base_channel import OutgoingMessage
from core.ai_engine import ConversationalAIEngine
from core.catalog_manager import CatalogManager
from core.database import DatabaseManager
from core.orchestrator import MessageOrchestrator, SlidingWindowRateLimiter


def test_local_fallback_handles_greeting_catalog_price_stock_and_faq(
    orchestrator: MessageOrchestrator,
) -> None:
    user = "+15550102001"

    # Greeting
    res_greet = orchestrator.process_message(user, "Hola!", channel="cli", customer_name="Carlos")
    assert res_greet.engine_used == "fallback_local"
    assert "NovaTech Store" in res_greet.reply
    assert "Carlos" in res_greet.reply

    # Product inquiry with available stock
    res_price = orchestrator.process_message(user, "¿Cuánto cuesta el teclado mecánico?", channel="cli")
    assert res_price.engine_used == "fallback_local"
    assert "KeyForge Mechanical 75%" in res_price.reply
    assert "$89.50" in res_price.reply
    assert "NT-KEY-01" in res_price.matched_skus

    # Out-of-stock product warning
    res_oos = orchestrator.process_message(user, "¿Tienen stock del AeroGlide Wireless Mouse?", channel="cli")
    assert "Agotado" in res_oos.reply or "agotado" in res_oos.reply

    # FAQ inquiry
    res_faq = orchestrator.process_message(user, "¿Cuáles son sus horarios de atención?", channel="cli")
    assert res_faq.intent == "faq"
    assert "9:00" in res_faq.reply


def test_gemini_engine_with_mocked_sdk_injects_catalog_ground_truth(
    catalog_manager: CatalogManager,
) -> None:
    fake_client = MagicMock()
    fake_client.interactions.create.return_value = SimpleNamespace(
        output_text="La NovaBook Pro 14 (NT-LAP-01) cuesta $1199.00 USD y tenemos 8 unidades disponibles."
    )

    engine = ConversationalAIEngine(
        catalog_manager=catalog_manager,
        api_key="fake-api-key-for-unit-test",
        model_name="gemini-4-hydrogen",
        business_name="NovaTech Store",
        currency="USD",
        genai_client=fake_client,
    )
    assert engine.is_gemini_enabled is True

    response = engine.generate_response(
        user_message="¿Qué precio tiene la NovaBook Pro 14?",
        history=[{"role": "user", "content": "Hola"}, {"role": "assistant", "content": "¡Hola!"}],
        customer_name="Sofía",
        intent="product_inquiry",
    )

    assert response.engine == "gemini"
    assert "$1199.00" in response.text
    assert fake_client.interactions.create.called

    call_kwargs = fake_client.interactions.create.call_args.kwargs
    assert call_kwargs["model"] == "gemini-4-hydrogen"
    assert "NovaBook Pro 14" in call_kwargs["system_instruction"]
    assert "$1199.00" in call_kwargs["system_instruction"]
    assert "NUNCA inventes precios" in call_kwargs["system_instruction"]
    assert "Historial reciente" in call_kwargs["input"]


def test_gemini_runtime_error_degrades_gracefully_to_local_fallback(
    catalog_manager: CatalogManager,
) -> None:
    failing_client = MagicMock()
    failing_client.interactions.create.side_effect = RuntimeError("Simulated upstream outage")

    engine = ConversationalAIEngine(
        catalog_manager=catalog_manager,
        api_key="fake-key",
        genai_client=failing_client,
    )
    response = engine.generate_response("¿Cuál es el precio del VoltMax 100W GaN Charger?")
    assert response.engine == "fallback_local"
    assert "$45.00" in response.text


def test_human_handoff_pauses_bot_and_supports_resume(
    orchestrator: MessageOrchestrator,
    db: DatabaseManager,
) -> None:
    user = "+15550109999"

    # Trigger handoff with keyword "asesor"
    handoff_res = orchestrator.process_message(user, "Necesito hablar con un asesor humano por favor")
    assert handoff_res.handoff_triggered is True
    assert handoff_res.status == "needs_human_handoff"
    assert handoff_res.engine_used == "system_rule"

    conv = db.get_conversation(user)
    assert conv is not None
    assert conv["status"] == "needs_human_handoff"

    # Subsequent messages remain paused for human handoff
    paused_res = orchestrator.process_message(user, "¿Cuál es el precio de la laptop?")
    assert paused_res.status == "needs_human_handoff"
    assert paused_res.engine_used == "system_rule"
    assert "pausadas" in paused_res.reply.lower()

    # User explicitly resumes automated assistant
    resume_res = orchestrator.process_message(user, "/reanudar")
    assert resume_res.status == "active"
    assert resume_res.intent == "resume_bot"

    # Bot responds normally again
    active_res = orchestrator.process_message(user, "Precio de la cámara web")
    assert active_res.status == "active"
    assert active_res.engine_used == "fallback_local"
    assert "StreamCam 4K HDR" in active_res.reply


def test_purchase_intent_captures_lead_in_sqlite(
    orchestrator: MessageOrchestrator,
    db: DatabaseManager,
) -> None:
    user = "+15550105555"
    res = orchestrator.process_message(
        user,
        "Quiero comprar 2 KeyForge Mechanical 75%",
        channel="cli",
        customer_name="Diego",
    )
    assert res.intent == "purchase"
    assert res.lead_created is True
    assert res.lead_id is not None

    leads = db.get_leads(user)
    assert len(leads) == 1
    assert leads[0]["interested_sku"] == "NT-KEY-01"
    assert leads[0]["quantity"] == 2
    assert leads[0]["estimated_total"] == 179.0
    assert leads[0]["status"] == "new"


def test_rate_limiter_blocks_burst_per_user(
    db: DatabaseManager,
    catalog_manager: CatalogManager,
    fallback_ai_engine: ConversationalAIEngine,
) -> None:
    now = [100.0]
    limiter = SlidingWindowRateLimiter(max_messages=2, window_seconds=60, time_fn=lambda: now[0])
    orch = MessageOrchestrator(
        db=db,
        catalog_manager=catalog_manager,
        ai_engine=fallback_ai_engine,
        rate_limiter=limiter,
    )

    r1 = orch.process_message("+1001", "hola")
    r2 = orch.process_message("+1001", "catalogo")
    r3 = orch.process_message("+1001", "horarios")
    other_user = orch.process_message("+2002", "hola")

    assert r1.status == "active"
    assert r2.status == "active"
    assert r3.status == "rate_limited"
    assert other_user.status == "active"

    # Advance clock past sliding window
    now[0] += 61.0
    r4 = orch.process_message("+1001", "horarios")
    assert r4.status == "active"


def test_console_simulator_adapter_contract() -> None:
    printed: list[str] = []
    adapter = ConsoleSimulatorAdapter(
        user_id="+15550100100",
        customer_name="Demo",
        output_fn=printed.append,
    )
    incoming = adapter.receive_message("hola")
    assert len(incoming) == 1
    assert incoming[0].channel == "cli"
    assert incoming[0].text == "hola"

    delivery = adapter.send_message(
        OutgoingMessage(
            user_id="+15550100100",
            text="Respuesta de prueba",
            metadata={"engine_used": "fallback_local", "intent": "greeting"},
        )
    )
    assert delivery["status"] == "printed"
    assert any("Respuesta de prueba" in line for line in printed)
