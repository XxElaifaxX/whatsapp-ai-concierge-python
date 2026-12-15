"""Zero-config environment bootstrapper for WhatsApp AI Concierge.

Initializes the SQLite database in WAL mode, seeds the demo product/service/FAQ
catalog, and generates `.env.example` and `.gitignore` with safe defaults.
"""

from __future__ import annotations

import argparse
import os
import sys
from pathlib import Path
from typing import Any

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from db_manager import DBManager  # noqa: E402

DEMO_CATALOG: list[dict[str, Any]] = [
    {
        "sku": "NT-LAP-01",
        "item_type": "product",
        "name": "NovaBook Pro 14",
        "category": "Hardware",
        "price": 1199.0,
        "stock": 14,
        "description": "14-inch aluminum workstation laptop, 12-core CPU, 16GB RAM, 512GB NVMe SSD, 14h battery.",
        "tags": ["laptop", "portatil", "notebook", "workstation", "computadora"],
    },
    {
        "sku": "NT-KEY-01",
        "item_type": "product",
        "name": "KeyForge Mechanical 75%",
        "category": "Peripherals",
        "price": 89.5,
        "stock": 35,
        "description": "Compact 75% hot-swap tactile mechanical keyboard with USB-C / Bluetooth multi-host pairing.",
        "tags": ["keyboard", "teclado", "mechanical", "mecanico", "rgb"],
    },
    {
        "sku": "NT-AUD-01",
        "item_type": "product",
        "name": "SoundPulse ANC Pro",
        "category": "Audio",
        "price": 149.0,
        "stock": 28,
        "description": "Wireless Bluetooth 5.3 headset with active noise cancellation and 40h battery life.",
        "tags": ["headphones", "headset", "auriculares", "audifonos", "anc", "audio"],
    },
    {
        "sku": "NT-MON-01",
        "item_type": "product",
        "name": "VisionView 27 4K USB-C",
        "category": "Displays",
        "price": 379.0,
        "stock": 9,
        "description": "27-inch 4K UHD IPS monitor with 65W USB-C Power Delivery and ergonomic stand.",
        "tags": ["monitor", "pantalla", "4k", "display", "usbc"],
    },
    {
        "sku": "NT-MOU-01",
        "item_type": "product",
        "name": "AeroGlide Wireless Mouse",
        "category": "Peripherals",
        "price": 59.0,
        "stock": 0,
        "description": "Ergonomic 16,000 DPI wireless mouse with multi-device Bluetooth switching.",
        "tags": ["mouse", "raton", "wireless", "ergonomic"],
    },
    {
        "sku": "NT-CHG-01",
        "item_type": "product",
        "name": "VoltMax 100W GaN Charger",
        "category": "Accessories",
        "price": 45.0,
        "stock": 50,
        "description": "Compact 100W GaN fast charger with 3x USB-C and 1x USB-A ports.",
        "tags": ["charger", "cargador", "gan", "100w", "usbc"],
    },
    {
        "sku": "SVC-CRM-01",
        "item_type": "service",
        "name": "WhatsApp CRM Automation Setup",
        "category": "B2B Services",
        "price": 950.0,
        "stock": 99,
        "description": "Turnkey WhatsApp Cloud API + CRM sync, BANT lead routing, and webhook hardening.",
        "tags": ["crm", "automation", "whatsapp", "b2b", "enterprise", "onboarding"],
    },
    {
        "sku": "SVC-CLI-01",
        "item_type": "service",
        "name": "Executive Consultation & Diagnostic",
        "category": "Consultations",
        "price": 120.0,
        "stock": 50,
        "description": "45-minute specialist assessment session (in-person or video) with written action plan.",
        "tags": ["consultation", "consulta", "appointment", "cita", "diagnostic", "booking"],
    },
    {
        "sku": "FAQ-HOURS",
        "item_type": "faq",
        "name": "Business Hours",
        "category": "FAQ",
        "price": 0.0,
        "stock": 0,
        "description": "Live sales specialists are available Monday–Friday 9:00–19:00 and Saturdays 10:00–15:00. Our AI concierge responds 24/7.",
        "tags": ["hours", "horario", "horarios", "schedule", "open", "atencion"],
    },
    {
        "sku": "FAQ-PAYMENTS",
        "item_type": "faq",
        "name": "Payment Methods",
        "category": "FAQ",
        "price": 0.0,
        "stock": 0,
        "description": "We accept Visa, Mastercard, ACH/wire transfer, PayPal, and corporate Net-15 invoicing for qualified B2B orders over $1,500 USD.",
        "tags": ["payment", "payments", "pago", "pagos", "card", "tarjeta", "invoice", "wire", "paypal"],
    },
    {
        "sku": "FAQ-SHIPPING",
        "item_type": "faq",
        "name": "Shipping & Delivery",
        "category": "FAQ",
        "price": 0.0,
        "stock": 0,
        "description": "Standard tracked delivery takes 24–72 business hours. Free shipping on orders over $150 USD ($7 flat rate below $150).",
        "tags": ["shipping", "delivery", "envio", "envios", "entrega", "despacho"],
    },
    {
        "sku": "FAQ-WARRANTY",
        "item_type": "faq",
        "name": "Warranty & Returns",
        "category": "FAQ",
        "price": 0.0,
        "stock": 0,
        "description": "Every hardware item includes a 12-month manufacturer warranty and a 15-day hassle-free return policy.",
        "tags": ["warranty", "garantia", "return", "refund", "devolucion"],
    },
]

ENV_EXAMPLE_CONTENT = """# =============================================================================
# WhatsApp AI Concierge — Commercial Skill Configuration
# Copy to `.env` to enable live Gemini AI and Meta/Twilio WhatsApp webhooks.
# Without any API keys, the server runs 100% locally via fallback_engine.py
# and the interactive visual sandbox at http://localhost:8000/demo.
# =============================================================================

BUSINESS_NAME=NovaTech Solutions
CURRENCY=USD
ACTIVE_PERSONA=b2b_sdr_qualifier
WHATSAPP_PROVIDER=meta

# --- SQLite Persistence (WAL mode) ---
DB_PATH=data/concierge.db

# --- Google Gemini API (Optional — 6s timeout auto-fails over to local fallback) ---
GEMINI_API_KEY=
GEMINI_MODEL=gemini-2.5-flash
GEMINI_TIMEOUT_SECONDS=6
GEMINI_MAX_OUTPUT_TOKENS=600

# --- Meta WhatsApp Cloud API ---
WHATSAPP_VERIFY_TOKEN=change-me-verify-token
WHATSAPP_APP_SECRET=
WHATSAPP_ACCESS_TOKEN=
WHATSAPP_PHONE_NUMBER_ID=
WHATSAPP_API_VERSION=v22.0

# --- Twilio WhatsApp (Optional alternative provider) ---
TWILIO_ACCOUNT_SID=
TWILIO_AUTH_TOKEN=
TWILIO_WHATSAPP_NUMBER=

# --- Server ---
API_HOST=0.0.0.0
API_PORT=8000
"""

GITIGNORE_CONTENT = """# Secrets & local runtime files
.env
*.db
*.db-wal
*.db-shm
*.csv
*.log
logs/
data/*.db*

# Python artifacts
__pycache__/
*.py[cod]
.venv/
venv/
.pytest_cache/
"""


def bootstrap_environment(
    db_path: str | Path | None = None,
    target_dir: str | Path | None = None,
    write_templates: bool = True,
    force_templates: bool = False,
) -> dict[str, Any]:
    """Initialize SQLite (WAL), seed demo catalog, and optionally write `.env.example` & `.gitignore`."""
    root = Path(target_dir) if target_dir else PACKAGE_ROOT
    resolved_db = Path(db_path) if db_path else Path(os.getenv("DB_PATH", str(root / "data" / "concierge.db")))
    if not resolved_db.is_absolute() and str(resolved_db) != ":memory:":
        resolved_db = root / resolved_db

    db = DBManager(resolved_db)
    try:
        for item in DEMO_CATALOG:
            db.upsert_catalog_item(item)
        journal_mode = db.get_journal_mode()
        catalog_count = db.count_catalog()
    finally:
        db.close()

    created_files: list[str] = []
    if write_templates:
        env_example = root / ".env.example"
        if force_templates or not env_example.exists():
            env_example.write_text(ENV_EXAMPLE_CONTENT, encoding="utf-8")
            created_files.append(str(env_example))

        gitignore = root / ".gitignore"
        if force_templates or not gitignore.exists():
            gitignore.write_text(GITIGNORE_CONTENT, encoding="utf-8")
            created_files.append(str(gitignore))

    return {
        "db_path": str(resolved_db),
        "journal_mode": journal_mode,
        "catalog_seeded": catalog_count,
        "templates_written": created_files,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description="Initialize WhatsApp AI Concierge environment.")
    parser.add_argument("--db-path", type=str, default=None, help="Custom SQLite database path.")
    parser.add_argument("--force", action="store_true", help="Overwrite .env.example and .gitignore.")
    parser.add_argument("--no-templates", action="store_true", help="Skip creating .env.example and .gitignore.")
    args = parser.parse_args()

    result = bootstrap_environment(
        db_path=args.db_path,
        write_templates=not args.no_templates,
        force_templates=args.force,
    )
    print(
        f"[OK] SQLite initialized at {result['db_path']} "
        f"(journal_mode={result['journal_mode']}, catalog_items={result['catalog_seeded']})"
    )
    for path in result["templates_written"]:
        print(f"[OK] Generated template: {path}")


if __name__ == "__main__":
    main()
