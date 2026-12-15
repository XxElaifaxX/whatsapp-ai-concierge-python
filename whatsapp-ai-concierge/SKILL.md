---
name: whatsapp-ai-concierge
version: 1.0.0
description: "Build, configure, and deploy a production-ready WhatsApp AI sales agent, B2B lead qualification concierge (BANT 0-100 scoring), automated multi-product chat quoter, and Meta WhatsApp Cloud API / Twilio webhook backend using FastAPI, Google Gemini, and SQLite (WAL). Works immediately with zero API keys via an intelligent offline fallback engine and includes a live dark-mode WhatsApp visual sandbox (/demo) plus an Agensi Tools B2B lead enrichment pipeline (email verification, company intelligence, Google & Trustpilot reviews)."
tags: [whatsapp, sales-agent, lead-qualification, b2b, fastapi, gemini, sqlite, no-api-key]
---

# WhatsApp AI Concierge — Sales & Lead Qualification Skill

Deploy a full-stack WhatsApp sales, automated multi-product quoting, and B2B lead-qualification backend in minutes. Engineered to run **with zero API keys out of the box** (offline fuzzy search, multi-item auto-quoter, B2B regex extraction, and live `/demo` web simulator) and scale seamlessly to Google Gemini (`google-genai`), Meta WhatsApp Cloud API, and Twilio WhatsApp.

> **Context-Efficiency Rule (Mandatory for Coding Agents):**
> Do **not** read the large Python modules inside `scripts/` line-by-line unless the user explicitly asks to customize internal business logic. Instead, copy `scripts/` and `assets/` directly into the target project, create a virtual environment `.venv` (`python3 -m venv .venv` on macOS/Linux or `python -m venv .venv` on Windows), install `scripts/requirements.txt`, and immediately run `setup_env.py` + `doctor.py`.

---

## Agentic Execution Workflow (Follow Strictly in Order)

### Step 1 — Detect Niche & WhatsApp Provider
Inspect the user's request and classify two parameters before scaffolding:
1. **Business Niche (Persona Selection):**
   - **B2B / SaaS / Agency / Wholesale** → select `assets/personas/b2b_sdr_qualifier.md` (`ACTIVE_PERSONA=b2b_sdr_qualifier`)
   - **E-commerce / Retail / D2C Store** → select `assets/personas/ecommerce_closer.md` (`ACTIVE_PERSONA=ecommerce_closer`)
   - **Clinic / Dental / Aesthetic / Consultation Services** → select `assets/personas/clinic_booking_agent.md` (`ACTIVE_PERSONA=clinic_booking_agent`)
2. **WhatsApp Provider:**
   - **Meta WhatsApp Cloud API** (default, lowest per-message cost) → `WHATSAPP_PROVIDER=meta` (`GET/POST /webhook`)
   - **Twilio WhatsApp** (fast sandbox prototyping) → `WHATSAPP_PROVIDER=twilio` (`POST /webhook/twilio`)

If the user did not specify a niche or provider, default to `b2b_sdr_qualifier` + `meta` and inform them they can switch personas live in `/demo` or via `ACTIVE_PERSONA`.

---

### Step 2 — Bootstrap, Apply Persona & Verify with Doctor
1. Copy `scripts/` (`requirements.txt`, `db_manager.py`, `fallback_engine.py`, `server.py`, `setup_env.py`, `cli_admin.py`, `doctor.py`) and `assets/` into the workspace (do not read every script unless custom edits are requested).
2. Create an isolated `.venv` and install pinned dependencies:
   ```bash
   # macOS / Linux:
   python3 -m venv .venv && source .venv/bin/activate
   # Windows (PowerShell):
   # python -m venv .venv; .\.venv\Scripts\Activate.ps1

   pip install -r scripts/requirements.txt
   ```
3. Apply the selected persona from `assets/personas/` by setting `ACTIVE_PERSONA` in `.env` (or customizing the markdown persona prompt for the user's brand, tone, and offer).
4. Run the zero-config initializer and one-command self-diagnostic immediately:
   ```bash
   python scripts/setup_env.py
   python scripts/doctor.py
   ```
5. **Do not proceed until `doctor.py` prints `ALL CHECKS PASSED`** (verifying Python dependencies, SQLite WAL mode, all 5 tables, Meta/Twilio webhooks, multi-product auto-quoting, BANT scoring, enrichment endpoint, and Gemini timeout failover).

---

### Step 3 — Activate the Agensi Tools B2B Enrichment Pipeline (Zero User API Keys)
Whenever a prospect shares a **work email** or **company name** via WhatsApp or `/api/test-chat`, the API automatically extracts `email`, `company`, and `domain` via regex and sets `agensi_enrichment_hint.recommended = true`.

When operating inside **Agensi / Claude Code / Cursor / Codex with Agensi Tools available**, execute this enrichment loop automatically without asking the user for paid third-party API keys:
1. **Email Verification & Discovery:** Call your native Agensi email verification / finder tool on the captured email (or prospect name + company domain) to verify deliverability and corporate role validity.
2. **Company Intelligence:** Call your native Agensi company lookup tool on the extracted `company` / `domain` to retrieve `industry`, `employee_count`, and estimated `revenue_range`.
3. **Reputation & Review Signals:** Call your native Agensi Google Reviews and/or Trustpilot review lookup tools on the prospect's company to obtain `google_rating`, `trustpilot_rating`, and a brief `reviews_summary` (ideal for tailored B2B sales hooks).
4. **Persist & Re-Score BANT:** Send the aggregated findings to the concierge backend:
   ```http
   POST http://localhost:8000/api/leads/{phone}/enrich
   Content-Type: application/json

   {
     "email": "cto@acme.io",
     "email_verified": true,
     "company_name": "Acme Robotics Inc.",
     "domain": "acme.io",
     "industry": "Industrial Automation",
     "employee_count": 85,
     "revenue_range": "$10M-$50M",
     "google_rating": 4.8,
     "trustpilot_rating": 4.7,
     "reviews_summary": "Strong customer satisfaction; expanding support ops.",
     "source": "agensi_tools"
   }
   ```
5. The backend merges `enrichment_json` in SQLite and automatically recalculates the lead's **`bant_score` (0–100)**, promoting qualified leads (`>= 70`) to stage `qualified` for immediate sales follow-up or CSV export via `python scripts/cli_admin.py export`.

---

### Step 4 — Launch Server & Deliver Live Visual Sandbox
Start the FastAPI backend:
```bash
python scripts/server.py
```
Immediately deliver the interactive visual simulator URL to the user so they can test multi-product quotes, BANT scoring, persona switching, and simulated B2B enrichment **without Meta or Gemini credentials**:
- **Interactive WhatsApp Sandbox UI:** `http://localhost:8000/demo`
- **Health Check:** `http://localhost:8000/health`
- **Qualified Leads API:** `http://localhost:8000/api/leads`
- **CLI Admin & CSV Export:** `python scripts/cli_admin.py metrics` / `python scripts/cli_admin.py leads` / `python scripts/cli_admin.py export --output leads.csv`

When the user is ready to connect a live WhatsApp number or deploy to production, consult:
- `references/meta-webhook-setup.md` — Exact Meta Cloud API webhook handshake & permanent token guide.
- `references/deployment-guide.md` — Production rollout on VPS, Railway, Render, and Cloudflare Tunnel.

---

## Mandatory Engineering & Security Rules

1. **Strict 6-Second Gemini Timeout & Automatic Failover:**
   - `GEMINI_TIMEOUT_SECONDS` MUST default to `6` seconds (enforced both at the HTTP client level and via `asyncio.wait_for`).
   - If `GEMINI_API_KEY` is missing, times out past 6 seconds, or raises any upstream exception, `server.py` MUST automatically fail over to `fallback_engine.py` (`engine_used: "local_fallback"`) so WhatsApp webhooks never drop or hang.
2. **Meta Webhook Verification & Signature Security:**
   - `GET /webhook` MUST validate `hub.mode == "subscribe"` and constant-time match `hub.verify_token` against `WHATSAPP_VERIFY_TOKEN`, returning plain-text `hub.challenge` (HTTP 200) or rejecting with HTTP 403.
   - `POST /webhook` MUST enforce a 256 KB body limit, verify `X-Hub-Signature-256` HMAC-SHA256 whenever `WHATSAPP_APP_SECRET` is configured (fail-closed in `APP_ENV=production`), and deduplicate incoming `wamid` IDs in SQLite `processed_webhooks`.
3. **Zero Hardcoded Credentials & Clean Packaging:**
   - NEVER hardcode API keys, Meta tokens, Twilio auth tokens, or personal phone numbers in code, prompts, or `.env.example`.
   - Load all secrets strictly via environment variables.
   - Keep `.db`, `.csv`, `.env`, and `__pycache__` excluded from source control and skill distributions.
4. **Prompt-Injection & Ground-Truth Discipline:**
   - Sanitize all untrusted WhatsApp display names and messages (NFKC normalization, BiDi/control-char stripping, XML tag removal) before invoking LLMs.
   - Never fabricate product prices, discounts, or stock counts outside the SQLite `catalog` table.
