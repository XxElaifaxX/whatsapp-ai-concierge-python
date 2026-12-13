"""Shared pytest fixtures using isolated in-memory SQLite databases."""

from __future__ import annotations

import hashlib
import hmac
import json
from pathlib import Path
from typing import Any, Iterator

import pytest
from fastapi.testclient import TestClient

from adapters.meta_cloud_adapter import MetaCloudAdapter
from api.webhook_server import create_app
from config import BASE_DIR, Settings
from core.ai_engine import ConversationalAIEngine
from core.catalog_manager import CatalogManager
from core.database import DatabaseManager
from core.orchestrator import MessageOrchestrator, SlidingWindowRateLimiter

TEST_WEBHOOK_APP_SECRET = "test-webhook-app-secret-for-hmac-256"


def sign_webhook_payload(payload: dict[str, Any] | bytes, secret: str = TEST_WEBHOOK_APP_SECRET) -> tuple[bytes, dict[str, str]]:
    """Serialize payload and return (raw_bytes, headers) with valid Meta X-Hub-Signature-256."""
    raw = payload if isinstance(payload, bytes) else json.dumps(payload, separators=(",", ":")).encode("utf-8")
    digest = hmac.new(secret.encode("utf-8"), raw, hashlib.sha256).hexdigest()
    return raw, {
        "Content-Type": "application/json",
        "X-Hub-Signature-256": f"sha256={digest}",
    }


@pytest.fixture()
def sample_catalog_path() -> Path:
    return BASE_DIR / "data" / "sample_catalog.json"


@pytest.fixture()
def test_settings(sample_catalog_path: Path) -> Settings:
    return Settings(
        environment="development",
        business_name="NovaTech Store",
        currency="USD",
        db_path=":memory:",
        sample_catalog_path=str(sample_catalog_path),
        log_dir=str(BASE_DIR / "logs"),
        log_level="WARNING",
        gemini_api_key="",
        gemini_model="gemini-4-hydrogen",
        whatsapp_verify_token="test-secret-verify-token",
        whatsapp_app_secret=TEST_WEBHOOK_APP_SECRET,
        whatsapp_access_token="",
        whatsapp_phone_number_id="",
        rate_limit_max_messages=10,
        rate_limit_window_seconds=60,
        history_window_size=10,
    )


@pytest.fixture()
def db() -> Iterator[DatabaseManager]:
    manager = DatabaseManager(":memory:")
    try:
        yield manager
    finally:
        manager.close()


@pytest.fixture()
def catalog_manager(db: DatabaseManager, sample_catalog_path: Path) -> CatalogManager:
    manager = CatalogManager(db, currency="USD")
    manager.load_from_json(sample_catalog_path)
    return manager


@pytest.fixture()
def fallback_ai_engine(catalog_manager: CatalogManager, test_settings: Settings) -> ConversationalAIEngine:
    return ConversationalAIEngine(
        catalog_manager=catalog_manager,
        api_key="",
        model_name=test_settings.gemini_model,
        business_name=test_settings.business_name,
        currency=test_settings.currency,
    )


@pytest.fixture()
def orchestrator(
    db: DatabaseManager,
    catalog_manager: CatalogManager,
    fallback_ai_engine: ConversationalAIEngine,
    test_settings: Settings,
) -> MessageOrchestrator:
    return MessageOrchestrator(
        db=db,
        catalog_manager=catalog_manager,
        ai_engine=fallback_ai_engine,
        handoff_keywords=test_settings.handoff_keywords,
        rate_limiter=SlidingWindowRateLimiter(max_messages=10, window_seconds=60),
        history_window_size=test_settings.history_window_size,
    )


@pytest.fixture()
def meta_adapter(test_settings: Settings) -> MetaCloudAdapter:
    return MetaCloudAdapter(
        verify_token=test_settings.whatsapp_verify_token,
        app_secret=test_settings.whatsapp_app_secret,
        access_token="",
        phone_number_id="",
    )


@pytest.fixture()
def api_client(
    test_settings: Settings,
    db: DatabaseManager,
    catalog_manager: CatalogManager,
    fallback_ai_engine: ConversationalAIEngine,
    orchestrator: MessageOrchestrator,
    meta_adapter: MetaCloudAdapter,
) -> TestClient:
    app = create_app(
        settings=test_settings,
        db=db,
        catalog_manager=catalog_manager,
        ai_engine=fallback_ai_engine,
        orchestrator=orchestrator,
        meta_adapter=meta_adapter,
        enable_file_logging=False,
    )
    return TestClient(app)
