import os

from main import create_app, build_application, setup_telegram_webhook


app = create_app()

# If you run Telegram via webhook behind nginx/gunicorn, you need the bot app
# to be initialized in this process.
#
# Recommended for production:
# - Use a single gunicorn worker (WEBHOOK_WORKERS=1) for webhook mode
# - Run webhook registration as a one-off command (see README/deploy)
ENABLE_TELEGRAM_WEBHOOK = os.getenv("ENABLE_TELEGRAM_WEBHOOK", "0") == "1"
SET_WEBHOOK_ON_STARTUP = os.getenv("SET_WEBHOOK_ON_STARTUP", "0") == "1"

if ENABLE_TELEGRAM_WEBHOOK:
    # Import-level initialization so the async Flask view can process updates.
    # This is simplest; for multi-worker deployments, keep workers=1.
    from main import telegram_app as _telegram_app_ref  # noqa: F401
    import main as _main

    _main.telegram_app = build_application()
    # Initialize the telegram application once so bot is ready for Update.de_json(...)
    # python-telegram-bot initialization is async; we do it lazily on first request in main.py,
    # and eagerly here only when webhook is enabled.
    #
    # Note: we intentionally do NOT call run_polling here.
    import asyncio

    async def _init():
        await _main.telegram_app.initialize()

    asyncio.run(_init())

    if SET_WEBHOOK_ON_STARTUP:
        setup_telegram_webhook()

