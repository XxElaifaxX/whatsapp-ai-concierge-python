"""Thread-safe SQLite persistence manager (WAL mode) for WhatsApp AI Concierge.

Manages leads (with BANT scoring and Agensi enrichment JSON), conversations,
catalog items, multi-product quotes, and webhook idempotency records.
"""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _clamp(value: int, low: int = 0, high: int = 25) -> int:
    return max(low, min(high, int(value)))


class DBManager:
    """Zero-config SQLite manager supporting WAL mode on disk and `:memory:` for tests."""

    def __init__(self, db_path: str | Path = "data/concierge.db") -> None:
        self.db_path = str(db_path)
        self._lock = threading.RLock()

        if self.db_path != ":memory:":
            Path(self.db_path).parent.mkdir(parents=True, exist_ok=True)

        self._conn = sqlite3.connect(self.db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.execute("PRAGMA foreign_keys = ON;")
            self._conn.execute("PRAGMA busy_timeout = 5000;")
            if self.db_path != ":memory:":
                self._conn.execute("PRAGMA journal_mode = WAL;")
        self._init_schema()

    def _init_schema(self) -> None:
        schema_sql = """
        CREATE TABLE IF NOT EXISTS leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT UNIQUE NOT NULL,
            name TEXT,
            email TEXT,
            company TEXT,
            domain TEXT,
            channel TEXT NOT NULL DEFAULT 'demo',
            stage TEXT NOT NULL DEFAULT 'new',
            bant_budget INTEGER NOT NULL DEFAULT 0,
            bant_authority INTEGER NOT NULL DEFAULT 0,
            bant_need INTEGER NOT NULL DEFAULT 0,
            bant_timeline INTEGER NOT NULL DEFAULT 0,
            bant_score INTEGER NOT NULL DEFAULT 0,
            enrichment_json TEXT NOT NULL DEFAULT '{}',
            status TEXT NOT NULL DEFAULT 'active',
            handoff_reason TEXT,
            notes TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_leads_bant_score
            ON leads(bant_score DESC, updated_at DESC);

        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            phone TEXT NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            intent TEXT,
            engine_used TEXT,
            latency_ms REAL NOT NULL DEFAULT 0.0,
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_conversations_phone_id
            ON conversations(phone, id);

        CREATE TABLE IF NOT EXISTS catalog (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            sku TEXT UNIQUE NOT NULL,
            item_type TEXT NOT NULL DEFAULT 'product',
            name TEXT NOT NULL,
            category TEXT NOT NULL,
            price REAL NOT NULL DEFAULT 0.0,
            stock INTEGER NOT NULL DEFAULT 0,
            description TEXT NOT NULL,
            tags TEXT NOT NULL DEFAULT '[]',
            updated_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_catalog_type
            ON catalog(item_type);

        CREATE TABLE IF NOT EXISTS quotes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            quote_code TEXT UNIQUE NOT NULL,
            phone TEXT NOT NULL,
            items_json TEXT NOT NULL,
            subtotal REAL NOT NULL DEFAULT 0.0,
            discount_pct REAL NOT NULL DEFAULT 0.0,
            total REAL NOT NULL DEFAULT 0.0,
            currency TEXT NOT NULL DEFAULT 'USD',
            status TEXT NOT NULL DEFAULT 'draft',
            created_at TEXT NOT NULL
        );

        CREATE INDEX IF NOT EXISTS idx_quotes_phone
            ON quotes(phone, id DESC);

        CREATE TABLE IF NOT EXISTS processed_webhooks (
            message_id TEXT PRIMARY KEY,
            received_at TEXT NOT NULL
        );
        """
        with self._lock:
            self._conn.executescript(schema_sql)
            self._conn.commit()

    def get_journal_mode(self) -> str:
        with self._lock:
            row = self._conn.execute("PRAGMA journal_mode;").fetchone()
        return str(row[0]).lower() if row else "unknown"

    def list_tables(self) -> list[str]:
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
            ).fetchall()
        return [row["name"] for row in rows]

    # ------------------------------------------------------------------
    # Webhook Deduplication (TTL + Hard Cap)
    # ------------------------------------------------------------------
    def register_webhook_message(
        self,
        message_id: str,
        *,
        retention_days: int = 7,
        max_rows: int = 50_000,
    ) -> bool:
        """Record an incoming provider message ID idempotently; returns False if duplicate."""
        clean_id = (message_id or "").strip()
        if not clean_id:
            return True
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        cutoff = (now_dt - timedelta(days=max(1, int(retention_days)))).isoformat()
        with self._lock:
            self._conn.execute(
                "DELETE FROM processed_webhooks WHERE received_at < ?;",
                (cutoff,),
            )
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO processed_webhooks (message_id, received_at) VALUES (?, ?);",
                (clean_id, now),
            )
            self._conn.execute(
                """
                DELETE FROM processed_webhooks
                WHERE message_id NOT IN (
                    SELECT message_id FROM processed_webhooks
                    ORDER BY received_at DESC
                    LIMIT ?
                );
                """,
                (max(100, int(max_rows)),),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Leads & BANT Qualification
    # ------------------------------------------------------------------
    @staticmethod
    def _deserialize_lead(row: sqlite3.Row) -> dict[str, Any]:
        lead = dict(row)
        try:
            lead["enrichment"] = json.loads(lead.get("enrichment_json") or "{}")
        except (TypeError, json.JSONDecodeError):
            lead["enrichment"] = {}
        lead["bant_breakdown"] = {
            "budget": int(lead.get("bant_budget", 0)),
            "authority": int(lead.get("bant_authority", 0)),
            "need": int(lead.get("bant_need", 0)),
            "timeline": int(lead.get("bant_timeline", 0)),
        }
        return lead

    @staticmethod
    def _derive_stage(score: int, status: str, current_stage: str) -> str:
        if status == "needs_human_handoff":
            return "handoff"
        if current_stage == "closed_won":
            return "closed_won"
        if score >= 70:
            return "qualified"
        if score >= 30:
            return "qualifying"
        return "new"

    def get_or_create_lead(
        self,
        phone: str,
        name: str | None = None,
        channel: str = "demo",
    ) -> dict[str, Any]:
        clean_phone = str(phone).strip()
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM leads WHERE phone = ?;",
                (clean_phone,),
            ).fetchone()
            if row is not None:
                if name and not row["name"]:
                    self._conn.execute(
                        "UPDATE leads SET name = ?, updated_at = ? WHERE phone = ?;",
                        (name, now, clean_phone),
                    )
                    self._conn.commit()
                    row = self._conn.execute(
                        "SELECT * FROM leads WHERE phone = ?;",
                        (clean_phone,),
                    ).fetchone()
                return self._deserialize_lead(row)

            self._conn.execute(
                """
                INSERT INTO leads (phone, name, channel, stage, status, created_at, updated_at)
                VALUES (?, ?, ?, 'new', 'active', ?, ?);
                """,
                (clean_phone, name, channel, now, now),
            )
            self._conn.commit()
            created = self._conn.execute(
                "SELECT * FROM leads WHERE phone = ?;",
                (clean_phone,),
            ).fetchone()
            return self._deserialize_lead(created)

    def get_lead(self, phone: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM leads WHERE phone = ?;",
                (str(phone).strip(),),
            ).fetchone()
        return self._deserialize_lead(row) if row is not None else None

    def list_leads(
        self,
        min_score: int = 0,
        stage: str | None = None,
        limit: int = 100,
    ) -> list[dict[str, Any]]:
        query = "SELECT * FROM leads WHERE bant_score >= ?"
        params: list[Any] = [int(min_score)]
        if stage:
            query += " AND stage = ?"
            params.append(stage)
        query += " ORDER BY bant_score DESC, updated_at DESC LIMIT ?;"
        params.append(int(limit))
        with self._lock:
            rows = self._conn.execute(query, params).fetchall()
        return [self._deserialize_lead(r) for r in rows]

    def update_lead_signals(
        self,
        phone: str,
        *,
        name: str | None = None,
        email: str | None = None,
        company: str | None = None,
        domain: str | None = None,
        budget_pts: int = 0,
        authority_pts: int = 0,
        need_pts: int = 0,
        timeline_pts: int = 0,
        status: str | None = None,
        handoff_reason: str | None = None,
        notes: str | None = None,
        channel: str = "demo",
    ) -> dict[str, Any]:
        """Monotonically update BANT sub-scores, contact fields, and qualification stage."""
        lead = self.get_or_create_lead(phone, name=name, channel=channel)
        now = _utc_now()

        new_budget = _clamp(max(lead["bant_budget"], budget_pts) if budget_pts else lead["bant_budget"])
        new_authority = _clamp(
            max(lead["bant_authority"], authority_pts) if authority_pts else lead["bant_authority"]
        )
        new_need = _clamp(max(lead["bant_need"], need_pts) if need_pts else lead["bant_need"])
        new_timeline = _clamp(
            max(lead["bant_timeline"], timeline_pts) if timeline_pts else lead["bant_timeline"]
        )
        total_score = min(100, new_budget + new_authority + new_need + new_timeline)

        final_status = status or lead["status"]
        final_stage = self._derive_stage(total_score, final_status, lead["stage"])
        final_name = name or lead["name"]
        final_email = email or lead["email"]
        final_company = company or lead["company"]
        final_domain = domain or lead["domain"]
        final_handoff = handoff_reason if status == "needs_human_handoff" else (
            None if status == "active" else lead["handoff_reason"]
        )
        final_notes = notes if notes is not None else lead["notes"]

        with self._lock:
            self._conn.execute(
                """
                UPDATE leads
                SET name = ?, email = ?, company = ?, domain = ?,
                    stage = ?, status = ?, handoff_reason = ?, notes = ?,
                    bant_budget = ?, bant_authority = ?, bant_need = ?, bant_timeline = ?,
                    bant_score = ?, updated_at = ?
                WHERE phone = ?;
                """,
                (
                    final_name,
                    final_email,
                    final_company,
                    final_domain,
                    final_stage,
                    final_status,
                    final_handoff,
                    final_notes,
                    new_budget,
                    new_authority,
                    new_need,
                    new_timeline,
                    total_score,
                    now,
                    lead["phone"],
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM leads WHERE phone = ?;", (lead["phone"],)).fetchone()
        return self._deserialize_lead(row)

    def enrich_lead(
        self,
        phone: str,
        enrichment_payload: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist Agensi Tools B2B enrichment JSON and recalculate BANT score."""
        lead = self.get_or_create_lead(phone)
        now = _utc_now()

        merged = dict(lead.get("enrichment") or {})
        merged.update(enrichment_payload)
        merged["enriched_at"] = now

        company = enrichment_payload.get("company_name") or enrichment_payload.get("company") or lead["company"]
        domain = enrichment_payload.get("domain") or lead["domain"]
        email = enrichment_payload.get("email") or lead["email"]

        # Calculate enrichment BANT uplift cleanly within 0..25 per pillar
        budget = int(lead["bant_budget"])
        authority = int(lead["bant_authority"])
        need = int(lead["bant_need"])
        timeline = int(lead["bant_timeline"])

        if enrichment_payload.get("email_verified") is True:
            authority = _clamp(authority + 10)
        if company or domain:
            authority = _clamp(max(authority, 12))
        employee_count = enrichment_payload.get("employee_count")
        if isinstance(employee_count, (int, float)) and employee_count >= 10:
            budget = _clamp(budget + 10)
        elif enrichment_payload.get("revenue_range"):
            budget = _clamp(budget + 8)
        if enrichment_payload.get("google_rating") or enrichment_payload.get("trustpilot_rating"):
            need = _clamp(max(need, 15))

        total_score = min(100, budget + authority + need + timeline)
        final_stage = self._derive_stage(total_score, lead["status"], lead["stage"])

        with self._lock:
            self._conn.execute(
                """
                UPDATE leads
                SET email = ?, company = ?, domain = ?,
                    bant_budget = ?, bant_authority = ?, bant_need = ?, bant_timeline = ?,
                    bant_score = ?, stage = ?, enrichment_json = ?, updated_at = ?
                WHERE phone = ?;
                """,
                (
                    email,
                    company,
                    domain,
                    budget,
                    authority,
                    need,
                    timeline,
                    total_score,
                    final_stage,
                    json.dumps(merged, ensure_ascii=False),
                    now,
                    lead["phone"],
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM leads WHERE phone = ?;", (lead["phone"],)).fetchone()
        return self._deserialize_lead(row)

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    def add_message(
        self,
        phone: str,
        role: str,
        content: str,
        intent: str | None = None,
        engine_used: str | None = None,
        latency_ms: float = 0.0,
    ) -> int:
        now = _utc_now()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO conversations (phone, role, content, intent, engine_used, latency_ms, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?);
                """,
                (str(phone).strip(), role, content, intent, engine_used, float(latency_ms), now),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_recent_messages(self, phone: str, limit: int = 12) -> list[dict[str, Any]]:
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM conversations
                    WHERE phone = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC;
                """,
                (str(phone).strip(), int(limit)),
            ).fetchall()
        return [dict(r) for r in rows]

    # ------------------------------------------------------------------
    # Catalog
    # ------------------------------------------------------------------
    @staticmethod
    def _deserialize_catalog(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["tags"] = json.loads(item.get("tags") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["tags"] = []
        return item

    def upsert_catalog_item(self, item: dict[str, Any]) -> None:
        now = _utc_now()
        tags_json = json.dumps(item.get("tags", []), ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO catalog (
                    sku, item_type, name, category, price, stock, description, tags, updated_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(sku) DO UPDATE SET
                    item_type = excluded.item_type,
                    name = excluded.name,
                    category = excluded.category,
                    price = excluded.price,
                    stock = excluded.stock,
                    description = excluded.description,
                    tags = excluded.tags,
                    updated_at = excluded.updated_at;
                """,
                (
                    item["sku"],
                    item.get("item_type", "product"),
                    item["name"],
                    item.get("category", "General"),
                    float(item.get("price", 0.0)),
                    int(item.get("stock", 0)),
                    item.get("description", ""),
                    tags_json,
                    now,
                ),
            )
            self._conn.commit()

    def get_catalog(self, item_type: str | None = None) -> list[dict[str, Any]]:
        with self._lock:
            if item_type:
                rows = self._conn.execute(
                    "SELECT * FROM catalog WHERE item_type = ? ORDER BY category, name;",
                    (item_type,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM catalog ORDER BY item_type, category, name;"
                ).fetchall()
        return [self._deserialize_catalog(r) for r in rows]

    def get_catalog_by_sku(self, sku: str) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM catalog WHERE UPPER(sku) = UPPER(?);",
                (sku,),
            ).fetchone()
        return self._deserialize_catalog(row) if row is not None else None

    def count_catalog(self, item_type: str | None = None) -> int:
        with self._lock:
            if item_type:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM catalog WHERE item_type = ?;",
                    (item_type,),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM catalog;").fetchone()
        return int(row["cnt"]) if row else 0

    # ------------------------------------------------------------------
    # Quotes
    # ------------------------------------------------------------------
    def create_quote(
        self,
        phone: str,
        items: list[dict[str, Any]],
        currency: str = "USD",
        discount_pct: float = 0.0,
    ) -> dict[str, Any]:
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        subtotal = round(sum(float(i["subtotal"]) for i in items), 2)
        discount_amount = round(subtotal * (float(discount_pct) / 100.0), 2)
        total = round(max(0.0, subtotal - discount_amount), 2)

        with self._lock:
            count_row = self._conn.execute("SELECT COUNT(*) AS cnt FROM quotes;").fetchone()
            seq = int(count_row["cnt"]) + 1 if count_row else 1
            quote_code = f"QT-{now_dt.strftime('%Y%m%d')}-{seq:04d}"
            self._conn.execute(
                """
                INSERT INTO quotes (quote_code, phone, items_json, subtotal, discount_pct, total, currency, status, created_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, 'draft', ?);
                """,
                (
                    quote_code,
                    str(phone).strip(),
                    json.dumps(items, ensure_ascii=False),
                    subtotal,
                    float(discount_pct),
                    total,
                    currency,
                    now,
                ),
            )
            self._conn.commit()
            row = self._conn.execute("SELECT * FROM quotes WHERE quote_code = ?;", (quote_code,)).fetchone()

        result = dict(row)
        result["items"] = items
        result["discount_amount"] = discount_amount
        return result

    def get_quotes(self, phone: str | None = None, limit: int = 50) -> list[dict[str, Any]]:
        with self._lock:
            if phone:
                rows = self._conn.execute(
                    "SELECT * FROM quotes WHERE phone = ? ORDER BY id DESC LIMIT ?;",
                    (str(phone).strip(), int(limit)),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM quotes ORDER BY id DESC LIMIT ?;",
                    (int(limit),),
                ).fetchall()
        results = []
        for r in rows:
            q = dict(r)
            try:
                q["items"] = json.loads(q.get("items_json") or "[]")
            except (TypeError, json.JSONDecodeError):
                q["items"] = []
            results.append(q)
        return results

    # ------------------------------------------------------------------
    # Analytics / Admin Metrics
    # ------------------------------------------------------------------
    def get_metrics(self) -> dict[str, Any]:
        with self._lock:
            lead_stats = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_leads,
                    COALESCE(SUM(CASE WHEN bant_score >= 70 THEN 1 ELSE 0 END), 0) AS qualified_leads,
                    COALESCE(SUM(CASE WHEN status = 'needs_human_handoff' THEN 1 ELSE 0 END), 0) AS handoff_leads,
                    COALESCE(SUM(CASE WHEN enrichment_json != '{}' THEN 1 ELSE 0 END), 0) AS enriched_leads,
                    COALESCE(AVG(bant_score), 0.0) AS avg_bant_score
                FROM leads;
                """
            ).fetchone()
            quote_stats = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_quotes,
                    COALESCE(SUM(total), 0.0) AS pipeline_value
                FROM quotes;
                """
            ).fetchone()
            msg_stats = self._conn.execute(
                """
                SELECT
                    COUNT(*) AS total_messages,
                    COALESCE(SUM(CASE WHEN engine_used = 'gemini' THEN 1 ELSE 0 END), 0) AS gemini_replies,
                    COALESCE(SUM(CASE WHEN engine_used = 'local_fallback' THEN 1 ELSE 0 END), 0) AS fallback_replies
                FROM conversations;
                """
            ).fetchone()

        return {
            "total_leads": int(lead_stats["total_leads"]),
            "qualified_leads": int(lead_stats["qualified_leads"]),
            "handoff_leads": int(lead_stats["handoff_leads"]),
            "enriched_leads": int(lead_stats["enriched_leads"]),
            "avg_bant_score": round(float(lead_stats["avg_bant_score"]), 1),
            "total_quotes": int(quote_stats["total_quotes"]),
            "pipeline_value": round(float(quote_stats["pipeline_value"]), 2),
            "total_messages": int(msg_stats["total_messages"]),
            "gemini_replies": int(msg_stats["gemini_replies"]),
            "fallback_replies": int(msg_stats["fallback_replies"]),
            "catalog_items": self.count_catalog(),
        }

    def close(self) -> None:
        with self._lock:
            self._conn.close()
