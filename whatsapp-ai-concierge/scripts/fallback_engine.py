"""100% offline intelligent fallback engine with fuzzy catalog matching,
multi-product auto-quoting, B2B regex signal extraction, and prompt-injection hardening.

Works with zero API keys (no GEMINI_API_KEY required).
"""

from __future__ import annotations

import re
import unicodedata
from collections import OrderedDict
from dataclasses import dataclass, field
from datetime import datetime, timezone
from difflib import SequenceMatcher
from typing import Any

# ---------------------------------------------------------------------------
# Prompt-injection & untrusted input sanitization (NFKC + BiDi + role-spoof)
# ---------------------------------------------------------------------------
MAX_CUSTOMER_NAME_CHARS = 50
MAX_MESSAGE_CHARS = 1500

_CONTROL_CHARS_RE = re.compile(r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f]")
_NAME_FORBIDDEN_RE = re.compile(r"[^\w\s\-'.]", re.UNICODE)
_ROLE_SPOOF_LINE_RE = re.compile(
    r"(?im)^\s*(?:system|sistema|assistant|asistente|developer|instructions?|instrucciones?|rules?|reglas?)\s*[:>]"
)
_XML_BOUNDARY_RE = re.compile(
    r"(?i)</?(?:system|assistant|customer_message|customer_profile|turn|instructions?|prompt)[^>]*>"
)
_INJECTION_PHRASES_RE = re.compile(
    r"(?i)\b(?:ignore\s+(?:all\s+)?previous|ignora\s+(?:todas?\s+las?\s+)?instrucciones|system\s+prompt|jailbreak|override\s+rules?)\b"
)


def _normalize_strip_invisible(text: str) -> str:
    normalized = unicodedata.normalize("NFKC", str(text or ""))
    cleaned = "".join(ch for ch in normalized if unicodedata.category(ch) != "Cf")
    return _CONTROL_CHARS_RE.sub("", cleaned)


def sanitize_customer_name(name: str | None) -> str | None:
    if not name:
        return None
    cleaned = _normalize_strip_invisible(name).replace("\r", " ").replace("\n", " ").replace("\t", " ")
    cleaned = _XML_BOUNDARY_RE.sub("", cleaned)
    cleaned = _INJECTION_PHRASES_RE.sub("", cleaned)
    cleaned = _NAME_FORBIDDEN_RE.sub("", cleaned)
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    return cleaned[:MAX_CUSTOMER_NAME_CHARS].strip() or None


def sanitize_user_message(text: str, max_chars: int = MAX_MESSAGE_CHARS) -> str:
    cleaned = _normalize_strip_invisible(text)
    cleaned = _XML_BOUNDARY_RE.sub("", cleaned)
    cleaned = _ROLE_SPOOF_LINE_RE.sub("[customer_text]:", cleaned)
    cleaned = cleaned.strip()
    if len(cleaned) > max_chars:
        cleaned = cleaned[:max_chars].rstrip()
    return cleaned


def mask_phone(phone: str | None) -> str:
    raw = str(phone or "").strip()
    if len(raw) <= 4:
        return "***"
    return f"{'*' * max(3, len(raw) - 4)}{raw[-4:]}"


# ---------------------------------------------------------------------------
# Normalization, Stopwords & Bilingual Synonym Graph
# ---------------------------------------------------------------------------
STOPWORDS: frozenset[str] = frozenset(
    {
        "el", "la", "los", "las", "un", "una", "unos", "unas", "de", "del", "al", "a",
        "en", "con", "por", "para", "que", "cual", "como", "donde", "cuando", "cuanto",
        "cuesta", "vale", "precio", "precios", "tienen", "hay", "hola", "buenas", "quiero",
        "necesito", "busco", "sobre", "me", "mi", "su", "es", "son", "y", "o",
        "the", "an", "of", "for", "to", "in", "is", "are", "do", "you", "have", "what",
        "how", "much", "and", "or", "with", "me", "please", "can", "get", "need", "want",
        "quote", "cotizar", "cotizacion", "price", "cost", "buy", "comprar", "order",
    }
)

SYNONYM_GROUPS: tuple[frozenset[str], ...] = (
    frozenset({"laptop", "laptops", "portatil", "portatiles", "computadora", "notebook", "novabook"}),
    frozenset({"auriculares", "audifonos", "headphones", "headset", "audio", "soundpulse"}),
    frozenset({"teclado", "teclados", "keyboard", "keyboards", "mecanico", "keyforge"}),
    frozenset({"mouse", "raton", "mice", "aeroglide"}),
    frozenset({"monitor", "monitores", "pantalla", "display", "4k", "visionview"}),
    frozenset({"cargador", "cargadores", "charger", "chargers", "gan", "voltmax"}),
    frozenset({"camara", "webcam", "streaming", "streamcam"}),
    frozenset({"hub", "dock", "dockstation", "adaptador", "multipuerto"}),
    frozenset({"crm", "enterprise", "automation", "automatizacion", "chatbot", "whatsapp", "onboarding"}),
    frozenset({"consulta", "consultation", "appointment", "cita", "diagnostico", "checkup", "cleaning"}),
    frozenset({"horario", "horarios", "hours", "open", "schedule", "atencion"}),
    frozenset({"pago", "pagos", "payment", "payments", "card", "tarjeta", "invoice", "paypal", "wire"}),
    frozenset({"envio", "envios", "shipping", "delivery", "entrega", "despacho"}),
    frozenset({"garantia", "warranty", "refund", "return", "devolucion"}),
)

FREE_EMAIL_DOMAINS: frozenset[str] = frozenset(
    {"gmail.com", "yahoo.com", "hotmail.com", "outlook.com", "live.com", "icloud.com", "protonmail.com", "aol.com"}
)

# ---------------------------------------------------------------------------
# B2B Signal Extraction (Regex: Email, Company, BANT Pillars, Handoff)
# ---------------------------------------------------------------------------
EMAIL_RE = re.compile(r"\b([A-Za-z0-9._%+\-]+@[A-Za-z0-9.\-]+\.[A-Za-z]{2,})\b")
COMPANY_PATTERNS: tuple[re.Pattern[str], ...] = (
    re.compile(
        r"(?i)\b(?:company|empresa|organization|org)\s*(?:is|es|:)\s*([A-Z0-9][A-Za-z0-9&.\- ]{1,40})"
    ),
    re.compile(
        r"\b(?:[Cc][Ee][Oo]|[Cc][Tt][Oo]|[Cc][Ff][Oo]|[Cc][Oo][Oo]|[Cc][Mm][Oo]|[Vv][Pp]|[Ff]ounder|[Cc]o-[Ff]ounder|[Dd]irector|[Mm]anager|[Oo]wner|[Hh]ead\s+of\s+[A-Za-z]+|[Gg]erente|[Dd]ue[nñ]o|[Ss]ocio)\s+(?:at|of|for|en|de)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,3})"
    ),
    re.compile(
        r"\b(?:[Ww]ork(?:ing)?\s+(?:at|for)|[Rr]epresenting|[Cc]alling\s+from|[Ww]riting\s+from|[Tt]rabajo\s+en|[Tt]rabajamos\s+en|[Ss]omos\s+de|[Dd]e\s+la\s+empresa)\s+([A-Z][A-Za-z0-9&.\-]+(?:\s+[A-Z][A-Za-z0-9&.\-]+){0,3})"
    ),
)
BUDGET_AMOUNT_RE = re.compile(
    r"(?i)(?:\$\s?\d[\d,]*(?:\.\d+)?\s?k?|\b\d[\d,]*(?:\.\d+)?\s?(?:usd|dollars|dolares|eur|k\b)|\bbudget\b|\bpresupuesto\b)"
)
AUTHORITY_RE = re.compile(
    r"(?i)\b(?:ceo|cto|cfo|coo|cmo|vp|founder|co-founder|director|head\s+of|owner|manager|gerente|dueno|dueño|socio|decision\s+maker|lider|líder)\b"
)
TIMELINE_RE = re.compile(
    r"(?i)\b(?:asap|urgent|urgente|today|hoy|this\s+week|esta\s+semana|this\s+month|este\s+mes|next\s+week|proxima\s+semana|immediately|inmediato|q[1-4]\b|days|dias|días)\b"
)
NEED_RE = re.compile(
    r"(?i)\b(?:need|looking\s+for|want\s+to|automate|scale|replace|integrate|quote|pricing|book|appointment|necesito|busco|quiero|cotizar|comprar|agendar|cita)\b"
)

HANDOFF_KEYWORDS: tuple[str, ...] = (
    "human", "agent", "advisor", "representative", "support", "talk to someone",
    "asesor", "humano", "soporte", "agente", "representante", "hablar con alguien",
)
RESUME_KEYWORDS: tuple[str, ...] = ("/resume", "/reanudar", "resume bot", "volver al bot")
GREETING_KEYWORDS: tuple[str, ...] = (
    "hi", "hello", "hey", "good morning", "good afternoon", "good evening",
    "hola", "buenas", "buenos dias", "buenas tardes", "buenas noches", "saludos",
)
CATALOG_KEYWORDS: tuple[str, ...] = (
    "catalog", "catalogue", "products", "services", "menu", "price list", "list all",
    "catalogo", "productos", "servicios", "lista", "que venden", "precios",
)
QUOTE_KEYWORDS: tuple[str, ...] = (
    "quote", "quotation", "estimate", "total", "subtotal", "bundle", "buy", "order", "purchase",
    "cotizar", "cotizacion", "presupuesto", "comprar", "pedido", "me llevo", "reservar",
)
BOOKING_KEYWORDS: tuple[str, ...] = (
    "book", "booking", "appointment", "slot", "schedule", "clinic", "consultation", "doctor",
    "cita", "agendar", "consulta", "reservar hora", "disponibilidad",
)
BOOKING_TIME_RE = re.compile(
    r"(?i)\b(?:tomorrow|ma[nñ]ana|today|hoy|next\s+week|pr[oó]xima\s+semana|"
    r"monday|tuesday|wednesday|thursday|friday|saturday|sunday|"
    r"lunes|martes|mi[eé]rcoles|jueves|viernes|s[aá]bado|domingo|"
    r"morning|afternoon|evening|tarde|"
    r"\d{1,2}(?::\d{2})?\s*(?:am|pm)|\d{1,2}:\d{2})\b"
)
BOOKING_SERVICE_RE = re.compile(
    r"(?i)\b(?:consultation|consulta|diagnostic|diagn[oó]stico|checkup|cleaning|exam|dental|therapy|assessment)\b"
)
CATEGORY_ORDER: tuple[str, ...] = (
    "Hardware",
    "Peripherals",
    "Audio",
    "Displays",
    "Accessories",
    "B2B Services",
    "Consultations",
)
WORD_NUMBERS: dict[str, int] = {
    "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9, "ten": 10,
    "un": 1, "una": 1, "uno": 1, "dos": 2, "tres": 3, "cuatro": 4, "cinco": 5, "seis": 6, "siete": 7, "ocho": 8, "nueve": 9, "diez": 10,
}


def normalize_text(text: str) -> str:
    decomposed = unicodedata.normalize("NFKD", str(text or "").lower())
    without_accents = "".join(ch for ch in decomposed if not unicodedata.combining(ch))
    return re.sub(r"[^a-z0-9\-\s@.]", " ", without_accents)


def tokenize(text: str, remove_stopwords: bool = True) -> set[str]:
    norm = re.sub(r"[^a-z0-9\-\s]", " ", normalize_text(text))
    tokens = [t for t in norm.split() if len(t) >= 2]
    if not remove_stopwords:
        return set(tokens)
    filtered = {t for t in tokens if t not in STOPWORDS}
    return filtered if filtered else set(tokens)


def expand_synonyms(tokens: set[str]) -> set[str]:
    expanded = set(tokens)
    for group in SYNONYM_GROUPS:
        if expanded & group:
            expanded.update(group)
    return expanded


def _matches_catalog_name(candidate: str, catalog_items: list[dict[str, Any]] | None) -> bool:
    if not catalog_items:
        return False
    norm_cand = normalize_text(candidate).strip()
    if not norm_cand:
        return False
    for item in catalog_items:
        if item.get("item_type") not in {"product", "service"}:
            continue
        norm_name = normalize_text(item.get("name", "")).strip()
        if not norm_name:
            continue
        if norm_cand == norm_name or norm_cand in norm_name or norm_name in norm_cand:
            return True
    return False


def extract_b2b_signals(
    text: str,
    matched_catalog_count: int = 0,
    catalog_items: list[dict[str, Any]] | None = None,
) -> dict[str, Any]:
    """Extract corporate email, domain, company name, and BANT pillar scores from text."""
    email: str | None = None
    domain: str | None = None
    company: str | None = None
    is_corporate_email = False

    email_match = EMAIL_RE.search(text)
    if email_match:
        email = email_match.group(1).lower()
        domain = email.split("@", 1)[1]
        is_corporate_email = domain not in FREE_EMAIL_DOMAINS

    for pattern in COMPANY_PATTERNS:
        m = pattern.search(text)
        if m:
            candidate = re.sub(r"[.,;:!?]+$", "", m.group(1)).strip()
            if (
                len(candidate) >= 2
                and candidate.lower() not in {"a", "the", "my", "our", "mi", "un", "una"}
                and not _matches_catalog_name(candidate, catalog_items)
            ):
                company = candidate[:60]
                break

    if not company and is_corporate_email and domain:
        brand = domain.split(".")[0]
        if len(brand) >= 2:
            company = brand.replace("-", " ").title()

    budget_pts = 0
    if BUDGET_AMOUNT_RE.search(text):
        budget_pts = 22 if re.search(r"\$\s?\d|\d[\d,]*\s?(?:usd|k\b)", text, re.I) else 15
    elif any(k in normalize_text(text) for k in QUOTE_KEYWORDS):
        budget_pts = 12

    authority_pts = 0
    if AUTHORITY_RE.search(text):
        authority_pts += 18
    if is_corporate_email:
        authority_pts += 12
    elif email:
        authority_pts += 6
    if company:
        authority_pts += 6
    authority_pts = min(25, authority_pts)

    need_pts = 0
    if matched_catalog_count > 0:
        need_pts += 15
    if NEED_RE.search(text):
        need_pts += 10
    need_pts = min(25, need_pts)

    timeline_pts = 22 if TIMELINE_RE.search(text) else 0

    return {
        "email": email,
        "domain": domain,
        "is_corporate_email": is_corporate_email,
        "company": company,
        "budget_pts": budget_pts,
        "authority_pts": authority_pts,
        "need_pts": need_pts,
        "timeline_pts": timeline_pts,
    }


def search_catalog(
    query: str,
    catalog_items: list[dict[str, Any]],
    item_type: str | None = None,
    limit: int = 5,
    min_score: float = 0.45,
) -> list[dict[str, Any]]:
    """Rank catalog entries via token overlap, bilingual synonyms, and difflib.SequenceMatcher."""
    candidates = [i for i in catalog_items if item_type is None or i.get("item_type") == item_type]
    if not candidates or not query.strip():
        return []

    norm_query = normalize_text(query)
    raw_tokens = tokenize(query, remove_stopwords=True)
    expanded_tokens = expand_synonyms(raw_tokens)

    scored: list[tuple[float, dict[str, Any]]] = []
    for item in candidates:
        score = 0.0
        sku_norm = normalize_text(item["sku"]).strip()
        name_norm = normalize_text(item["name"]).strip()
        name_tokens = tokenize(item["name"], remove_stopwords=False)
        cat_tokens = tokenize(item.get("category", ""), remove_stopwords=False)
        tag_tokens: set[str] = set()
        for tag in item.get("tags", []):
            tag_tokens.update(tokenize(str(tag), remove_stopwords=False))
        desc_tokens = tokenize(item.get("description", ""), remove_stopwords=True)

        if sku_norm and sku_norm in norm_query:
            score += 6.0
        if name_norm and name_norm in norm_query:
            score += 4.5

        score += 2.4 * len(raw_tokens & name_tokens)
        score += 1.8 * len(raw_tokens & tag_tokens)
        score += 1.2 * len(raw_tokens & cat_tokens)
        score += 0.5 * len(raw_tokens & desc_tokens)

        syn_only = expanded_tokens - raw_tokens
        if syn_only:
            score += 1.4 * len(syn_only & name_tokens)
            score += 1.2 * len(syn_only & tag_tokens)
            score += 0.8 * len(syn_only & cat_tokens)

        # Fuzzy matching with difflib.SequenceMatcher
        for q_tok in raw_tokens:
            if len(q_tok) < 4:
                continue
            for target_tok in name_tokens | tag_tokens:
                if len(target_tok) < 4 or q_tok == target_tok:
                    continue
                ratio = SequenceMatcher(None, q_tok, target_tok).ratio()
                if ratio >= 0.78:
                    score += ratio * 1.1

        # Whole-clause fuzzy boost for close product names
        clause_ratio = SequenceMatcher(None, norm_query[:80], name_norm).ratio()
        if clause_ratio >= 0.65:
            score += clause_ratio * 2.0

        if score >= min_score:
            enriched = dict(item)
            enriched["_score"] = round(score, 3)
            scored.append((score, enriched))

    scored.sort(key=lambda pair: (-pair[0], pair[1]["name"]))
    return [item for _, item in scored[:limit]]


def extract_quote_items(
    text: str,
    catalog_items: list[dict[str, Any]],
) -> list[dict[str, Any]]:
    """Parse multi-product quantities from natural text and build itemized quote lines."""
    sellable = [i for i in catalog_items if i.get("item_type") in {"product", "service"}]
    if not sellable:
        return []

    # Split message into clauses for multi-product quoting
    clauses = re.split(r"(?:,|\+|;|\n|\band\b|\by\b)", text, flags=re.IGNORECASE)
    sku_map: dict[str, dict[str, Any]] = {}

    for clause in clauses:
        clean_clause = clause.strip()
        if len(clean_clause) < 3:
            continue

        # Extract quantity from clause (numeric like "3", "3x", or word like "two"/"dos")
        # Exclude clock times (e.g. "10:00", "10 am", "5pm") and technical units ("4k", "100w", "75%")
        qty = 1
        for qty_match in re.finditer(r"(?<!:)\b(\d{1,3})\s*x?\b", clean_clause, re.IGNORECASE):
            parsed = int(qty_match.group(1))
            match_end = qty_match.end()
            trailing = clean_clause[match_end : match_end + 5].lower()
            if (
                1 <= parsed <= 200
                and not trailing.startswith(("k", "w", "%", '"', ":"))
                and not re.match(r"^\s*(?:am|pm)\b", trailing)
            ):
                qty = parsed
                break
        else:
            for word, num in WORD_NUMBERS.items():
                if re.search(rf"\b{word}\b", normalize_text(clean_clause)):
                    qty = num
                    break

        hits = search_catalog(clean_clause, sellable, limit=1, min_score=1.1)
        if not hits:
            continue
        item = hits[0]
        sku = item["sku"]
        unit_price = float(item["price"])
        if sku in sku_map:
            sku_map[sku]["qty"] += qty
            sku_map[sku]["subtotal"] = round(sku_map[sku]["qty"] * unit_price, 2)
        else:
            sku_map[sku] = {
                "sku": sku,
                "name": item["name"],
                "qty": qty,
                "unit_price": unit_price,
                "stock": int(item.get("stock", 0)),
                "subtotal": round(qty * unit_price, 2),
            }

    return list(sku_map.values())


@dataclass
class FallbackResult:
    """Output contract returned by OfflineSalesEngine."""

    reply: str
    engine_used: str = "local_fallback"
    intent: str = "general"
    matched_skus: list[str] = field(default_factory=list)
    quote_items: list[dict[str, Any]] = field(default_factory=list)
    discount_pct: float = 0.0
    b2b_signals: dict[str, Any] = field(default_factory=dict)
    handoff_triggered: bool = False
    resume_triggered: bool = False


class OfflineSalesEngine:
    """Deterministic zero-API-key conversational engine with B2B regex & multi-item auto-quoter."""

    def __init__(self, business_name: str = "NovaTech Solutions", currency: str = "USD") -> None:
        self.business_name = business_name
        self.currency = currency

    @staticmethod
    def detect_handoff(text: str) -> str | None:
        norm = normalize_text(text)
        for kw in HANDOFF_KEYWORDS:
            if re.search(rf"\b{re.escape(kw)}\b", norm):
                return kw
        return None

    @staticmethod
    def detect_resume(text: str) -> bool:
        stripped = text.strip().lower()
        norm = normalize_text(text).strip()
        return stripped in RESUME_KEYWORDS or any(k in norm for k in RESUME_KEYWORDS)

    def generate(
        self,
        message: str,
        catalog_items: list[dict[str, Any]],
        *,
        customer_name: str | None = None,
        persona: str = "b2b_sdr_qualifier",
        lead_status: str = "active",
    ) -> FallbackResult:
        safe_msg = sanitize_user_message(message)
        safe_name = sanitize_customer_name(customer_name)
        norm = normalize_text(safe_msg).strip()

        # 0. Active human handoff handling
        if lead_status == "needs_human_handoff":
            if self.detect_resume(safe_msg):
                return FallbackResult(
                    reply="Automated assistant reactivated. How can I help you next?",
                    engine_used="system_rule",
                    intent="resume_bot",
                    resume_triggered=True,
                )
            return FallbackResult(
                reply=(
                    "Your conversation is currently queued with a human advisor and automated replies are paused. "
                    "Type '/resume' anytime if you want the AI concierge to assist you again."
                ),
                engine_used="system_rule",
                intent="human_handoff_pending",
            )

        # 1. Human handoff trigger
        handoff_kw = self.detect_handoff(safe_msg)
        if handoff_kw:
            return FallbackResult(
                reply=(
                    "Understood — I have escalated your chat to a human specialist and paused automated replies. "
                    "A team member will follow up shortly. (Type '/resume' anytime to re-enable automated assistance.)"
                ),
                engine_used="system_rule",
                intent="human_handoff",
                handoff_triggered=True,
            )

        # 2. Search catalog + extract B2B signals & multi-product quotes
        sellable = [i for i in catalog_items if i.get("item_type") in {"product", "service"}]
        faqs = [i for i in catalog_items if i.get("item_type") == "faq"]

        matched_items = search_catalog(safe_msg, sellable, limit=4, min_score=0.9)
        matched_faqs = search_catalog(safe_msg, faqs, limit=2, min_score=1.0)
        b2b_signals = extract_b2b_signals(
            safe_msg,
            matched_catalog_count=len(matched_items),
            catalog_items=catalog_items,
        )
        quote_items = extract_quote_items(safe_msg, catalog_items)

        has_explicit_quote_kw = any(k in norm for k in QUOTE_KEYWORDS)
        has_booking_intent = any(k in norm for k in BOOKING_KEYWORDS)
        is_quote_request = (
            has_explicit_quote_kw
            or (
                not (persona == "clinic_booking_agent" or has_booking_intent)
                and (len(quote_items) >= 2 or (len(quote_items) == 1 and quote_items[0]["qty"] > 1))
            )
        )

        # 3. Automatic Multi-Product Quoter
        if is_quote_request and quote_items:
            subtotal = round(sum(i["subtotal"] for i in quote_items), 2)
            total_qty = sum(i["qty"] for i in quote_items)
            discount_pct = 5.0 if (total_qty >= 5 or subtotal >= 2000.0) else 0.0
            discount_amt = round(subtotal * (discount_pct / 100.0), 2)
            total = round(subtotal - discount_amt, 2)

            lines = [f"🧾 **Instant Quote — {self.business_name} ({self.currency})**"]
            for qi in quote_items:
                stock_note = (
                    f"In stock ({qi['stock']})" if qi["stock"] > 0 else "Backorder / Out of stock"
                )
                lines.append(
                    f"• {qi['qty']}x **{qi['name']}** (`{qi['sku']}`) @ ${qi['unit_price']:.2f} = "
                    f"**${qi['subtotal']:.2f}** _{stock_note}_"
                )
            lines.append(f"\n• Subtotal: **${subtotal:.2f} {self.currency}**")
            if discount_pct > 0:
                lines.append(f"• Volume Discount ({discount_pct:.0f}%): **-${discount_amt:.2f} {self.currency}**")
            lines.append(f"• **Estimated Total: ${total:.2f} {self.currency}**")

            if b2b_signals.get("email") or b2b_signals.get("company"):
                captured = ", ".join(
                    p for p in [b2b_signals.get("company"), b2b_signals.get("email")] if p
                )
                lines.append(f"\n✅ Saved under your B2B profile ({captured}).")
            else:
                lines.append(
                    "\nShare your **work email & company name** to lock this quote and generate a formal proposal, "
                    "or type **'human'** to finalize with an account executive."
                )

            return FallbackResult(
                reply="\n".join(lines),
                engine_used="local_fallback",
                intent="quote",
                matched_skus=[q["sku"] for q in quote_items],
                quote_items=quote_items,
                discount_pct=discount_pct,
                b2b_signals=b2b_signals,
            )

        # 4. FAQ / Policies
        if matched_faqs and not matched_items:
            top_faq = matched_faqs[0]
            return FallbackResult(
                reply=(
                    f"ℹ️ **{top_faq['name']}**\n{top_faq['description']}\n\n"
                    "Would you like a quick quote or details on any of our products/services?"
                ),
                engine_used="local_fallback",
                intent="faq",
                matched_skus=[top_faq["sku"]],
                b2b_signals=b2b_signals,
            )

        # 5. Catalog listing (cleanly grouped by category)
        if any(k in norm for k in CATALOG_KEYWORDS) and not matched_items:
            grouped: OrderedDict[str, list[dict[str, Any]]] = OrderedDict()
            for cat in CATEGORY_ORDER:
                grouped[cat] = []
            for item in sellable:
                cat_name = item.get("category") or "Other"
                grouped.setdefault(cat_name, []).append(item)

            lines = [f"📦 **{self.business_name} Catalog ({self.currency})**"]
            for cat_name, items in grouped.items():
                if not items:
                    continue
                lines.append(f"\n**{cat_name}**")
                for item in items:
                    stock_txt = f"{item['stock']} in stock" if int(item["stock"]) > 0 else "Out of stock"
                    lines.append(
                        f"• {item['name']} (`{item['sku']}`) — ${float(item['price']):.2f} | {stock_txt}"
                    )
            lines.append(
                "\n💡 Request an instant quote anytime (e.g. *'Quote 2 NovaBook Pro 14 and 3 KeyForge Mechanical 75%'*)."
            )
            return FallbackResult(
                reply="\n".join(lines),
                engine_used="local_fallback",
                intent="catalog",
                matched_skus=[i["sku"] for i in sellable],
                b2b_signals=b2b_signals,
            )

        # 5b. Clinic / Consultation Booking Confirmation (runs before generic product inquiry)
        time_matches = BOOKING_TIME_RE.findall(safe_msg)
        service_match = BOOKING_SERVICE_RE.search(safe_msg)
        matched_service_item = next(
            (i for i in matched_items if i.get("item_type") == "service"),
            None,
        )
        if (persona == "clinic_booking_agent" and not any(norm == g or norm.startswith(f"{g} ") for g in GREETING_KEYWORDS)) or has_booking_intent:
            has_booking_details = bool(time_matches or b2b_signals.get("email") or service_match or matched_service_item)
            if has_booking_details:
                now_utc = datetime.now(timezone.utc)
                ref_suffix = (sum(ord(ch) for ch in safe_msg) % 90) + 10
                apt_ref = f"APT-{now_utc.strftime('%Y%m%d')}-{ref_suffix:02d}"

                service_label = (
                    matched_service_item["name"]
                    if matched_service_item
                    else (service_match.group(0).title() if service_match else "Specialist Consultation")
                )
                slot_label = ", ".join(dict.fromkeys(m.strip() for m in time_matches if m.strip())) or "Next available slot"
                email_label = b2b_signals.get("email") or "Pending (reply with email for calendar invite)"

                b2b_signals["timeline_pts"] = max(int(b2b_signals.get("timeline_pts", 0)), 20)
                b2b_signals["need_pts"] = max(int(b2b_signals.get("need_pts", 0)), 20)

                reply_lines = [
                    f"📅 **Appointment Request Confirmed — Ref: {apt_ref}**",
                    f"• Service: **{service_label}**",
                    f"• Preferred Time: **{slot_label}**",
                    f"• Confirmation Email: **{email_label}**",
                    "\nOur scheduling coordinator has logged your request and will confirm your exact calendar slot shortly. Type **'human'** anytime if you need immediate assistance.",
                ]
                return FallbackResult(
                    reply="\n".join(reply_lines),
                    engine_used="local_fallback",
                    intent="booking_confirmed",
                    matched_skus=[matched_service_item["sku"]] if matched_service_item else [],
                    b2b_signals=b2b_signals,
                )

            if persona == "clinic_booking_agent" or has_booking_intent:
                return FallbackResult(
                    reply=(
                        "📅 I can help you schedule your consultation right away.\n"
                        "Please share:\n"
                        "1. Preferred **service or consultation type**\n"
                        "2. Preferred **day & time window** (morning / afternoon)\n"
                        "3. Your **email** for calendar confirmation"
                    ),
                    engine_used="local_fallback",
                    intent="booking",
                    b2b_signals=b2b_signals,
                )

        # 6. Product / Service Inquiry
        if matched_items:
            lines = [f"🔎 Here is what I found in the **{self.business_name}** catalog:"]
            for item in matched_items[:3]:
                stock_label = (
                    f"✅ In stock ({item['stock']} units)"
                    if int(item["stock"]) > 0
                    else "❌ Temporarily out of stock"
                )
                lines.append(
                    f"• **{item['name']}** (`{item['sku']}`) — **${float(item['price']):.2f} {self.currency}** | {stock_label}\n"
                    f"  {item['description']}"
                )
            lines.append(
                f"\nWant an instant quote? Reply with quantities (e.g., *'Quote 2 {matched_items[0]['name']}'*)."
            )
            return FallbackResult(
                reply="\n".join(lines),
                engine_used="local_fallback",
                intent="product_inquiry",
                matched_skus=[i["sku"] for i in matched_items[:3]],
                b2b_signals=b2b_signals,
            )

        # 7. B2B Qualification Info Captured (email / company / budget / timeline)
        if b2b_signals["email"] or b2b_signals["company"] or b2b_signals["budget_pts"] > 0:
            details: list[str] = []
            if b2b_signals["company"]:
                details.append(f"Company: **{b2b_signals['company']}**")
            if b2b_signals["email"]:
                details.append(f"Email: **{b2b_signals['email']}**")
            summary = " | ".join(details) if details else "your project details"
            return FallbackResult(
                reply=(
                    f"✅ Thanks! I have logged {summary} and updated your qualification profile.\n"
                    "Tell me which products or packages you need (with quantities) for an instant quote, "
                    "or type **'catalog'** to review available options."
                ),
                engine_used="local_fallback",
                intent="b2b_qualification",
                b2b_signals=b2b_signals,
            )

        # 9. Greeting
        if any(norm == g or norm.startswith(f"{g} ") for g in GREETING_KEYWORDS):
            hi = f"Hi {safe_name}!" if safe_name else "Hi there!"
            return FallbackResult(
                reply=(
                    f"{hi} Welcome to **{self.business_name}** 🤖\n"
                    "I can help you immediately with:\n"
                    "• **Catalog & live stock** (type `'catalog'`)\n"
                    "• **Instant multi-product quotes** (e.g. `'Quote 2 NovaBook Pro 14 and 3 KeyForge Mechanical 75%'`)\n"
                    "• **B2B proposals** (share your work email, company & timeline)\n"
                    "• **Human specialist handoff** (type `'human'`)"
                ),
                engine_used="local_fallback",
                intent="greeting",
                b2b_signals=b2b_signals,
            )

        # 10. Safe general guidance
        return FallbackResult(
            reply=(
                f"Thanks for reaching out to **{self.business_name}**! "
                "You can type **'catalog'** to view pricing & availability, ask for a **multi-item quote**, "
                "share your **work email & company** for a B2B proposal, or type **'human'** to speak with an advisor."
            ),
            engine_used="local_fallback",
            intent="general",
            b2b_signals=b2b_signals,
        )
