@echo off
cd /d "%~dp0"
set PYTHONPATH=%cd%
start "" ngrok.exe start --all --config ngrok.yml
start "" python main.py --mode flask+bot






