"""Abstract base contract for decoupled messaging channel adapters."""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
from typing import Any


@dataclass
class IncomingMessage:
    """Normalized inbound message emitted by any channel adapter."""

    user_id: str
    text: str
    channel: str
    customer_name: str | None = None
    message_id: str | None = None
    raw_payload: dict[str, Any] = field(default_factory=dict)


@dataclass
class OutgoingMessage:
    """Normalized outbound reply dispatched through a channel adapter."""

    user_id: str
    text: str
    metadata: dict[str, Any] = field(default_factory=dict)


class BaseChannelAdapter(ABC):
    """Strategy interface implemented by all messaging channels (CLI, Meta Cloud, etc.)."""

    @property
    @abstractmethod
    def channel_name(self) -> str:
        """Short identifier for this channel (e.g. `cli`, `whatsapp_cloud`)."""

    @abstractmethod
    def receive_message(self, payload: Any) -> list[IncomingMessage]:
        """Parse a channel-specific inbound payload into normalized `IncomingMessage` objects."""

    @abstractmethod
    def send_message(self, message: OutgoingMessage) -> dict[str, Any]:
        """Deliver an outbound message through the channel and return delivery status."""
