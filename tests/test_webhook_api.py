"""Integration tests for FastAPI WhatsApp Cloud API webhook endpoints."""

from __future__ import annotations

from unittest.mock import AsyncMock

from fastapi.testclient import TestClient

from adapters.meta_cloud_adapter import MetaCloudAdapter
from core.database import DatabaseManager


def _build_meta_text_payload(
    sender_phone: str,
    body: str,
    customer_name: str = "Laura Gómez",
    message_id: str = "wamid.TEST123",
) -> dict:
    return {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "metadata": {
                                "display_phone_number": "15550000000",
                                "phone_number_id": "1234567890",
                            },
                            "contacts": [
                                {
                                    "profile": {"name": customer_name},
                                    "wa_id": sender_phone,
                                }
                            ],
                            "messages": [
                                {
                                    "from": sender_phone,
                                    "id": message_id,
                                    "timestamp": "1735689600",
                                    "type": "text",
                                    "text": {"body": body},
                                }
                            ],
                        },
                    }
                ],
            }
        ],
    }


def test_health_endpoint(api_client: TestClient) -> None:
    response = api_client.get("/health")
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "ok"
    assert data["ai_engine"] == "fallback_local"
    assert data["catalog_items"] >= 10


def test_get_webhook_verification_success(api_client: TestClient) -> None:
    response = api_client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "test-secret-verify-token",
            "hub.challenge": "987654321",
        },
    )
    assert response.status_code == 200
    assert response.text == "987654321"


def test_get_webhook_verification_rejects_invalid_token(api_client: TestClient) -> None:
    response = api_client.get(
        "/webhook",
        params={
            "hub.mode": "subscribe",
            "hub.verify_token": "wrong-token",
            "hub.challenge": "987654321",
        },
    )
    assert response.status_code == 403


def test_post_webhook_processes_message_persists_history_and_dispatches_reply(
    api_client: TestClient,
    db: DatabaseManager,
    meta_adapter: MetaCloudAdapter,
    monkeypatch,
) -> None:
    send_mock = AsyncMock(return_value={"status": "dry_run"})
    monkeypatch.setattr(meta_adapter, "send_message_async", send_mock)

    payload = _build_meta_text_payload(
        sender_phone="5215512345678",
        body="¿Cuánto cuesta el monitor 4K?",
        customer_name="Laura Gómez",
    )
    response = api_client.post("/webhook", json=payload)
    assert response.status_code == 200
    data = response.json()
    assert data["status"] == "received"
    assert data["processed_count"] == 1

    result = data["results"][0]
    assert result["user_id"] == "5215512345678"
    assert result["engine_used"] == "fallback_local"
    assert "$379.00" in result["reply"]

    # Outbound background task dispatched through MetaCloudAdapter
    assert send_mock.await_count == 1
    dispatched = send_mock.await_args.args[0]
    assert dispatched.user_id == "5215512345678"
    assert "VisionView 27 4K USB-C" in dispatched.text

    # Conversation & turns persisted in SQLite
    conv = db.get_conversation("5215512345678")
    assert conv is not None
    assert conv["customer_name"] == "Laura Gómez"
    messages = db.get_recent_messages(int(conv["id"]), limit=10)
    assert len(messages) == 2
    assert messages[0]["role"] == "user"
    assert messages[1]["role"] == "assistant"


def test_post_webhook_ignores_delivery_status_updates(api_client: TestClient) -> None:
    status_payload = {
        "object": "whatsapp_business_account",
        "entry": [
            {
                "id": "WHATSAPP_BUSINESS_ACCOUNT_ID",
                "changes": [
                    {
                        "field": "messages",
                        "value": {
                            "messaging_product": "whatsapp",
                            "statuses": [
                                {"id": "wamid.STATUS1", "status": "delivered", "recipient_id": "5215512345678"}
                            ],
                        },
                    }
                ],
            }
        ],
    }
    response = api_client.post("/webhook", json=status_payload)
    assert response.status_code == 200
    assert response.json() == {"status": "ignored", "processed_count": 0, "results": []}


def test_post_webhook_handoff_and_purchase_lead(
    api_client: TestClient,
    db: DatabaseManager,
) -> None:
    # 1. Purchase creates a lead via webhook
    purchase_payload = _build_meta_text_payload(
        sender_phone="573001112233",
        body="Quiero comprar 1 SoundPulse ANC Pro",
        customer_name="Mateo Ruiz",
    )
    res_buy = api_client.post("/webhook", json=purchase_payload)
    assert res_buy.status_code == 200
    buy_result = res_buy.json()["results"][0]
    assert buy_result["lead_created"] is True
    assert len(db.get_leads("573001112233")) == 1

    # 2. Handoff escalates session via webhook
    handoff_payload = _build_meta_text_payload(
        sender_phone="573001112233",
        body="Necesito soporte con mi factura",
        customer_name="Mateo Ruiz",
    )
    res_handoff = api_client.post("/webhook", json=handoff_payload)
    assert res_handoff.status_code == 200
    handoff_result = res_handoff.json()["results"][0]
    assert handoff_result["handoff_triggered"] is True
    assert handoff_result["status"] == "needs_human_handoff"

    conv = db.get_conversation("573001112233")
    assert conv is not None
    assert conv["status"] == "needs_human_handoff"
