"""Zero-config SQLite persistence layer for conversations, messages, catalog, and leads."""

from __future__ import annotations

import json
import sqlite3
import threading
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


class DatabaseManager:
    """Thread-safe SQLite storage supporting both file paths and `:memory:` databases."""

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
        self._initialize_schema()

    def _initialize_schema(self) -> None:
        """Auto-create all required tables and indexes on startup."""
        schema_sql = """
        CREATE TABLE IF NOT EXISTS conversations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            user_id TEXT UNIQUE NOT NULL,
            customer_name TEXT,
            channel TEXT NOT NULL DEFAULT 'cli',
            status TEXT NOT NULL DEFAULT 'active',
            handoff_reason TEXT,
            created_at TEXT NOT NULL,
            updated_at TEXT NOT NULL
        );

        CREATE TABLE IF NOT EXISTS messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            role TEXT NOT NULL,
            content TEXT NOT NULL,
            intent TEXT,
            engine_used TEXT,
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_messages_conversation_id
            ON messages(conversation_id, id);

        CREATE TABLE IF NOT EXISTS catalog_items (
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

        CREATE INDEX IF NOT EXISTS idx_catalog_item_type
            ON catalog_items(item_type);

        CREATE TABLE IF NOT EXISTS customer_leads (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            conversation_id INTEGER NOT NULL,
            user_id TEXT NOT NULL,
            customer_name TEXT,
            interested_sku TEXT,
            product_name TEXT,
            quantity INTEGER NOT NULL DEFAULT 1,
            estimated_total REAL NOT NULL DEFAULT 0.0,
            notes TEXT,
            status TEXT NOT NULL DEFAULT 'new',
            created_at TEXT NOT NULL,
            FOREIGN KEY (conversation_id) REFERENCES conversations(id) ON DELETE CASCADE
        );

        CREATE INDEX IF NOT EXISTS idx_leads_user_id
            ON customer_leads(user_id);

        CREATE TABLE IF NOT EXISTS processed_webhook_messages (
            message_id TEXT PRIMARY KEY,
            received_at TEXT NOT NULL
        );
        """
        with self._lock:
            self._conn.executescript(schema_sql)
            self._conn.commit()

    def list_tables(self) -> list[str]:
        """Return user-created table names in the SQLite database."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT name FROM sqlite_master WHERE type='table' AND name NOT LIKE 'sqlite_%' ORDER BY name;"
            ).fetchall()
        return [row["name"] for row in rows]

    def register_webhook_message(
        self,
        message_id: str,
        *,
        retention_days: int = 7,
        max_rows: int = 50_000,
    ) -> bool:
        """Record an incoming Meta `wamid` idempotently and prune stale entries by TTL/cap.

        Returns:
            True if the message is new and was recorded; False if already processed.
        """
        clean_id = (message_id or "").strip()
        if not clean_id:
            return True
        now_dt = datetime.now(timezone.utc)
        now = now_dt.isoformat()
        cutoff = (now_dt - timedelta(days=max(1, int(retention_days)))).isoformat()
        with self._lock:
            self._conn.execute(
                "DELETE FROM processed_webhook_messages WHERE received_at < ?;",
                (cutoff,),
            )
            cursor = self._conn.execute(
                "INSERT OR IGNORE INTO processed_webhook_messages (message_id, received_at) VALUES (?, ?);",
                (clean_id, now),
            )
            # Enforce hard cap against table bloat under sustained load
            self._conn.execute(
                """
                DELETE FROM processed_webhook_messages
                WHERE message_id NOT IN (
                    SELECT message_id FROM processed_webhook_messages
                    ORDER BY received_at DESC
                    LIMIT ?
                );
                """,
                (max(100, int(max_rows)),),
            )
            self._conn.commit()
            return cursor.rowcount > 0

    # ------------------------------------------------------------------
    # Conversations
    # ------------------------------------------------------------------
    def get_or_create_conversation(
        self,
        user_id: str,
        channel: str = "cli",
        customer_name: str | None = None,
    ) -> dict[str, Any]:
        """Fetch an existing conversation for `user_id` or create a new active one."""
        now = _utc_now()
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversations WHERE user_id = ?;",
                (user_id,),
            ).fetchone()
            if row is not None:
                if customer_name and not row["customer_name"]:
                    self._conn.execute(
                        "UPDATE conversations SET customer_name = ?, updated_at = ? WHERE id = ?;",
                        (customer_name, now, row["id"]),
                    )
                    self._conn.commit()
                    row = self._conn.execute(
                        "SELECT * FROM conversations WHERE id = ?;",
                        (row["id"],),
                    ).fetchone()
                return dict(row)

            cursor = self._conn.execute(
                """
                INSERT INTO conversations (user_id, customer_name, channel, status, created_at, updated_at)
                VALUES (?, ?, ?, 'active', ?, ?);
                """,
                (user_id, customer_name, channel, now, now),
            )
            self._conn.commit()
            created = self._conn.execute(
                "SELECT * FROM conversations WHERE id = ?;",
                (cursor.lastrowid,),
            ).fetchone()
            return dict(created)

    def get_conversation(self, user_id: str) -> dict[str, Any] | None:
        """Return conversation record for a given `user_id`, if it exists."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM conversations WHERE user_id = ?;",
                (user_id,),
            ).fetchone()
        return dict(row) if row is not None else None

    def update_conversation_status(
        self,
        user_id: str,
        status: str,
        handoff_reason: str | None = None,
    ) -> None:
        """Update conversation status (e.g. `active`, `needs_human_handoff`, `closed`)."""
        now = _utc_now()
        with self._lock:
            self._conn.execute(
                """
                UPDATE conversations
                SET status = ?, handoff_reason = ?, updated_at = ?
                WHERE user_id = ?;
                """,
                (status, handoff_reason, now, user_id),
            )
            self._conn.commit()

    # ------------------------------------------------------------------
    # Messages
    # ------------------------------------------------------------------
    def add_message(
        self,
        conversation_id: int,
        role: str,
        content: str,
        intent: str | None = None,
        engine_used: str | None = None,
    ) -> int:
        """Store a message turn and touch conversation `updated_at`."""
        now = _utc_now()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO messages (conversation_id, role, content, intent, engine_used, created_at)
                VALUES (?, ?, ?, ?, ?, ?);
                """,
                (conversation_id, role, content, intent, engine_used, now),
            )
            self._conn.execute(
                "UPDATE conversations SET updated_at = ? WHERE id = ?;",
                (now, conversation_id),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_recent_messages(self, conversation_id: int, limit: int = 10) -> list[dict[str, Any]]:
        """Return up to `limit` most recent messages in chronological order."""
        with self._lock:
            rows = self._conn.execute(
                """
                SELECT * FROM (
                    SELECT * FROM messages
                    WHERE conversation_id = ?
                    ORDER BY id DESC
                    LIMIT ?
                ) sub
                ORDER BY id ASC;
                """,
                (conversation_id, limit),
            ).fetchall()
        return [dict(row) for row in rows]

    # ------------------------------------------------------------------
    # Catalog & FAQs
    # ------------------------------------------------------------------
    @staticmethod
    def _deserialize_catalog_row(row: sqlite3.Row) -> dict[str, Any]:
        item = dict(row)
        try:
            item["tags"] = json.loads(item.get("tags") or "[]")
        except (TypeError, json.JSONDecodeError):
            item["tags"] = []
        return item

    def upsert_catalog_item(self, item: dict[str, Any]) -> None:
        """Insert or update a catalog product or FAQ entry keyed by SKU."""
        now = _utc_now()
        tags_json = json.dumps(item.get("tags", []), ensure_ascii=False)
        with self._lock:
            self._conn.execute(
                """
                INSERT INTO catalog_items (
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

    def get_all_catalog_items(self, item_type: str | None = None) -> list[dict[str, Any]]:
        """Fetch all catalog items, optionally filtered by `item_type` (`product` or `faq`)."""
        with self._lock:
            if item_type:
                rows = self._conn.execute(
                    "SELECT * FROM catalog_items WHERE item_type = ? ORDER BY category, name;",
                    (item_type,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM catalog_items ORDER BY item_type, category, name;"
                ).fetchall()
        return [self._deserialize_catalog_row(row) for row in rows]

    def get_catalog_item_by_sku(self, sku: str) -> dict[str, Any] | None:
        """Retrieve a single catalog item by its SKU."""
        with self._lock:
            row = self._conn.execute(
                "SELECT * FROM catalog_items WHERE UPPER(sku) = UPPER(?);",
                (sku,),
            ).fetchone()
        return self._deserialize_catalog_row(row) if row is not None else None

    def count_catalog_items(self, item_type: str | None = None) -> int:
        """Count catalog entries in SQLite."""
        with self._lock:
            if item_type:
                row = self._conn.execute(
                    "SELECT COUNT(*) AS cnt FROM catalog_items WHERE item_type = ?;",
                    (item_type,),
                ).fetchone()
            else:
                row = self._conn.execute("SELECT COUNT(*) AS cnt FROM catalog_items;").fetchone()
        return int(row["cnt"]) if row is not None else 0

    # ------------------------------------------------------------------
    # Customer Leads / Orders
    # ------------------------------------------------------------------
    def create_lead(
        self,
        conversation_id: int,
        user_id: str,
        interested_sku: str | None = None,
        product_name: str | None = None,
        quantity: int = 1,
        estimated_total: float = 0.0,
        customer_name: str | None = None,
        notes: str | None = None,
        status: str = "new",
    ) -> int:
        """Record a commercial lead or purchase order intent."""
        now = _utc_now()
        with self._lock:
            cursor = self._conn.execute(
                """
                INSERT INTO customer_leads (
                    conversation_id, user_id, customer_name, interested_sku,
                    product_name, quantity, estimated_total, notes, status, created_at
                )
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?);
                """,
                (
                    conversation_id,
                    user_id,
                    customer_name,
                    interested_sku,
                    product_name,
                    int(quantity),
                    float(estimated_total),
                    notes,
                    status,
                    now,
                ),
            )
            self._conn.commit()
            return int(cursor.lastrowid)

    def get_leads(self, user_id: str | None = None) -> list[dict[str, Any]]:
        """Retrieve captured customer leads, optionally filtered by `user_id`."""
        with self._lock:
            if user_id:
                rows = self._conn.execute(
                    "SELECT * FROM customer_leads WHERE user_id = ? ORDER BY id DESC;",
                    (user_id,),
                ).fetchall()
            else:
                rows = self._conn.execute(
                    "SELECT * FROM customer_leads ORDER BY id DESC;"
                ).fetchall()
        return [dict(row) for row in rows]

    def close(self) -> None:
        """Close the underlying SQLite connection safely."""
        with self._lock:
            self._conn.close()
