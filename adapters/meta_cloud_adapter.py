"""Official WhatsApp Cloud API (Meta Graph API) channel adapter."""

from __future__ import annotations

import asyncio
import hashlib
import hmac
import logging
from typing import Any

import httpx

from adapters.base_channel import BaseChannelAdapter, IncomingMessage, OutgoingMessage
from config import DEFAULT_INSECURE_VERIFY_TOKEN


def mask_phone(user_id: str) -> str:
    """Mask phone/user identifiers in logs to avoid persisting raw customer PII."""
    clean = (user_id or "").strip()
    if len(clean) <= 4:
        return "***"
    return f"***{clean[-4:]}"


class MetaCloudAdapter(BaseChannelAdapter):
    """Adapter for Meta WhatsApp Cloud API webhook verification, parsing, and delivery."""

    GRAPH_BASE_URL = "https://graph.facebook.com"

    def __init__(
        self,
        verify_token: str,
        app_secret: str = "",
        access_token: str = "",
        phone_number_id: str = "",
        api_version: str = "v22.0",
        timeout_seconds: float = 15.0,
        max_retries: int = 2,
        enforce_strict_security: bool = False,
        logger: logging.Logger | None = None,
    ) -> None:
        self.verify_token = (verify_token or "").strip()
        self.app_secret = (app_secret or "").strip()
        self.access_token = (access_token or "").strip()
        self.phone_number_id = (phone_number_id or "").strip()
        self.api_version = api_version
        self.timeout_seconds = timeout_seconds
        self.max_retries = max(1, int(max_retries))
        self.enforce_strict_security = enforce_strict_security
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
        """Validate Meta webhook subscription handshake (`GET /webhook`) using constant-time comparison."""
        if not self.verify_token:
            return None
        if self.enforce_strict_security and self.verify_token == DEFAULT_INSECURE_VERIFY_TOKEN:
            self.logger.error("Rejected webhook verification: insecure default verify token in strict mode.")
            return None
        if (
            mode == "subscribe"
            and token is not None
            and challenge is not None
            and hmac.compare_digest(token, self.verify_token)
        ):
            return challenge
        return None

    def compute_signature(self, raw_body: bytes) -> str:
        """Compute Meta's `X-Hub-Signature-256` header value (`sha256=<hex>`)."""
        digest = hmac.new(
            self.app_secret.encode("utf-8"),
            raw_body,
            hashlib.sha256,
        ).hexdigest()
        return f"sha256={digest}"

    def verify_signature(self, raw_body: bytes, signature_header: str | None) -> bool:
        """Verify Meta `X-Hub-Signature-256` HMAC-SHA256 signature in constant time.

        Fails closed whenever `app_secret` is unset, the header is missing, or the
        prefix/digest does not match.
        """
        if not self.app_secret or not signature_header:
            return False
        sig = signature_header.strip()
        if not sig.startswith("sha256="):
            return False
        expected = self.compute_signature(raw_body)
        return hmac.compare_digest(sig, expected)

    def receive_message(self, payload: dict[str, Any]) -> list[IncomingMessage]:
        """Extract normalized text messages from a Meta WhatsApp Cloud API webhook payload."""
        if not isinstance(payload, dict):
            return []

        entries = payload.get("entry")
        if not isinstance(entries, list):
            return []

        messages: list[IncomingMessage] = []
        for entry in entries:
            if not isinstance(entry, dict):
                continue
            changes = entry.get("changes")
            if not isinstance(changes, list):
                continue
            for change in changes:
                if not isinstance(change, dict):
                    continue
                value = change.get("value")
                if not isinstance(value, dict):
                    continue

                contacts = value.get("contacts")
                contact_names: dict[str, str] = {}
                if isinstance(contacts, list):
                    for contact in contacts:
                        if not isinstance(contact, dict):
                            continue
                        wa_id = contact.get("wa_id")
                        profile = contact.get("profile")
                        name = profile.get("name") if isinstance(profile, dict) else None
                        if wa_id and name:
                            contact_names[str(wa_id)] = str(name)

                raw_messages = value.get("messages")
                if not isinstance(raw_messages, list):
                    continue
                for raw_msg in raw_messages:
                    if not isinstance(raw_msg, dict):
                        continue
                    msg_type = raw_msg.get("type")
                    sender = str(raw_msg.get("from", "")).strip()
                    msg_id = raw_msg.get("id")
                    if not sender:
                        continue

                    text_body = ""
                    if msg_type == "text":
                        text_obj = raw_msg.get("text")
                        if isinstance(text_obj, dict):
                            text_body = str(text_obj.get("body") or "").strip()
                    elif msg_type == "interactive":
                        interactive = raw_msg.get("interactive")
                        if isinstance(interactive, dict):
                            button_reply = interactive.get("button_reply") or {}
                            list_reply = interactive.get("list_reply") or {}
                            if isinstance(button_reply, dict) and button_reply.get("title"):
                                text_body = str(button_reply["title"]).strip()
                            elif isinstance(list_reply, dict) and list_reply.get("title"):
                                text_body = str(list_reply["title"]).strip()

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
                "body": message.text[:4096],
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
                mask_phone(message.user_id),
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

    async def send_message_async(
        self,
        message: OutgoingMessage,
        client: httpx.AsyncClient | None = None,
    ) -> dict[str, Any]:
        """Asynchronously send a text reply via Meta Graph API with transient retry handling."""
        payload = self._build_outbound_payload(message)
        if not self.is_configured:
            self.logger.info(
                "MetaCloudAdapter async dry-run (missing credentials) for to=%s",
                mask_phone(message.user_id),
            )
            return {"status": "dry_run", "to": message.user_id, "payload": payload}

        owns_client = client is None
        http_client = client or httpx.AsyncClient(timeout=self.timeout_seconds)
        last_exc: Exception | None = None
        try:
            for attempt in range(1, self.max_retries + 1):
                try:
                    response = await http_client.post(
                        self.messages_endpoint,
                        json=payload,
                        headers=self._build_headers(),
                    )
                    if response.status_code in {429, 500, 502, 503, 504} and attempt < self.max_retries:
                        await asyncio.sleep(0.5 * attempt)
                        continue
                    response.raise_for_status()
                    return {
                        "status": "sent",
                        "http_status": response.status_code,
                        "data": response.json(),
                    }
                except (httpx.TimeoutException, httpx.TransportError) as exc:
                    last_exc = exc
                    if attempt < self.max_retries:
                        await asyncio.sleep(0.5 * attempt)
                        continue
                    raise
            if last_exc is not None:
                raise last_exc
            raise RuntimeError("Failed to deliver Meta Cloud API message.")
        finally:
            if owns_client:
                await http_client.aclose()
