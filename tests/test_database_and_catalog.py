"""Unit tests for SQLite persistence and semantic/token catalog management."""

from __future__ import annotations

from pathlib import Path

from core.catalog_manager import CatalogManager
from core.database import DatabaseManager


def test_sqlite_schema_autocreation_in_memory(db: DatabaseManager) -> None:
    tables = set(db.list_tables())
    expected = {"conversations", "messages", "catalog_items", "customer_leads"}
    assert expected.issubset(tables)


def test_catalog_seeding_is_idempotent(db: DatabaseManager, sample_catalog_path: Path) -> None:
    manager = CatalogManager(db, currency="USD")
    first_load = manager.load_from_json(sample_catalog_path)
    assert first_load["products"] >= 5
    assert first_load["faqs"] >= 4
    total_after_first = db.count_catalog_items()

    # Running ensure_seeded again should not duplicate items
    seeded_again = manager.ensure_seeded(sample_catalog_path)
    assert seeded_again is False

    # Re-loading JSON should upsert cleanly without increasing row count
    manager.load_from_json(sample_catalog_path)
    assert db.count_catalog_items() == total_after_first


def test_catalog_semantic_synonym_and_sku_search(catalog_manager: CatalogManager) -> None:
    # Synonym search: "portátil" -> NovaBook Pro 14 (laptop)
    laptop_hits = catalog_manager.search("¿Cuánto cuesta la portátil?", item_type="product")
    assert laptop_hits
    assert laptop_hits[0]["sku"] == "NT-LAP-01"

    # Synonym search with accents: "audífonos" -> SoundPulse ANC Pro
    audio_hits = catalog_manager.search("tienen audífonos bluetooth?", item_type="product")
    assert audio_hits
    assert audio_hits[0]["sku"] == "NT-AUD-01"

    # Direct SKU match
    sku_hits = catalog_manager.search("precio del NT-MON-01", item_type="product")
    assert sku_hits
    assert sku_hits[0]["sku"] == "NT-MON-01"

    # FAQ search
    faq_hits = catalog_manager.search("¿Cómo puedo pagar mi compra?", item_type="faq")
    assert faq_hits
    assert faq_hits[0]["sku"] == "FAQ-PAGOS"


def test_conversation_history_window_and_leads(db: DatabaseManager) -> None:
    conv = db.get_or_create_conversation("+15550001111", channel="cli", customer_name="Ana")
    conv_id = int(conv["id"])

    for idx in range(12):
        role = "user" if idx % 2 == 0 else "assistant"
        db.add_message(conv_id, role, f"Mensaje #{idx}", intent="general", engine_used="fallback_local")

    recent = db.get_recent_messages(conv_id, limit=5)
    assert len(recent) == 5
    assert [m["content"] for m in recent] == [
        "Mensaje #7",
        "Mensaje #8",
        "Mensaje #9",
        "Mensaje #10",
        "Mensaje #11",
    ]

    lead_id = db.create_lead(
        conversation_id=conv_id,
        user_id="+15550001111",
        customer_name="Ana",
        interested_sku="NT-LAP-01",
        product_name="NovaBook Pro 14",
        quantity=2,
        estimated_total=2398.0,
        notes="Quiero comprar 2 laptops",
    )
    leads = db.get_leads("+15550001111")
    assert len(leads) == 1
    assert leads[0]["id"] == lead_id
    assert leads[0]["estimated_total"] == 2398.0
