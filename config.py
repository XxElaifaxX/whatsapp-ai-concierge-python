"""Centralized environment-driven configuration for WhatsApp AI Concierge."""

from __future__ import annotations

import os
from dataclasses import dataclass, field
from pathlib import Path

from dotenv import load_dotenv

BASE_DIR = Path(__file__).resolve().parent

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


def _get_int_env(name: str, default: int) -> int:
    raw = os.getenv(name)
    if raw is None or raw.strip() == "":
        return default
    try:
        return int(raw.strip())
    except ValueError:
        return default


@dataclass(frozen=True)
class Settings:
    """Immutable application settings loaded from environment variables."""

    business_name: str = "NovaTech Store"
    currency: str = "USD"

    db_path: str = str(BASE_DIR / "data" / "concierge.db")
    sample_catalog_path: str = str(BASE_DIR / "data" / "sample_catalog.json")
    log_dir: str = str(BASE_DIR / "logs")
    log_level: str = "INFO"

    gemini_api_key: str = ""
    gemini_model: str = "gemini-4-hydrogen"
    gemini_max_output_tokens: int = 600

    whatsapp_verify_token: str = "demo-verify-token"
    whatsapp_access_token: str = ""
    whatsapp_phone_number_id: str = ""
    whatsapp_api_version: str = "v22.0"

    rate_limit_max_messages: int = 10
    rate_limit_window_seconds: int = 60
    history_window_size: int = 10

    handoff_keywords: tuple[str, ...] = field(default=DEFAULT_HANDOFF_KEYWORDS)

    api_host: str = "0.0.0.0"
    api_port: int = 8000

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

        return cls(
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
            whatsapp_verify_token=os.getenv("WHATSAPP_VERIFY_TOKEN", "demo-verify-token").strip(),
            whatsapp_access_token=os.getenv("WHATSAPP_ACCESS_TOKEN", "").strip(),
            whatsapp_phone_number_id=os.getenv("WHATSAPP_PHONE_NUMBER_ID", "").strip(),
            whatsapp_api_version=os.getenv("WHATSAPP_API_VERSION", "v22.0").strip() or "v22.0",
            rate_limit_max_messages=_get_int_env("RATE_LIMIT_MAX_MESSAGES", 10),
            rate_limit_window_seconds=_get_int_env("RATE_LIMIT_WINDOW_SECONDS", 60),
            history_window_size=_get_int_env("HISTORY_WINDOW_SIZE", 10),
            handoff_keywords=keywords,
            api_host=os.getenv("API_HOST", "0.0.0.0").strip(),
            api_port=_get_int_env("API_PORT", 8000),
        )
