# Production Deployment Guide — WhatsApp AI Concierge

Deploy `whatsapp-ai-concierge` with persistent SQLite WAL storage, automatic HTTPS, and zero-downtime health checks across **Cloudflare Tunnel**, **VPS (Ubuntu)**, **Railway**, or **Render**.

---

## Option A: Instant HTTPS Testing via Cloudflare Tunnel (Zero Port Forwarding)
Ideal for verifying Meta or Twilio webhooks directly against your local machine in under 60 seconds:

```bash
# 1. Start the concierge backend
python scripts/setup_env.py
python scripts/server.py

# 2. In a second terminal, create an instant HTTPS tunnel
cloudflared tunnel --url http://localhost:8000
```
Copy the generated `https://*.trycloudflare.com` URL and configure:
- **Meta Webhook:** `https://<subdomain>.trycloudflare.com/webhook`
- **Twilio Webhook:** `https://<subdomain>.trycloudflare.com/webhook/twilio`
- **Visual Sandbox:** `https://<subdomain>.trycloudflare.com/demo`

---

## Option B: Linux VPS (Ubuntu 22.04/24.04 + systemd + Caddy HTTPS)
Recommended for dedicated 24/7 production with predictable fixed cost ($5–$10/mo).

### 1. Prepare Environment
```bash
sudo apt update && sudo apt install -y python3-venv python3-pip caddy
mkdir -p /opt/whatsapp-ai-concierge
cd /opt/whatsapp-ai-concierge
# Copy your project files here
python3 -m venv .venv
source .venv/bin/activate
pip install fastapi uvicorn[standard] httpx pydantic python-dotenv google-genai
python scripts/setup_env.py
python scripts/doctor.py
```

### 2. Configure Production `.env`
```env
APP_ENV=production
BUSINESS_NAME=Your Company Name
ACTIVE_PERSONA=b2b_sdr_qualifier
DB_PATH=/opt/whatsapp-ai-concierge/data/concierge.db
GEMINI_API_KEY=your_gemini_api_key
GEMINI_TIMEOUT_SECONDS=6
WHATSAPP_VERIFY_TOKEN=your_secure_verify_token
WHATSAPP_APP_SECRET=your_meta_app_secret
WHATSAPP_ACCESS_TOKEN=your_permanent_meta_token
WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
```

### 3. Create `systemd` Service (`/etc/systemd/system/whatsapp-concierge.service`)
```ini
[Unit]
Description=WhatsApp AI Concierge FastAPI Service
After=network.target

[Service]
Type=simple
User=www-data
WorkingDirectory=/opt/whatsapp-ai-concierge
EnvironmentFile=/opt/whatsapp-ai-concierge/.env
ExecStart=/opt/whatsapp-ai-concierge/.venv/bin/uvicorn scripts.server:app --host 127.0.0.1 --port 8000 --workers 1
Restart=always
RestartSec=3

[Install]
WantedBy=multi-user.target
```
> **SQLite WAL Tip:** Keep `--workers 1` with FastAPI's async worker loop and `asyncio.to_thread` offloading so SQLite WAL writes stay lock-free and ultra-fast. For multi-node horizontal scale, swap `db_manager.py` to PostgreSQL / Supabase.

Enable and start:
```bash
sudo systemctl daemon-reload
sudo systemctl enable --now whatsapp-concierge
```

### 4. Automatic TLS with Caddy (`/etc/caddy/Caddyfile`)
```caddyfile
bot.yourdomain.com {
    reverse_proxy 127.0.0.1:8000
}
```
```bash
sudo systemctl reload caddy
```

---

## Option C: Railway (One-Click Containerless Deploy)
1. Push your repository to GitHub and create a new **Railway** project from the repo.
2. Attach a **Persistent Volume** mounted at `/app/data` so your SQLite WAL database (`DB_PATH=/app/data/concierge.db`) persists across deploys.
3. Configure **Start Command**:
   ```bash
   uvicorn server:app --app-dir whatsapp-ai-concierge/scripts --host 0.0.0.0 --port $PORT
   ```
4. Add environment variables (`APP_ENV=production`, `WHATSAPP_VERIFY_TOKEN`, `WHATSAPP_APP_SECRET`, `WHATSAPP_ACCESS_TOKEN`, `WHATSAPP_PHONE_NUMBER_ID`, optional `GEMINI_API_KEY`).
5. Set **Healthcheck Path** to `/health`.

---

## Option D: Render (Web Service + Persistent Disk)
1. Create a new **Web Service** on Render connected to your GitHub repo.
2. **Build Command:** `pip install -r requirements.txt`
3. **Start Command:**
   ```bash
   uvicorn server:app --app-dir whatsapp-ai-concierge/scripts --host 0.0.0.0 --port $PORT
   ```
4. Attach a **Persistent Disk** mounted at `/var/data` and set `DB_PATH=/var/data/concierge.db`.
5. Set **Health Check Path** to `/health` and add your secrets under **Environment**.

---

## Pre-Launch Security Checklist
- [ ] `python scripts/doctor.py` passes 100%
- [ ] `APP_ENV=production` and `WHATSAPP_APP_SECRET` are set (enforces HMAC-SHA256 on every `POST /webhook`)
- [ ] `GEMINI_TIMEOUT_SECONDS=6` verified for instant fallback resilience
- [ ] Persistent volume/backup configured for SQLite `concierge.db`
- [ ] Daily lead exports verified via `python scripts/cli_admin.py export --output backups/leads.csv`
