"""One-command self-diagnostic & end-to-end verification suite for WhatsApp AI Concierge.

Validates:
1. Python runtime & required dependencies
2. Port availability
3. SQLite WAL mode & schema integrity
4. Persona & demo UI assets
5. End-to-end FastAPI flows (Health, /demo, Meta & Twilio webhooks, multi-item auto-quote,
   B2B regex + BANT scoring, Agensi enrichment endpoint, and 6-second Gemini timeout failover)
"""

from __future__ import annotations

import importlib
import socket
import sys
import tempfile
import time
from pathlib import Path
from typing import Callable

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from db_manager import DBManager  # noqa: E402
from setup_env import DEMO_CATALOG  # noqa: E402


class _SlowGeminiClient:
    """Simulated slow Gemini client (`models.generate_content`) to verify automatic failover."""

    class _Models:
        def generate_content(self, **kwargs):
            time.sleep(0.35)
            return type("Resp", (), {"text": "too slow"})()

    def __init__(self) -> None:
        self.models = self._Models()


def _check_python_and_deps() -> str:
    if sys.version_info < (3, 10):
        raise RuntimeError(f"Python 3.10+ required; found {sys.version.split()[0]}")
    required = ("fastapi", "uvicorn", "httpx", "pydantic", "dotenv")
    missing = []
    for mod in required:
        try:
            importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        raise RuntimeError(f"Missing required packages: {', '.join(missing)}")
    genai_status = "installed" if importlib.util.find_spec("google.genai") else "optional/not-installed"
    return f"Python {sys.version.split()[0]}, core deps OK (google-genai: {genai_status})"


def _check_port(port: int = 8000) -> str:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.settimeout(0.5)
        in_use = sock.connect_ex(("127.0.0.1", port)) == 0
    if in_use:
        return f"Port {port} currently in use (set API_PORT to another port if needed)"
    return f"Port {port} is available"


def _check_assets() -> str:
    required_files = [
        PACKAGE_ROOT / "SKILL.md",
        PACKAGE_ROOT / "scripts" / "requirements.txt",
        PACKAGE_ROOT / "assets" / "demo_ui.html",
        PACKAGE_ROOT / "assets" / "personas" / "b2b_sdr_qualifier.md",
        PACKAGE_ROOT / "assets" / "personas" / "ecommerce_closer.md",
        PACKAGE_ROOT / "assets" / "personas" / "clinic_booking_agent.md",
        PACKAGE_ROOT / "references" / "deployment-guide.md",
        PACKAGE_ROOT / "references" / "meta-webhook-setup.md",
    ]
    missing = [str(p.relative_to(PACKAGE_ROOT)) for p in required_files if not p.exists()]
    if missing:
        raise RuntimeError(f"Missing package files: {', '.join(missing)}")
    return f"All {len(required_files)} skill, persona, UI, and reference files verified"


def _check_sqlite_wal() -> str:
    with tempfile.TemporaryDirectory() as tmpdir:
        db_file = Path(tmpdir) / "doctor_wal_test.db"
        db = DBManager(db_file)
        try:
            mode = db.get_journal_mode()
            tables = set(db.list_tables())
            expected = {"leads", "conversations", "catalog", "quotes", "processed_webhooks"}
            if mode != "wal":
                raise RuntimeError(f"Expected SQLite WAL mode, got '{mode}'")
            if not expected.issubset(tables):
                raise RuntimeError(f"Missing tables: {expected - tables}")
            for item in DEMO_CATALOG:
                db.upsert_catalog_item(item)
            count = db.count_catalog()
            if count < 10:
                raise RuntimeError(f"Expected >=10 catalog items, got {count}")
        finally:
            db.close()
    return f"SQLite WAL mode active, all 5 tables intact, {count} catalog items seeded"


def _check_e2e_api() -> str:
    import os
    os.environ.setdefault("CONCIERGE_SKIP_DEFAULT_APP", "1")
    from fastapi.testclient import TestClient
    from server import create_app

    db = DBManager(":memory:")
    try:
        app = create_app(
            db=db,
            gemini_api_key="",
            verify_token="doctor-verify-token",
            app_secret="",
        )
        client = TestClient(app)

        # 1. Health & /demo UI
        h = client.get("/health")
        assert h.status_code == 200 and h.json()["status"] == "ok", "Health check failed"

        demo = client.get("/demo")
        assert demo.status_code == 200 and "BANT" in demo.text, "/demo UI failed"

        # 2. Meta GET /webhook verification
        ok_wh = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "doctor-verify-token",
                "hub.challenge": "CHALLENGE_OK",
            },
        )
        assert ok_wh.status_code == 200 and ok_wh.text == "CHALLENGE_OK", "Meta GET /webhook valid failed"

        bad_wh = client.get(
            "/webhook",
            params={
                "hub.mode": "subscribe",
                "hub.verify_token": "wrong-token",
                "hub.challenge": "CHALLENGE_OK",
            },
        )
        assert bad_wh.status_code == 403, "Meta GET /webhook invalid token must return 403"

        # 3. Multi-product auto-quote + B2B regex & BANT score via /api/test-chat
        chat = client.post(
            "/api/test-chat",
            json={
                "phone": "+15550108888",
                "name": "Jordan Blake",
                "message": "Hi, I'm CTO at Acme Robotics (jordan@acmerobotics.io). Need a quote for 2 NovaBook Pro 14 and 3 KeyForge Mechanical 75% ASAP, budget $5000.",
                "persona": "b2b_sdr_qualifier",
            },
        )
        assert chat.status_code == 200, f"/api/test-chat failed: {chat.text}"
        data = chat.json()
        assert data["engine_used"] == "local_fallback", f"Expected local_fallback, got {data['engine_used']}"
        assert data["quote"] is not None and len(data["quote"]["items"]) == 2, "Multi-item auto-quote failed"
        assert data["lead"]["email"] == "jordan@acmerobotics.io", "Email regex extraction failed"
        assert data["lead"]["company"] == "Acme Robotics", f"Company extraction failed: {data['lead']['company']}"
        assert data["bant_score"] >= 60, f"Expected BANT >= 60, got {data['bant_score']}"

        # 3b. Verify product names are never misclassified as company names
        prod_only = client.post(
            "/api/test-chat",
            json={
                "phone": "+15550109991",
                "name": "Taylor",
                "message": "Looking at NovaBook Pro 14 and help with KeyForge Mechanical 75%",
            },
        )
        assert prod_only.status_code == 200
        assert prod_only.json()["lead"]["company"] is None, (
            f"Product name misclassified as company: {prod_only.json()['lead']['company']}"
        )

        # 3c. Verify reset_handoff reactivates paused leads cleanly
        ho = client.post(
            "/api/test-chat",
            json={"phone": "+15550109992", "name": "Morgan", "message": "I want to talk to a human advisor"},
        )
        assert ho.status_code == 200 and ho.json()["lead"]["status"] == "needs_human_handoff"
        reactivated = client.post(
            "/api/test-chat",
            json={
                "phone": "+15550109992",
                "name": "Morgan",
                "message": "Show me the catalog",
                "reset_handoff": True,
            },
        )
        assert reactivated.status_code == 200
        assert reactivated.json()["lead"]["status"] == "active", "reset_handoff did not reactivate lead"
        assert "**Hardware**" in reactivated.json()["reply"], "Categorized catalog formatting missing"

        # 3d. Verify structured clinic appointment confirmation & BANT boost
        appt = client.post(
            "/api/test-chat",
            json={
                "phone": "+15550109993",
                "name": "Sarah",
                "persona": "clinic_booking_agent",
                "message": "I want to book a consultation tomorrow at 10:00 AM, email sarah@clinicdemo.io",
            },
        )
        assert appt.status_code == 200
        appt_data = appt.json()
        assert "Appointment Request Confirmed — Ref: APT-" in appt_data["reply"], (
            f"Clinic booking confirmation missing: {appt_data['reply']}"
        )
        assert appt_data["bant_breakdown"]["timeline"] >= 20, "Clinic booking did not boost timeline_pts"
        assert appt_data["bant_breakdown"]["need"] >= 20, "Clinic booking did not boost need_pts"

        # 4. Agensi Tools B2B Enrichment endpoint
        enr = client.post(
            "/api/leads/+15550108888/enrich",
            json={
                "email_verified": True,
                "company_name": "Acme Robotics Inc.",
                "domain": "acmerobotics.io",
                "industry": "Industrial Automation",
                "employee_count": 85,
                "google_rating": 4.8,
                "trustpilot_rating": 4.7,
            },
        )
        assert enr.status_code == 200, f"Enrichment failed: {enr.text}"
        assert enr.json()["bant_score"] >= data["bant_score"], "Enrichment did not maintain/boost BANT"

        # 5. Leads endpoint & Twilio webhook
        leads_res = client.get("/api/leads")
        assert leads_res.status_code == 200 and leads_res.json()["count"] >= 1, "GET /api/leads failed"

        twilio_res = client.post(
            "/webhook/twilio",
            content="From=whatsapp%3A%2B15550107777&Body=Show+me+the+catalog&ProfileName=Sam&MessageSid=SM12345",
            headers={"Content-Type": "application/x-www-form-urlencoded"},
        )
        assert twilio_res.status_code == 200 and "<Response><Message>" in twilio_res.text, "Twilio webhook failed"

        # 6. Meta POST /webhook
        meta_payload = {
            "object": "whatsapp_business_account",
            "entry": [
                {
                    "changes": [
                        {
                            "value": {
                                "contacts": [{"wa_id": "15550106666", "profile": {"name": "Elena"}}],
                                "messages": [
                                    {
                                        "from": "15550106666",
                                        "id": "wamid.DOCTOR_001",
                                        "type": "text",
                                        "text": {"body": "What are your business hours?"},
                                    }
                                ],
                            }
                        }
                    ]
                }
            ],
        }
        meta_res = client.post("/webhook", json=meta_payload)
        assert meta_res.status_code == 200 and meta_res.json()["processed_count"] == 1, "Meta POST /webhook failed"
    finally:
        db.close()

    # 7. Verify strict Gemini timeout automatic failover to local_fallback
    db_timeout = DBManager(":memory:")
    try:
        app_timeout = create_app(
            db=db_timeout,
            gemini_api_key="simulated-key",
            gemini_timeout_seconds=0.05,
            gemini_client=_SlowGeminiClient(),
        )
        t_client = TestClient(app_timeout)
        res = t_client.post(
            "/api/test-chat",
            json={"phone": "+15550104444", "message": "Price for SoundPulse ANC Pro"},
        )
        assert res.status_code == 200
        assert res.json()["engine_used"] == "local_fallback", "Gemini timeout failover did not trigger"
    finally:
        db_timeout.close()

    return "All 7 E2E API checks passed (health, /demo, Meta, Twilio, multi-quote, B2B enrich, timeout failover)"


def run_doctor() -> int:
    checks: list[tuple[str, Callable[[], str]]] = [
        ("Runtime & Dependencies", _check_python_and_deps),
        ("Port Availability", _check_port),
        ("Package Assets & Guides", _check_assets),
        ("SQLite WAL & Schema", _check_sqlite_wal),
        ("End-to-End FastAPI & Fallback", _check_e2e_api),
    ]

    print("=" * 72)
    print("  WHATSAPP AI CONCIERGE — SYSTEM DOCTOR")
    print("=" * 72)
    failures = 0
    for label, fn in checks:
        try:
            detail = fn()
            print(f"  [PASS] {label:<30} -> {detail}")
        except Exception as exc:
            failures += 1
            print(f"  [FAIL] {label:<30} -> {exc}")

    print("=" * 72)
    if failures == 0:
        print("  ALL CHECKS PASSED. Ready to launch: python whatsapp-ai-concierge/scripts/server.py")
        return 0
    print(f"  {failures} CHECK(S) FAILED.")
    return 1


if __name__ == "__main__":
    sys.exit(run_doctor())
