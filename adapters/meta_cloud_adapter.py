"""Official WhatsApp Cloud API (Meta Graph API) channel adapter."""

from __future__ import annotations

import logging
from typing import Any

import httpx

from adapters.base_channel import BaseChannelAdapter, IncomingMessage, OutgoingMessage


class MetaCloudAdapter(BaseChannelAdapter):
    """Adapter for Meta WhatsApp Cloud API webhook parsing and outbound messaging."""

    GRAPH_BASE_URL = "https://graph.facebook.com"

    def __init__(
        self,
        verify_token: str,
        access_token: str = "",
        phone_number_id: str = "",
        api_version: str = "v22.0",
        timeout_seconds: float = 15.0,
        logger: logging.Logger | None = None,
    ) -> None:
        self.verify_token = verify_token
        self.access_token = (access_token or "").strip()
        self.phone_number_id = (phone_number_id or "").strip()
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds
        self.logger = logger or logging.getLogger("whatsapp_concierge")

    @property
    def channel_name(self) -> str:
        return "whatsapp_cloud"

    @property
    def is_configured(self) -> bool:
        """Return True when Meta Graph API credentials are present for live outbound delivery."""
        return bool(self.access_token and self.phone_number_id)

    @property
    def messages_endpoint(self) -> str:
        return f"{self.GRAPH_BASE_URL}/{self.api_version}/{self.phone_number_id}/messages"

    def verify_webhook(
        self,
        mode: str | None,
        token: str | None,
        challenge: str | None,
    ) -> str | None:
        """Validate Meta webhook subscription handshake (`GET /webhook`)."""
        if mode == "subscribe" and token and token == self.verify_token and challenge is not None:
            return challenge
        return None

    def receive_message(self, payload: dict[str, Any]) -> list[IncomingMessage]:
        """Extract normalized text messages from a Meta WhatsApp Cloud API webhook payload."""
        if not isinstance(payload, dict):
            return []

        messages: list[IncomingMessage] = []
        for entry in payload.get("entry", []):
            for change in entry.get("changes", []):
                value = change.get("value", {})
                contacts = value.get("contacts", [])
                contact_names: dict[str, str] = {}
                for contact in contacts:
                    wa_id = contact.get("wa_id")
                    name = (contact.get("profile") or {}).get("name")
                    if wa_id and name:
                        contact_names[str(wa_id)] = str(name)

                for raw_msg in value.get("messages", []):
                    msg_type = raw_msg.get("type")
                    sender = str(raw_msg.get("from", "")).strip()
                    msg_id = raw_msg.get("id")
                    if not sender:
                        continue

                    text_body = ""
                    if msg_type == "text":
                        text_body = ((raw_msg.get("text") or {}).get("body") or "").strip()
                    elif msg_type == "interactive":
                        interactive = raw_msg.get("interactive") or {}
                        button_reply = interactive.get("button_reply") or {}
                        list_reply = interactive.get("list_reply") or {}
                        text_body = (button_reply.get("title") or list_reply.get("title") or "").strip()

                    if not text_body:
                        self.logger.debug("Skipping non-text or empty WhatsApp message type=%s", msg_type)
                        continue

                    messages.append(
                        IncomingMessage(
                            user_id=sender,
                            text=text_body,
                            channel=self.channel_name,
                            customer_name=contact_names.get(sender),
                            message_id=str(msg_id) if msg_id else None,
                            raw_payload=raw_msg,
                        )
                    )
        return messages

    def _build_outbound_payload(self, message: OutgoingMessage) -> dict[str, Any]:
        return {
            "messaging_product": "whatsapp",
            "recipient_type": "individual",
            "to": message.user_id,
            "type": "text",
            "text": {
                "preview_url": False,
                "body": message.text,
            },
        }

    def _build_headers(self) -> dict[str, str]:
        return {
            "Authorization": f"Bearer {self.access_token}",
            "Content-Type": "application/json",
        }

    def send_message(self, message: OutgoingMessage) -> dict[str, Any]:
        """Synchronously send a text reply via Meta Graph API (or dry-run if unconfigured)."""
        payload = self._build_outbound_payload(message)
        if not self.is_configured:
            self.logger.info(
                "MetaCloudAdapter dry-run (missing credentials) for to=%s",
                message.user_id,
            )
            return {"status": "dry_run", "to": message.user_id, "payload": payload}

        response = httpx.post(
            self.messages_endpoint,
            json=payload,
            headers=self._build_headers(),
            timeout=self.timeout_seconds,
        )
        response.raise_for_status()
        return {"status": "sent", "http_status": response.status_code, "data": response.json()}

    async def send_message_async(self, message: OutgoingMessage) -> dict[str, Any]:
        """Asynchronously send a text reply via Meta Graph API (or dry-run if unconfigured)."""
        payload = self._build_outbound_payload(message)
        if not self.is_configured:
            self.logger.info(
                "MetaCloudAdapter async dry-run (missing credentials) for to=%s",
                message.user_id,
            )
            return {"status": "dry_run", "to": message.user_id, "payload": payload}

        async with httpx.AsyncClient(timeout=self.timeout_seconds) as client:
            response = await client.post(
                self.messages_endpoint,
                json=payload,
                headers=self._build_headers(),
            )
            response.raise_for_status()
            return {"status": "sent", "http_status": response.status_code, "data": response.json()}
