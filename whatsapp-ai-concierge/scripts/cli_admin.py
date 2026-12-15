"""CLI administration panel for metrics, qualified BANT leads, quotes, and CSV export."""

from __future__ import annotations

import argparse
import csv
import os
import sys
from pathlib import Path

SCRIPT_DIR = Path(__file__).resolve().parent
PACKAGE_ROOT = SCRIPT_DIR.parent
if str(SCRIPT_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPT_DIR))

from db_manager import DBManager  # noqa: E402


def _resolve_db_path(custom_path: str | None) -> Path:
    raw = custom_path or os.getenv("DB_PATH", str(PACKAGE_ROOT / "data" / "concierge.db"))
    path = Path(raw)
    return path if path.is_absolute() else PACKAGE_ROOT / path


def cmd_metrics(db: DBManager) -> None:
    m = db.get_metrics()
    print("=" * 62)
    print("  WHATSAPP AI CONCIERGE — SALES & LEAD METRICS")
    print("=" * 62)
    print(f"  Total Leads          : {m['total_leads']}")
    print(f"  Qualified Leads (70+): {m['qualified_leads']}")
    print(f"  Enriched B2B Leads   : {m['enriched_leads']}")
    print(f"  Human Handoff Queue  : {m['handoff_leads']}")
    print(f"  Average BANT Score   : {m['avg_bant_score']} / 100")
    print(f"  Quotes Generated     : {m['total_quotes']}")
    print(f"  Quoted Pipeline      : ${m['pipeline_value']:,.2f}")
    print(f"  Total Messages       : {m['total_messages']} (Gemini: {m['gemini_replies']} | Fallback: {m['fallback_replies']})")
    print(f"  Catalog Entries      : {m['catalog_items']}")
    print("=" * 62)


def cmd_leads(db: DBManager, min_score: int, stage: str | None, limit: int) -> None:
    leads = db.list_leads(min_score=min_score, stage=stage, limit=limit)
    if not leads:
        print("No leads match the selected filters.")
        return

    header = f"{'PHONE':<18} {'NAME':<18} {'COMPANY':<18} {'EMAIL':<26} {'BANT':>5} {'STAGE':<11} {'ENRICHED':<8}"
    print(header)
    print("-" * len(header))
    for lead in leads:
        enriched = "YES" if lead.get("enrichment") else "NO"
        print(
            f"{str(lead['phone'])[:17]:<18} "
            f"{str(lead.get('name') or '-')[:17]:<18} "
            f"{str(lead.get('company') or '-')[:17]:<18} "
            f"{str(lead.get('email') or '-')[:25]:<26} "
            f"{int(lead['bant_score']):>5} "
            f"{str(lead['stage'])[:10]:<11} "
            f"{enriched:<8}"
        )


def cmd_quotes(db: DBManager, limit: int) -> None:
    quotes = db.get_quotes(limit=limit)
    if not quotes:
        print("No quotes generated yet.")
        return

    header = f"{'QUOTE CODE':<18} {'PHONE':<18} {'ITEMS':>6} {'SUBTOTAL':>12} {'DISC%':>6} {'TOTAL':>12}"
    print(header)
    print("-" * len(header))
    for q in quotes:
        print(
            f"{q['quote_code']:<18} "
            f"{str(q['phone'])[:17]:<18} "
            f"{len(q['items']):>6} "
            f"${float(q['subtotal']):>10,.2f} "
            f"{float(q['discount_pct']):>5.1f}% "
            f"${float(q['total']):>10,.2f}"
        )


def cmd_export(db: DBManager, output_path: str, min_score: int) -> None:
    leads = db.list_leads(min_score=min_score, limit=10_000)
    out = Path(output_path)
    out.parent.mkdir(parents=True, exist_ok=True)

    fieldnames = [
        "phone",
        "name",
        "email",
        "company",
        "domain",
        "channel",
        "stage",
        "status",
        "bant_score",
        "bant_budget",
        "bant_authority",
        "bant_need",
        "bant_timeline",
        "email_verified",
        "industry",
        "employee_count",
        "google_rating",
        "trustpilot_rating",
        "created_at",
        "updated_at",
    ]
    with out.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=fieldnames)
        writer.writeheader()
        for lead in leads:
            enr = lead.get("enrichment") or {}
            writer.writerow(
                {
                    "phone": lead["phone"],
                    "name": lead.get("name") or "",
                    "email": lead.get("email") or "",
                    "company": lead.get("company") or "",
                    "domain": lead.get("domain") or "",
                    "channel": lead.get("channel") or "",
                    "stage": lead.get("stage") or "",
                    "status": lead.get("status") or "",
                    "bant_score": lead.get("bant_score", 0),
                    "bant_budget": lead.get("bant_budget", 0),
                    "bant_authority": lead.get("bant_authority", 0),
                    "bant_need": lead.get("bant_need", 0),
                    "bant_timeline": lead.get("bant_timeline", 0),
                    "email_verified": enr.get("email_verified", ""),
                    "industry": enr.get("industry", ""),
                    "employee_count": enr.get("employee_count", ""),
                    "google_rating": enr.get("google_rating", ""),
                    "trustpilot_rating": enr.get("trustpilot_rating", ""),
                    "created_at": lead.get("created_at") or "",
                    "updated_at": lead.get("updated_at") or "",
                }
            )
    print(f"[OK] Exported {len(leads)} leads to {out}")


def main() -> None:
    parser = argparse.ArgumentParser(description="CLI Admin Panel for WhatsApp AI Concierge")
    parser.add_argument("--db-path", type=str, default=None, help="Path to SQLite database.")
    sub = parser.add_subparsers(dest="command", required=True)

    sub.add_parser("metrics", help="Show funnel KPIs and pipeline value.")

    p_leads = sub.add_parser("leads", help="List leads sorted by BANT score.")
    p_leads.add_argument("--min-score", type=int, default=0, help="Filter leads with BANT >= min-score.")
    p_leads.add_argument("--stage", type=str, default=None, help="Filter by stage (new, qualifying, qualified, handoff).")
    p_leads.add_argument("--limit", type=int, default=50, help="Maximum rows to display.")

    p_quotes = sub.add_parser("quotes", help="List auto-generated quotes.")
    p_quotes.add_argument("--limit", type=int, default=30)

    p_export = sub.add_parser("export", help="Export leads to CSV.")
    p_export.add_argument("--output", type=str, default="leads_export.csv", help="Output CSV file path.")
    p_export.add_argument("--min-score", type=int, default=0, help="Minimum BANT score to include.")

    args = parser.parse_args()
    db = DBManager(_resolve_db_path(args.db_path))
    try:
        if args.command == "metrics":
            cmd_metrics(db)
        elif args.command == "leads":
            cmd_leads(db, args.min_score, args.stage, args.limit)
        elif args.command == "quotes":
            cmd_quotes(db, args.limit)
        elif args.command == "export":
            cmd_export(db, args.output, args.min_score)
    finally:
        db.close()


if __name__ == "__main__":
    main()
