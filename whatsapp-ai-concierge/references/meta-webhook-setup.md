# Meta WhatsApp Cloud API — Zero-Error Webhook Setup Guide

Follow this checklist to connect `whatsapp-ai-concierge` to Meta's official WhatsApp Cloud API without common verification or signature failures.

---

## 1. Prerequisites in Meta for Developers
1. Go to [developers.facebook.com](https://developers.facebook.com/) and create a **Business** app.
2. Add the **WhatsApp** product to your app.
3. Open **WhatsApp > API Setup** and copy:
   - **Phone Number ID** → `WHATSAPP_PHONE_NUMBER_ID`
   - **Temporary Access Token** (for initial testing) → `WHATSAPP_ACCESS_TOKEN`
4. Open **App Settings > Basic** and copy:
   - **App Secret** → `WHATSAPP_APP_SECRET` (enables mandatory `X-Hub-Signature-256` HMAC validation on `POST /webhook`).

> **Production Note:** Temporary tokens expire after 24 hours. For production, create a **System User** inside Meta Business Manager (**Business Settings > Users > System Users**), assign your WhatsApp Business Account with full control, and generate a **Permanent Access Token** with `whatsapp_business_messaging` and `whatsapp_business_management` permissions.

---

## 2. Configure `.env`
Copy `.env.example` to `.env` and set:
```env
WHATSAPP_PROVIDER=meta
WHATSAPP_VERIFY_TOKEN=generate-a-long-random-string-here
WHATSAPP_APP_SECRET=your_meta_app_secret
WHATSAPP_ACCESS_TOKEN=your_permanent_system_user_token
WHATSAPP_PHONE_NUMBER_ID=your_phone_number_id
WHATSAPP_API_VERSION=v22.0
```
Generate a strong `WHATSAPP_VERIFY_TOKEN`:
```bash
python -c "import secrets; print(secrets.token_urlsafe(32))"
```

---

## 3. Expose Your Local or Cloud HTTPS Endpoint
Meta strictly requires a valid **HTTPS** URL (self-signed certificates are rejected).
- **Local testing in 10 seconds:** Use Cloudflare Tunnel (see `references/deployment-guide.md`):
  ```bash
  cloudflared tunnel --url http://localhost:8000
  ```
- **Production:** Deploy behind Caddy, Nginx + Certbot, Railway, or Render.

Verify your public health endpoint first:
```bash
curl https://YOUR-DOMAIN.com/health
```

---

## 4. Verify & Subscribe the Webhook in Meta
1. In Meta for Developers, navigate to **WhatsApp > Configuration**.
2. Click **Edit** in the **Webhook** section:
   - **Callback URL:** `https://YOUR-DOMAIN.com/webhook`
   - **Verify Token:** exact value of `WHATSAPP_VERIFY_TOKEN` from your `.env`
3. Click **Verify and Save**.
   - Meta sends `GET /webhook?hub.mode=subscribe&hub.verify_token=...&hub.challenge=...`.
   - `server.py` validates the token in constant time and returns `hub.challenge` with `200 OK` (`text/plain`).
4. Under **Webhook fields**, click **Manage** and subscribe to **`messages`**.

---

## 5. Common Errors & Instant Fixes

| Symptom / HTTP Code | Root Cause | Fix |
|---|---|---|
| `GET /webhook` returns `403` | Mismatch between Meta Verify Token and `.env` `WHATSAPP_VERIFY_TOKEN` | Restart `server.py` after updating `.env`; ensure no trailing spaces. |
| `POST /webhook` returns `403` | Invalid `X-Hub-Signature-256` or wrong `WHATSAPP_APP_SECRET` | Copy the **App Secret** from **App Settings > Basic** (not the WhatsApp access token). |
| Webhook verifies but no messages arrive | `messages` field not subscribed, or test phone not added to recipient allowlist | Subscribe to `messages` under **WhatsApp > Configuration** and add your personal WhatsApp number to **API Setup > To** when in Development mode. |
| Duplicate replies on slow networks | Meta retries webhooks when responses exceed 5–10s | Already prevented: `server.py` deduplicates `wamid` in SQLite `processed_webhooks`, enforces a 6s Gemini timeout, and sends replies asynchronously via `BackgroundTasks`. |
| Outbound Graph API returns `401` | Expired 24-hour temporary token | Generate a permanent System User token in Meta Business Manager. |
