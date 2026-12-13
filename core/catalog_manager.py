"""Catalog and FAQ loader with lightweight semantic/token search."""

from __future__ import annotations

import json
import re
import unicodedata
from difflib import SequenceMatcher
from pathlib import Path
from typing import Any

from core.database import DatabaseManager

STOPWORDS: frozenset[str] = frozenset(
    {
        "el",
        "la",
        "los",
        "las",
        "un",
        "una",
        "unos",
        "unas",
        "de",
        "del",
        "al",
        "a",
        "en",
        "con",
        "por",
        "para",
        "que",
        "cual",
        "cuales",
        "como",
        "donde",
        "cuando",
        "cuanto",
        "cuanta",
        "cuesta",
        "vale",
        "precio",
        "precios",
        "tienen",
        "tienes",
        "hay",
        "hola",
        "buenas",
        "quiero",
        "necesito",
        "busco",
        "info",
        "informacion",
        "sobre",
        "me",
        "mi",
        "su",
        "sus",
        "es",
        "son",
        "the",
        "a",
        "an",
        "of",
        "for",
        "to",
        "in",
        "is",
        "are",
        "do",
        "you",
        "have",
        "what",
        "how",
        "much",
    }
)

SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"laptop", "portatil", "computadora", "notebook", "pc"}),
    frozenset({"auriculares", "audifonos", "cascos", "headphones", "audio"}),
    frozenset({"teclado", "keyboard", "mecanico"}),
    frozenset({"mouse", "raton"}),
    frozenset({"monitor", "pantalla", "display"}),
    frozenset({"cargador", "charger", "fuente", "energia"}),
    frozenset({"camara", "webcam", "video"}),
    frozenset({"hub", "dock", "adaptador", "multipuerto"}),
    frozenset({"horario", "horarios", "hora", "horas", "abierto", "abren", "cierran", "atencion"}),
    frozenset({"pago", "pagos", "pagar", "tarjeta", "transferencia", "paypal", "efectivo", "metodos"}),
    frozenset({"envio", "envios", "enviar", "delivery", "domicilio", "entrega", "entregas", "despacho"}),
    frozenset({"garantia", "devolucion", "devoluciones", "cambio", "reembolso", "falla"}),
    frozenset({"ubicacion", "direccion", "tienda", "sucursal", "retiro", "donde"}),
)


def normalize_text(text: str) -> str:
    """Lowercase and strip accents/punctuation for reliable Spanish/English matching."""
    decomposed = unicodedata.normalize("NFKD", text.lower())
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\-\s]", " ", without_accents)


def tokenize(text: str, remove_stopwords: bool = True) -> set[str]:
    """Tokenize normalized text into meaningful keywords."""
    normalized = normalize_text(text)
    raw_tokens = [tok for tok in normalized.split() if len(tok) >= 2]
    if not remove_stopwords:
        return set(raw_tokens)
    filtered = {tok for tok in raw_tokens if tok not in STOPWORDS}
    return filtered if filtered else set(raw_tokens)


def expand_synonyms(tokens: set[str]) -> set[str]:
    """Expand tokens using lightweight domain synonym clusters."""
    expanded = set(tokens)
    for group in SYNONYM_GROUPS:
        if expanded & group:
            expanded.update(group)
    return expanded


class CatalogManager:
    """Manages loading, querying, and formatting product/FAQ catalog entries."""

    def __init__(self, db: DatabaseManager, currency: str = "USD") -> None:
        self.db = db
        self.currency = currency

    def load_from_json(self, json_path: str | Path) -> dict[str, int]:
        """Load products and FAQs from a JSON file into SQLite `catalog_items`."""
        path = Path(json_path)
        if not path.exists():
            raise FileNotFoundError(f"Catalog file not found: {path}")

        data = json.loads(path.read_text(encoding="utf-8"))
        product_count = 0
        faq_count = 0

        for product in data.get("products", []):
            entry = {
                "sku": product["sku"],
                "item_type": "product",
                "name": product["name"],
                "category": product.get("category", "General"),
                "price": float(product.get("price", 0.0)),
                "stock": int(product.get("stock", 0)),
                "description": product.get("description", ""),
                "tags": product.get("tags", []),
            }
            self.db.upsert_catalog_item(entry)
            product_count += 1

        for faq in data.get("faqs", []):
            entry = {
                "sku": faq["sku"],
                "item_type": "faq",
                "name": faq["name"],
                "category": faq.get("category", "FAQ"),
                "price": 0.0,
                "stock": 0,
                "description": faq.get("description", ""),
                "tags": faq.get("tags", []),
            }
            self.db.upsert_catalog_item(entry)
            faq_count += 1

        return {"products": product_count, "faqs": faq_count}

    def ensure_seeded(self, json_path: str | Path) -> bool:
        """Seed the SQLite catalog automatically if it is currently empty."""
        if self.db.count_catalog_items() > 0:
            return False
        self.load_from_json(json_path)
        return True

    def list_products(self) -> list[dict[str, Any]]:
        """Return all products stored in the catalog."""
        return self.db.get_all_catalog_items(item_type="product")

    def list_faqs(self) -> list[dict[str, Any]]:
        """Return all FAQ entries stored in the catalog."""
        return self.db.get_all_catalog_items(item_type="faq")

    def get_by_sku(self, sku: str) -> dict[str, Any] | None:
        """Fetch an item by exact SKU (case-insensitive)."""
        return self.db.get_catalog_item_by_sku(sku)

    def search(
        self,
        query: str,
        item_type: str | None = None,
        limit: int = 5,
        min_score: float = 0.25,
    ) -> list[dict[str, Any]]:
        """Rank catalog items against `query` using token overlap, synonyms, and fuzzy similarity."""
        items = self.db.get_all_catalog_items(item_type=item_type)
        if not items or not query.strip():
            return []

        norm_query = normalize_text(query)
        raw_tokens = tokenize(query, remove_stopwords=True)
        expanded_tokens = expand_synonyms(raw_tokens)

        scored: list[tuple[float, dict[str, Any]]] = []
        for item in items:
            score = self._score_item(norm_query, raw_tokens, expanded_tokens, item)
            if score >= min_score:
                enriched = dict(item)
                enriched["_score"] = round(score, 3)
                scored.append((score, enriched))

        scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
        return [item for _, item in scored[:limit]]

    def _score_item(
        self,
        norm_query: str,
        raw_tokens: set[str],
        expanded_tokens: set[str],
        item: dict[str, Any],
    ) -> float:
        score = 0.0
        sku_norm = normalize_text(item["sku"]).strip()
        name_norm = normalize_text(item["name"]).strip()
        category_tokens = tokenize(item.get("category", ""), remove_stopwords=False)
        name_tokens = tokenize(item["name"], remove_stopwords=False)
        tag_tokens = set()
        for tag in item.get("tags", []):
            tag_tokens.update(tokenize(str(tag), remove_stopwords=False))
        desc_tokens = tokenize(item.get("description", ""), remove_stopwords=True)

        # Direct SKU match gets highest weight
        if sku_norm and sku_norm in norm_query:
            score += 5.0

        # Exact or substring product name match
        if name_norm and name_norm in norm_query:
            score += 4.0

        # Direct token matches
        score += 2.2 * len(raw_tokens & name_tokens)
        score += 1.6 * len(raw_tokens & tag_tokens)
        score += 1.2 * len(raw_tokens & category_tokens)
        score += 0.6 * len(raw_tokens & desc_tokens)

        # Synonym-expanded matches (slightly lower weight than direct hits)
        synonym_only = expanded_tokens - raw_tokens
        if synonym_only:
            score += 1.2 * len(synonym_only & name_tokens)
            score += 1.1 * len(synonym_only & tag_tokens)
            score += 0.8 * len(synonym_only & category_tokens)
            score += 0.3 * len(synonym_only & desc_tokens)

        # Fuzzy similarity for minor typos against name and tags
        for q_tok in raw_tokens:
            if len(q_tok) < 4:
                continue
            for target_tok in name_tokens | tag_tokens:
                if len(target_tok) < 4 or q_tok == target_tok:
                    continue
                ratio = SequenceMatcher(None, q_tok, target_tok).ratio()
                if ratio >= 0.80:
                    score += ratio * 0.9

        return score

    def build_catalog_context(self, query: str, max_products: int = 8, max_faqs: int = 5) -> str:
        """Build a grounded text snapshot of products and FAQs to inject into LLM prompts."""
        all_products = self.list_products()
        matched_products = self.search(query, item_type="product", limit=max_products)
        products_to_show = matched_products if matched_products else all_products[:max_products]

        # If catalog is small, always include full product list so AI never misses alternatives
        if len(all_products) <= max_products:
            products_to_show = all_products

        matched_faqs = self.search(query, item_type="faq", limit=max_faqs)
        faqs_to_show = matched_faqs if matched_faqs else self.list_faqs()[:max_faqs]

        lines: list[str] = ["=== CATÁLOGO DE PRODUCTOS (DATOS EXACTOS) ==="]
        for prod in products_to_show:
            stock_label = f"{prod['stock']} disponibles" if prod["stock"] > 0 else "AGOTADO (stock: 0)"
            lines.append(
                f"- [{prod['sku']}] {prod['name']} | Categoría: {prod['category']} | "
                f"Precio: ${prod['price']:.2f} {self.currency} | Stock: {stock_label} | "
                f"Descripción: {prod['description']}"
            )

        lines.append("\n=== PREGUNTAS FRECUENTES Y POLÍTICAS ===")
        for faq in faqs_to_show:
            lines.append(f"- {faq['name']}: {faq['description']}")

        return "\n".join(lines)
