# ArtBeauty (Flask + Telegram + OpenAI)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Telegram Bot API](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![OpenAI](https://img.shields.io/badge/OpenAI-API-000000?logo=openai&logoColor=white)](https://platform.openai.com/)

This project provides:
- Web chat endpoint: `POST /api/chat`
- Telegram bot booking flow (polling or webhook)
- Booking persistence to Google Sheets + Telegram admin notifications

## Quick start (Windows)

### 1) Setup

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Fill `.env` with:
- `OPENAI_API_KEY`
- `TELEGRAM_BOT_TOKEN` (for bot)
- `TELEGRAM_ADMIN_CHAT_ID` (for admin notifications)
- `GOOGLE_SHEETS_SPREADSHEET_ID` + `GOOGLE_APPLICATION_CREDENTIALS` (for Google Sheets)

### 2) Run

- Flask only: `start_flask.bat`
- Bot only (polling): `start_bot.bat`
- Flask + bot (polling): `start_full_demo.bat`

### 3) Smoke test

```bash
python smoke_test.py
```

### 4) Make local backend reachable from Tilda (optional)

If you want to test the chat widget on a public Tilda page, expose your local Flask with a tunnel:

```bash
cloudflared.exe tunnel --url http://localhost:5000
```

Then set `API_BASE` in the Tilda HTML widget to the printed `https://*.trycloudflare.com` URL.

## Local run (Windows)

Install dependencies:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Run:
- Flask only: `start_flask.bat`
- Bot only (polling): `start_bot.bat`
- Flask + bot (polling): `start_full_demo.bat`
- Webhook demo: `start_webhook.bat`

## GitHub / security notes

- Never commit secrets. This repo expects sensitive values in `.env` (ignored by git) or server env vars.
- Use `.env.example` as a template and keep your real `.env` only locally.
- Google service account key must be kept out of git (use `credentials.json` locally or an absolute path on server).

## Production deploy (Linux VPS) — nginx + systemd + gunicorn

### 1) Server folder layout

- App code: `/opt/artbeauty`
- Env file: `/etc/artbeauty/artbeauty.env` (not in git)
- Google credentials: `/etc/artbeauty/credentials.json` (not in git)

### 2) Install system deps

Ubuntu/Debian example:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nginx
```

### 3) Create venv + install requirements

```bash
cd /opt/artbeauty
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install gunicorn
```

### 4) Create `/etc/artbeauty/artbeauty.env`

Start from `.env.example`.

Recommended for webhook mode:
- `ENABLE_TELEGRAM_WEBHOOK=1`
- `WEB_CONCURRENCY=1` (single worker to avoid repeated webhook registration/init races)
- set `TELEGRAM_WEBHOOK_SECRET_TOKEN` (optional, but recommended)
- set `TELEGRAM_WEBHOOK_URL` to your public URL, e.g. `https://your-domain.com/telegram/webhook`

### 5) Register Telegram webhook (one-off)

Run once (recommended approach):

```bash
cd /opt/artbeauty
source .venv/bin/activate
export $(grep -v '^#' /etc/artbeauty/artbeauty.env | xargs)
python3 -c "from main import setup_telegram_webhook; setup_telegram_webhook()"
```

Alternative: set `SET_WEBHOOK_ON_STARTUP=1` (only safe with `WEB_CONCURRENCY=1`).

### 6) Nginx config

Copy `deploy/nginx-artbeauty.conf` to:
- `/etc/nginx/sites-available/artbeauty`

Enable:

```bash
sudo ln -s /etc/nginx/sites-available/artbeauty /etc/nginx/sites-enabled/artbeauty
sudo nginx -t
sudo systemctl reload nginx
```

### 7) Systemd service

Copy `deploy/artbeauty.service` to:
- `/etc/systemd/system/artbeauty.service`

Enable and start:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now artbeauty
sudo systemctl status artbeauty
```

### 8) Healthcheck

```bash
curl http://127.0.0.1:8000/health
```

