"""Centralized environment-driven configuration for WhatsApp AI Concierge."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

DEFAULT_INSECURE_VERIFY_TOKEN = "demo-verify-token"
PRODUCTION_ENVIRONMENTS: frozenset[str] = frozenset({"production", "prod", "staging"})

DEFAULT_HANDOFF_KEYWORDS: tuple[str, ...] = (
    "asesor",
    "humano",
    "soporte",
    "agente",
    "representante",
    "persona real",
    "hablar con alguien",
    "human",
    "support",
    "agent",
)


def _get_int_env(name: str, default: int, minimum: int = 1) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, int(raw.strip()))
    except ValueError:
        return default


def _get_float_env(name: str, default: float, minimum: float = 0.5) -> float:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return max(minimum, float(raw.strip()))
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    environment: str = "development"
    business_name: str = "NovaTech Store"
    currency: str = "USD"

    db_path: str = str(BASE_DIR / "data" / "concierge.db")
    sample_catalog_path: str = str(BASE_DIR / "data" / "sample_catalog.json")
    log_dir: str = str(BASE_DIR / "logs")
    log_level: str = "INFO"

    gemini_api_key: str = field(default="", repr=False)
    gemini_model: str = "gemini-4-hydrogen"
    gemini_max_output_tokens: int = 600
    gemini_timeout_seconds: float = 15.0

    whatsapp_verify_token: str = field(default=DEFAULT_INSECURE_VERIFY_TOKEN, repr=False)
    whatsapp_app_secret: str = field(default="", repr=False)
    whatsapp_access_token: str = field(default="", repr=False)
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v22.0"

    rate_limit_max_messages: int = 10
    rate_limit_window_seconds: int = 60
    history_window_size: int = 10
    max_message_chars: int = 1000

    handoff_keywords: tuple[str, ...] = field(default=DEFAULT_HANDOFF_KEYWORDS)

    api_host: str = "127.0.0.1"
    api_port: int = 8000

    @property
    def is_production(self) -> bool:
        """Return True when running in production or staging mode."""
        return self.environment.strip().lower() in PRODUCTION_ENVIRONMENTS

    def validate_server_security(self) -> None:
        """Enforce fail-closed security invariants before starting the HTTP webhook server.

        Raises:
            ValueError: If production/staging mode uses insecure defaults or lacks HMAC secret.
        """
        if not self.is_production:
            return

        verify_token = (self.whatsapp_verify_token or "").strip()
        if not verify_token or verify_token == DEFAULT_INSECURE_VERIFY_TOKEN:
            raise ValueError(
                "Insecure WHATSAPP_VERIFY_TOKEN detected in production: "
                "set a strong unique WHATSAPP_VERIFY_TOKEN (never 'demo-verify-token')."
            )
        if len(verify_token) < 16:
            raise ValueError(
                "WHATSAPP_VERIFY_TOKEN must be at least 16 characters long in production."
            )

        app_secret = (self.whatsapp_app_secret or "").strip()
        if not app_secret or app_secret.lower() in {"demo-app-secret", "changeme", "your_app_secret"}:
            raise ValueError(
                "WHATSAPP_APP_SECRET is required in production to verify Meta X-Hub-Signature-256 HMAC signatures."
            )

    @classmethod
    def from_env(cls, env_file: str | Path | None = None) -> "Settings":
        """Load settings from `.env` (if present) and OS environment variables."""
        if env_file is not None:
            load_dotenv(dotenv_path=env_file, override=False)
        else:
            load_dotenv(dotenv_path=BASE_DIR / ".env", override=False)

        raw_keywords = os.getenv("HANDOFF_KEYWORDS", "").strip()
        keywords = (
            tuple(k.strip().lower() for k in raw_keywords.split(",") if k.strip())
            if raw_keywords
            else DEFAULT_HANDOFF_KEYWORDS
        )

        env_name = os.getenv("APP_ENV", "development").strip().lower() or "development"
        default_verify = "" if env_name in PRODUCTION_ENVIRONMENTS else DEFAULT_INSECURE_VERIFY_TOKEN

        return cls(
            environment=env_name,
            business_name=os.getenv("BUSINESS_NAME", "NovaTech Store").strip() or "NovaTech Store",
            currency=os.getenv("CURRENCY", "USD").strip() or "USD",
            db_path=os.getenv("DB_PATH", str(BASE_DIR / "data" / "concierge.db")).strip(),
            sample_catalog_path=os.getenv(
                "SAMPLE_CATALOG_PATH", str(BASE_DIR / "data" / "sample_catalog.json")
            ).strip(),
            log_dir=os.getenv("LOG_DIR", str(BASE_DIR / "logs")).strip(),
            log_level=os.getenv("LOG_LEVEL", "INFO").strip().upper(),
            gemini_api_key=os.getenv("GEMINI_API_KEY", "").strip(),
            gemini_model=os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip() or "gemini-4-hydrogen",
            gemini_max_output_tokens=_get_int_env("GEMINI_MAX_OUTPUT_TOKENS", 600),
            gemini_timeout_seconds=_get_float_env("GEMINI_TIMEOUT_SECONDS", 15.0),
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", default_verify).strip(),
            whatsapp_app_secret=os.getenv("WHATSAPP_APP_SECRET", "").strip(),
            whatsapp_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip(),
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v22.0").strip() or "v22.0",
            rate_limit_max_messages=_get_int_env("RATE_LIMIT_MAX_MESSAGES", 10),
            rate_limit_window_seconds=_get_int_env("RATE_LIMIT_WINDOW_SECONDS", 60),
            history_window_size=_get_int_env("HISTORY_WINDOW_SIZE", 10),
            max_message_chars=_get_int_env("MAX_MESSAGE_CHARS", 1000, minimum=64),
            handoff_keywords=keywords,
            api_host=os.getenv("API_HOST", "127.0.0.1").strip() or "127.0.0.1",
            api_port=_get_int_env("API_PORT", 8000),
        )
