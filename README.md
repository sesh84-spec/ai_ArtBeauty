# ArtBeauty (Flask + Telegram + OpenAI)

[![Python](https://img.shields.io/badge/Python-3.10%2B-3776AB?logo=python&logoColor=white)](https://www.python.org/)
[![Flask](https://img.shields.io/badge/Flask-3.x-000000?logo=flask&logoColor=white)](https://flask.palletsprojects.com/)
[![Telegram Bot API](https://img.shields.io/badge/Telegram-bot-26A5E4?logo=telegram&logoColor=white)](https://core.telegram.org/bots)
[![OpenAI](https://img.shields.io/badge/OpenAI-API-000000?logo=openai&logoColor=white)](https://platform.openai.com/)

Проект предоставляет:
- Web-чат API: `POST /api/chat`
- Telegram-бот для записи (polling или webhook)
- Сохранение заявок в Google Sheets + уведомления в Telegram админам

## Быстрый старт (Windows)

### 1) Установка

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
copy .env.example .env
```

Заполните `.env`:
- `OPENAI_API_KEY`
- `TELEGRAM_BOT_TOKEN` (для бота)
- `TELEGRAM_ADMIN_CHAT_ID` (куда слать уведомления админам)
- `GOOGLE_SHEETS_SPREADSHEET_ID` + `GOOGLE_APPLICATION_CREDENTIALS` (для Google Sheets)

### 2) Запуск

- Только Flask: `start_flask.bat`
- Только бот (polling): `start_bot.bat`
- Flask + бот (polling): `start_full_demo.bat`

### 3) Smoke test

```bash
python smoke_test.py
```

### 4) Доступ к локальному бэкенду из Tilda (опционально)

Чтобы протестировать виджет на опубликованной странице Tilda, пробросьте локальный Flask наружу через туннель:

```bash
cloudflared.exe tunnel --url http://localhost:5000
```

Затем укажите `API_BASE` в HTML-виджете на Tilda равным выданному `https://*.trycloudflare.com` URL.

## Локальный запуск (Windows)

Установка зависимостей:

```bash
python -m venv .venv
.venv\Scripts\activate
pip install -r requirements.txt
```

Запуск:
- Только Flask: `start_flask.bat`
- Только бот (polling): `start_bot.bat`
- Flask + бот (polling): `start_full_demo.bat`
- Webhook-демо: `start_webhook.bat`

## GitHub / заметки по безопасности

- Никогда не коммитьте секреты. Чувствительные значения должны быть в `.env` (он игнорируется git) или в переменных окружения на сервере.
- Используйте `.env.example` как шаблон, а реальный `.env` держите только локально.
- Ключ сервисного аккаунта Google нельзя хранить в репозитории (используйте `credentials.json` локально или абсолютный путь на сервере).

## Продакшн-деплой (Linux VPS) — nginx + systemd + gunicorn

### 1) Структура на сервере

- Код приложения: `/opt/artbeauty`
- Файл окружения: `/etc/artbeauty/artbeauty.env` (не в git)
- Google credentials: `/etc/artbeauty/credentials.json` (не в git)

### 2) Установка системных зависимостей

Пример для Ubuntu/Debian:

```bash
sudo apt update
sudo apt install -y python3 python3-venv python3-pip nginx
```

### 3) Создать venv и установить зависимости

```bash
cd /opt/artbeauty
python3 -m venv .venv
source .venv/bin/activate
pip install -r requirements.txt
pip install gunicorn
```

### 4) Создать `/etc/artbeauty/artbeauty.env`

Возьмите за основу `.env.example`.

Рекомендуемые настройки для webhook-режима:
- `ENABLE_TELEGRAM_WEBHOOK=1`
- `WEB_CONCURRENCY=1` (один воркер, чтобы избежать гонок и повторной регистрации webhook)
- задайте `TELEGRAM_WEBHOOK_SECRET_TOKEN` (опционально, но желательно)
- задайте `TELEGRAM_WEBHOOK_URL` на ваш публичный URL, например `https://your-domain.com/telegram/webhook`

### 5) Зарегистрировать Telegram webhook (один раз)

Запустите один раз (рекомендуемый способ):

```bash
cd /opt/artbeauty
source .venv/bin/activate
export $(grep -v '^#' /etc/artbeauty/artbeauty.env | xargs)
python3 -c "from main import setup_telegram_webhook; setup_telegram_webhook()"
```

Альтернатива: `SET_WEBHOOK_ON_STARTUP=1` (безопасно только при `WEB_CONCURRENCY=1`).

### 6) Конфиг nginx

Скопируйте `deploy/nginx-artbeauty.conf` в:
- `/etc/nginx/sites-available/artbeauty`

Активируйте:

```bash
sudo ln -s /etc/nginx/sites-available/artbeauty /etc/nginx/sites-enabled/artbeauty
sudo nginx -t
sudo systemctl reload nginx
```

### 7) Systemd service

Скопируйте `deploy/artbeauty.service` в:
- `/etc/systemd/system/artbeauty.service`

Включите и запустите:

```bash
sudo systemctl daemon-reload
sudo systemctl enable --now artbeauty
sudo systemctl status artbeauty
```

### 8) Healthcheck

```bash
curl http://127.0.0.1:8000/health
```

