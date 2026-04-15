@echo off
cd /d "%~dp0"
set PYTHONPATH=%cd%
rem Требуется TELEGRAM_WEBHOOK_URL в .env и запущенный ngrok
start "" ngrok.exe start --all --config ngrok.yml
start "" python main.py --mode webhook

