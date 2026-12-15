> ### [⚡ Available as an Official Agent Skill on Agensi.io (Claude Code / Cursor / Codex)]([YOUR_AGENSI_SKILL_URL])
> Install the turnkey `whatsapp-ai-concierge` skill directly into **Claude Code**, **Cursor**, or **Codex** to scaffold, enrich B2B leads with Agensi Tools, and launch a live WhatsApp sales & quoting backend in minutes — **no API keys required to start**.

# WhatsApp AI Concierge — Sales, Multi-Product Quoting & B2B Lead Qualification Engine

[![CI — Pytest Suite](https://github.com/XxElaifaxX/whatsapp-ai-concierge-python/actions/workflows/ci.yml/badge.svg)](https://github.com/XxElaifaxX/whatsapp-ai-concierge-python/actions/workflows/ci.yml)
[![Python 3.11+](https://img.shields.io/badge/Python-3.11%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![FastAPI](https://img.shields.io/badge/FastAPI-Meta%20%26%20Twilio-009688?logo=fastapi&logoColor=white)](https://fastapi.tiangolo.com/)
[![Google Gemini](https://img.shields.io/badge/Google%20Gemini-6s%20Timeout%20Failover-4285F4?logo=google&logoColor=white)](https://ai.google.dev/)
[![SQLite WAL](https://img.shields.io/badge/SQLite-WAL%20Zero--Config-003B57?logo=sqlite&logoColor=white)](https://www.sqlite.org/)
[![Zero API Key](https://img.shields.io/badge/Offline%20Fallback-No%20API%20Key%20Needed-22c55e)](#-live-visual-sandbox-demo)

**WhatsApp AI Concierge** is a commercial-grade conversational sales backend built for **B2B SDR qualification**, **E-commerce order closing**, and **clinic/service booking** over WhatsApp. It combines a hardened **FastAPI** webhook server (Meta WhatsApp Cloud API + Twilio), **Google Gemini** (`google-genai`) with a **strict 6-second failover timeout**, an intelligent **100% offline fallback engine**, **SQLite WAL persistence**, real-time **BANT (0–100) lead scoring**, and an interactive **dark-mode WhatsApp visual sandbox (`/demo`)**.

---

## Architecture Overview

```text
+-------------------------------------------------------------------------+
|                   INBOUND CHANNELS & VISUAL SANDBOX                     |
|   Meta Cloud API (POST /webhook)  |  Twilio (POST /webhook/twilio)      |
|   Interactive Dark-Mode WhatsApp UI (GET /demo -> POST /api/test-chat)  |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                  SECURITY & IDEMPOTENCY LAYER (FastAPI)                 |
|  - GET /webhook Meta challenge handshake (constant-time verify_token)   |
|  - X-Hub-Signature-256 HMAC-SHA256 validation & 256 KB body size cap    |
|  - SQLite wamid/MessageSid deduplication with TTL pruning               |
|  - NFKC + BiDi/zero-width + XML boundary prompt-injection sanitization  |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|                 HYBRID CONVERSATIONAL & SALES PIPELINE                  |
|  +----------------------------------+  +-----------------------------+  |
|  | Google Gemini (google-genai)     |  | Offline Fallback Engine     |  |
|  | - Active Persona (B2B/Ecom/Clin) |  | - Zero API Keys Required    |  |
|  | - Strict 6s Timeout Auto-Failover|->| - Fuzzy Match (SequenceM.)  |  |
|  +----------------------------------+  | - Multi-Item Auto-Quoter    |  |
|                                        | - B2B Regex (Email/Company) |  |
|                                        +-----------------------------+  |
+------------------------------------+------------------------------------+
                                     |
                                     v
+-------------------------------------------------------------------------+
|              SQLite (WAL) PERSISTENCE & AGENSI ENRICHMENT               |
|  [leads: BANT 0-100 + enrichment_json]  [conversations]                 |
|  [catalog: products, services, FAQs]    [quotes: itemized subtotals]    |
|                                                                         |
|  Agensi Tools Pipeline -> POST /api/leads/{phone}/enrich -> BANT Uplift |
|  CLI Admin Panel       -> metrics | leads | quotes | CSV export         |
+-------------------------------------------------------------------------+
```

---

## Live Visual Sandbox (`/demo`)

Test the entire sales engine immediately in your browser — **no Meta Business account, webhooks, or Gemini API key required**:

- **WhatsApp-Style Dark Interface:** Simulate inbound conversations, switch live between **B2B SDR Qualifier**, **E-commerce Closer**, and **Clinic Booking Agent** personas, and launch one-click test scenarios.
- **Live Engine Telemetry:** Inspect whether each response was served by `gemini`, `local_fallback`, or `system_rule` alongside real-time response latency in milliseconds.
- **Real-Time BANT Score Panel (0–100):** Watch individual **Budget**, **Authority**, **Need**, and **Timeline** progress bars update on every message.
- **One-Click Agensi B2B Enrichment Preview:** Trigger `POST /api/leads/{phone}/enrich` directly from the sidebar to see how verified corporate emails, company firmographics, and Google/Trustpilot reviews boost a lead's BANT score and promote them to `qualified`.

---

## BANT Qualification & Agensi Tools Enrichment Pipeline

Every inbound message is automatically analyzed for commercial buying intent:

| Pillar | Max Points | Signals Captured Automatically |
|---|---|---|
| **Budget** | 25 | Explicit dollar/currency mentions, multi-item quote requests, company size/revenue enrichment |
| **Authority** | 25 | Decision-maker titles (`CTO`, `CEO`, `Founder`, `Director`, `VP`), verified corporate email domains |
| **Need** | 25 | Matched catalog SKUs, automation/purchase intent, company reputation context |
| **Timeline** | 25 | Urgency cues (`ASAP`, `this week`, `this month`, `Q1–Q4`, `today`) |

- **SQL Promotion:** Leads reaching **`bant_score >= 70`** are automatically promoted to stage `qualified`.
- **Agensi Tools Integration:** When run as an Agensi Skill, the agent automatically enriches prospects who share an email or company name using Agensi's native zero-API-key tools (email verification, company intelligence, Google & Trustpilot reviews) and persists the structured payload to `POST /api/leads/{phone}/enrich`.
- **Multi-Product Auto-Quoter:** Messages like *"Quote for 2 NovaBook Pro 14 and 3 KeyForge Mechanical 75%"* automatically compute itemized subtotals, apply volume discount tiers, and persist a quote code (`QT-YYYYMMDD-0001`) in SQLite.

---

## 60-Second Quickstart

```bash
# 1. Clone the repository
git clone https://github.com/XxElaifaxX/whatsapp-ai-concierge-python.git
cd whatsapp-ai-concierge-python

# 2. Install dependencies
python -m venv .venv
# Windows (PowerShell): .venv\Scripts\Activate.ps1
# Linux / macOS:        source .venv/bin/activate
pip install -r requirements.txt

# 3. Bootstrap SQLite (WAL) + demo catalog & run the 1-command self-diagnostic
python whatsapp-ai-concierge/scripts/setup_env.py
python whatsapp-ai-concierge/scripts/doctor.py

# 4. Launch the FastAPI server & open the visual sandbox
python whatsapp-ai-concierge/scripts/server.py
# -> Open http://localhost:8000/demo
```

### CLI Administration & Lead Export
```bash
python whatsapp-ai-concierge/scripts/cli_admin.py metrics
python whatsapp-ai-concierge/scripts/cli_admin.py leads --min-score 50
python whatsapp-ai-concierge/scripts/cli_admin.py quotes
python whatsapp-ai-concierge/scripts/cli_admin.py export --output qualified_leads.csv
```

---

## Package & Repository Structure

```text
whatsapp-ai-concierge-python/
├── whatsapp-ai-concierge/            # Official Agensi.io Commercial Skill Package
│   ├── SKILL.md                      # Agentic workflow & Agensi Tools enrichment spec
│   ├── scripts/
│   │   ├── doctor.py                 # 1-command environment, WAL & E2E API diagnostic
│   │   ├── setup_env.py              # SQLite WAL bootstrapper, demo catalog & templates
│   │   ├── db_manager.py             # Leads (BANT + enrichment JSON), conversations, catalog, quotes
│   │   ├── fallback_engine.py        # 100% offline fuzzy search, multi-item quoter & B2B regex
│   │   ├── server.py                 # FastAPI: Meta/Twilio webhooks, /demo, /api/leads, /health
│   │   └── cli_admin.py              # Terminal KPIs, BANT lead table & CSV export
│   ├── references/
│   │   ├── deployment-guide.md       # VPS (systemd + Caddy), Railway, Render & Cloudflare Tunnel
│   │   └── meta-webhook-setup.md     # Exact Meta Cloud API webhook & permanent token guide
│   └── assets/
│       ├── demo_ui.html              # Dark-mode WhatsApp simulator + live BANT sidebar
│       └── personas/
│           ├── b2b_sdr_qualifier.md
│           ├── ecommerce_closer.md
│           └── clinic_booking_agent.md
├── adapters/ core/ api/ utils/       # Core modular Python library & CLI simulator
├── tests/                            # Automated unit, integration & red-team security pytest suite
└── .github/workflows/ci.yml          # Automated GitHub Actions CI
```

---

## Security & Reliability Highlights

- **Strict 6-Second Gemini Failover:** Prevents WhatsApp webhook timeouts by automatically switching to `fallback_engine.py` whenever Gemini is unconfigured, slow (`> 6s`), or unreachable.
- **Webhook Hardening:** Constant-time Meta `GET /webhook` challenge verification, `X-Hub-Signature-256` HMAC-SHA256 enforcement, 256 KB RAM-DoS body cap, and SQLite `wamid` idempotency.
- **Prompt-Injection Defense:** NFKC Unicode normalization, BiDi/zero-width stripping, XML tag neutralization, and strict catalog ground-truth framing.
- **Zero Hardcoded Secrets:** Every credential is loaded exclusively from environment variables.

Run the full repository test suite (including red-team exploit tests):
```bash
pytest -v
```

---

## License & Commercial Support

Open-core repository maintained by [@XxElaifaxX](https://github.com/XxElaifaxX). For official one-click AI agent installation, visit the **[Agensi.io Skill Listing]([YOUR_AGENSI_SKILL_URL])**.
