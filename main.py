import argparse
import asyncio
import json
import logging
import os
from typing import Dict, Tuple

from dotenv import load_dotenv
from flask import Flask, jsonify, request
from flask_cors import CORS
from telegram import Update
from telegram import ReplyKeyboardMarkup, ReplyKeyboardRemove
from telegram.ext import (
    Application,
    CommandHandler,
    ConversationHandler,
    MessageHandler,
    ContextTypes,
    filters,
)

from functions import (
    BookingData,
    append_booking_to_sheet,
    format_booking_review_for_client,
    format_booking_notification,
    get_assistant_reply,
    is_booking_complete,
    normalize_booking_datetime,
    send_service_notification,
)

# Load environment variables early
load_dotenv()

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("main")

# States for ConversationHandler
NAME, PHONE, SERVICE, DATE_TIME, MASTER, COMMENT, CONFIRM = range(7)

TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
WEBHOOK_URL = os.getenv("TELEGRAM_WEBHOOK_URL", "")
WEBHOOK_SECRET_TOKEN = os.getenv("TELEGRAM_WEBHOOK_SECRET_TOKEN", "")


def create_app() -> Flask:
    app = Flask(__name__)
    CORS(app)

    @app.get("/health")
    def health():
        return jsonify({"status": "ok"})

    @app.post("/api/chat")
    def chat():
        data = request.get_json(silent=True) or {}
        message = data.get("message", "")
        context = data.get("context", "")
        if not message:
            return jsonify({"error": "message is required"}), 400
        try:
            reply = get_assistant_reply(message, context=context)
            return jsonify({"reply": reply})
        except Exception as exc:  # pragma: no cover - runtime protection
            logger.exception("chat handler failed: %s", exc)
            return jsonify({"error": "internal error"}), 500

    @app.post("/api/lead")
    def lead():
        """
        Create a lead/booking request from the website widget.
        Intentionally keeps validation minimal; downstream storage/notify is in functions.py.
        """
        data = request.get_json(silent=True) or {}
        name = (data.get("name") or "").strip()
        phone = (data.get("phone") or "").strip()
        service = (data.get("service") or "").strip()
        date_time_raw = (data.get("date_time") or "").strip()
        master = (data.get("master") or "не важно").strip()
        comment = (data.get("comment") or "").strip()
        source = (data.get("source") or "web").strip()[:32]

        if not name:
            return jsonify({"error": "name is required"}), 400
        if not phone:
            return jsonify({"error": "phone is required"}), 400
        if not service:
            return jsonify({"error": "service is required"}), 400

        # Normalize date/time if provided as free text
        if date_time_raw:
            normalized, ok = normalize_booking_datetime(date_time_raw)
            date_time = normalized if ok else date_time_raw
        else:
            date_time = ""

        booking = BookingData(
            name=name[:80],
            phone=phone[:80],
            service=service[:120],
            date_time=date_time[:80],
            master=master[:80],
            comment=comment[:400],
            source=source,
        )

        try:
            append_booking_to_sheet(booking)
            send_service_notification(format_booking_notification(booking))
            return jsonify({"ok": True})
        except Exception as exc:  # pragma: no cover - runtime protection
            logger.exception("lead handler failed: %s", exc)
            return jsonify({"error": "internal error"}), 500

    @app.post("/telegram/webhook")
    async def telegram_webhook():
        if not telegram_app:
            return jsonify({"error": "bot is not configured"}), 503
        if WEBHOOK_SECRET_TOKEN:
            sent = request.headers.get("X-Telegram-Bot-Api-Secret-Token", "")
            if sent != WEBHOOK_SECRET_TOKEN:
                return jsonify({"error": "forbidden"}), 403
        try:
            update = Update.de_json(request.get_json(force=True), telegram_app.bot)
        except Exception as exc:
            logger.warning("Invalid telegram update: %s", exc)
            return jsonify({"error": "bad request"}), 400
        await telegram_app.initialize()
        await telegram_app.process_update(update)
        return jsonify({"ok": True})

    return app


# Telegram Bot setup
def conversation_handler() -> ConversationHandler:
    return ConversationHandler(
        entry_points=[CommandHandler("start", start)],
        states={
            NAME: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_phone)],
            PHONE: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_service)],
            SERVICE: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_date)],
            DATE_TIME: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_master)],
            MASTER: [MessageHandler(filters.TEXT & ~filters.COMMAND, ask_comment)],
            COMMENT: [MessageHandler(filters.TEXT & ~filters.COMMAND, confirm_data)],
            CONFIRM: [
                MessageHandler(filters.Regex("^(да|Да|ДА)$"), save_booking),
                MessageHandler(filters.Regex("^(нет|Нет|НЕТ)$"), reject_booking),
            ],
        },
        fallbacks=[CommandHandler("cancel", cancel)],
        allow_reentry=True,
    )


async def start(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data.clear()
    await update.message.reply_text(
        "Привет! Я помогу записаться. Как Вас зовут?",
        reply_markup=ReplyKeyboardRemove(),
    )
    return NAME


async def ask_phone(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw = (update.message.text or "").strip()
    lowered = raw.lower()
    # Normalize common greetings accidentally included in the "name" answer.
    for prefix in ["привет", "здравствуйте", "добрый день", "добрый вечер", "доброе утро", "хай", "hello", "hi"]:
        if lowered.startswith(prefix):
            raw = raw[len(prefix) :].lstrip(" !,.-:;")
            break
    # Keep a reasonable length and avoid empty result.
    name = raw.strip()[:80] or (update.message.text or "").strip()[:80]
    context.user_data["name"] = name
    await update.message.reply_text("Укажите телефон для связи:")
    return PHONE


async def ask_service(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    context.user_data["phone"] = update.message.text.strip()
    await update.message.reply_text("Какую услугу хотите?")
    return SERVICE


async def ask_date(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()

    # If user asks "what services do you have?" during the service step,
    # do not store the question as a service. Provide options and ask again.
    lowered = text.lower()
    looks_like_question = ("?" in text) or any(
        phrase in lowered
        for phrase in [
            "какие есть",
            "какие услуги",
            "что есть",
            "что вы делаете",
            "что умеете",
            "какие варианты",
            "какие у вас",
        ]
    )
    if looks_like_question:
        await update.message.reply_text(
            "У нас есть, например:\n"
            "- окрашивание (AirTouch, контуринг, сложные техники)\n"
            "- стрижки и укладки\n"
            "- уход/восстановление волос\n"
            "- маникюр и педикюр\n"
            "- косметология\n\n"
            "Напишите, пожалуйста, какую услугу хотите (можно своими словами)."
        )
        return SERVICE

    context.user_data["service"] = text
    await update.message.reply_text("Удобная дата и время?")
    return DATE_TIME


async def ask_master(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    raw = (update.message.text or "").strip()
    normalized, ok = normalize_booking_datetime(raw)
    if not ok:
        await update.message.reply_text(
            "Не смог(ла) понять дату и время.\n"
            "Пожалуйста, напишите в формате: 14.04.2026 17:58\n"
            "Примеры: 15.04 14:00, завтра 12:00, 15 апреля 2026 в 15:00"
        )
        return DATE_TIME

    context.user_data["date_time"] = normalized
    await update.message.reply_text("Предпочтения по мастеру?")
    return MASTER


async def ask_comment(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    text = (update.message.text or "").strip()
    lowered = text.lower()

    # If user asks "who is available?" during master step, do not store question as master.
    looks_like_question = ("?" in text) or any(
        phrase in lowered
        for phrase in [
            "кто есть",
            "кто свободен",
            "кто доступен",
            "какие мастера",
            "какие есть",
            "к кому можно",
            "кто работает",
        ]
    )
    if looks_like_question:
        await update.message.reply_text(
            "У нас есть категории мастеров:\n"
            "- Стилист\n"
            "- Топ-Стилист\n"
            "- Ведущий Стилист\n"
            "- Арт-Директор\n\n"
            "Кого предпочитаете? Можно написать категорию или 'не важно'."
        )
        return MASTER

    context.user_data["master"] = text[:80]
    comment_kb = ReplyKeyboardMarkup([["нет"]], resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text(
        "Комментарий / пожелания (можно пропустить):",
        reply_markup=comment_kb,
    )
    return COMMENT


def build_booking_from_context(source: str, data: Dict) -> Tuple[BookingData, bool]:
    booking_data = {
        "name": data.get("name", "").strip(),
        "phone": data.get("phone", "").strip(),
        "service": data.get("service", "").strip(),
        "date_time": data.get("date_time", "").strip(),
        "master": data.get("master", "").strip(),
        "comment": data.get("comment", "").strip(),
        "source": source,
    }
    complete = is_booking_complete(booking_data)
    return BookingData(**booking_data), complete


async def confirm_data(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    comment_raw = (update.message.text or "").strip()
    if comment_raw.lower() in {"нет", "no", "-"}:
        comment_raw = ""
    context.user_data["comment"] = comment_raw
    booking, complete = build_booking_from_context("telegram", context.user_data)
    if not complete:
        await update.message.reply_text(
            "Не хватает данных, давайте начнем сначала /start",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END
    review = format_booking_review_for_client(booking)
    confirm_kb = ReplyKeyboardMarkup([["Да", "Нет"]], resize_keyboard=True, one_time_keyboard=True)
    await update.message.reply_text(
        f"Проверьте данные:\n{review}\n\nПодтвердить заявку?",
        reply_markup=confirm_kb,
    )
    return CONFIRM


async def save_booking(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    booking, complete = build_booking_from_context("telegram", context.user_data)
    if not complete:
        await update.message.reply_text(
            "Не хватает данных, начнем заново /start",
            reply_markup=ReplyKeyboardRemove(),
        )
        return ConversationHandler.END
    try:
        append_booking_to_sheet(booking)
        send_service_notification(format_booking_notification(booking))
        await update.message.reply_text(
            "Заявка сохранена! Мы свяжемся с вами для подтверждения.",
            reply_markup=ReplyKeyboardRemove(),
        )
    except Exception as exc:  # pragma: no cover - runtime protection
        logger.exception("Failed to save booking: %s", exc)
        await update.message.reply_text(
            "Не удалось сохранить заявку, попробуйте позже.",
            reply_markup=ReplyKeyboardRemove(),
        )
    return ConversationHandler.END


async def reject_booking(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "Окей, не сохраняю заявку. Чтобы начать заново: /start",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ConversationHandler.END


async def cancel(update: Update, context: ContextTypes.DEFAULT_TYPE) -> int:
    await update.message.reply_text(
        "Окей, отменил. Чтобы начать снова: /start",
        reply_markup=ReplyKeyboardRemove(),
    )
    return ConversationHandler.END


def build_application() -> Application:
    if not TELEGRAM_BOT_TOKEN:
        raise RuntimeError("TELEGRAM_BOT_TOKEN not set")
    app = (
        Application.builder()
        .token(TELEGRAM_BOT_TOKEN)
        .build()
    )
    app.add_handler(conversation_handler())
    return app


telegram_app: Application = None


def setup_telegram_webhook(webhook_url: str | None = None) -> None:
    """
    Register Telegram webhook for this bot.

    NOTE: In production behind nginx/gunicorn, prefer calling this once
    (e.g. via a one-off command or a single-worker deployment).
    """
    url = webhook_url or WEBHOOK_URL
    if not url:
        raise RuntimeError("TELEGRAM_WEBHOOK_URL not set for webhook mode")

    app = build_application()

    async def _setup():
        await app.initialize()
        if WEBHOOK_SECRET_TOKEN:
            await app.bot.set_webhook(url, secret_token=WEBHOOK_SECRET_TOKEN)
        else:
            await app.bot.set_webhook(url)

    asyncio.run(_setup())


def run_polling():
    app = build_application()
    logger.info("Starting Telegram bot in polling mode...")
    app.run_polling(allowed_updates=Update.ALL_TYPES)


def run_webhook(flask_app: Flask):
    if not WEBHOOK_URL:
        raise RuntimeError("TELEGRAM_WEBHOOK_URL not set for webhook mode")
    global telegram_app
    telegram_app = build_application()
    async def _setup():
        await telegram_app.initialize()
        if WEBHOOK_SECRET_TOKEN:
            await telegram_app.bot.set_webhook(WEBHOOK_URL, secret_token=WEBHOOK_SECRET_TOKEN)
        else:
            await telegram_app.bot.set_webhook(WEBHOOK_URL)
    asyncio.run(_setup())
    logger.info("Webhook set to %s", WEBHOOK_URL)
    flask_app.run(host="0.0.0.0", port=int(os.getenv("FLASK_PORT", 5000)))


def run_flask_only():
    app = create_app()
    logger.info("Starting Flask only...")
    app.run(host="0.0.0.0", port=int(os.getenv("FLASK_PORT", 5000)))


def run_flask_with_polling():
    # Run Flask and polling bot together (simple, for demo use)
    from threading import Thread
    app = create_app()
    Thread(target=lambda: app.run(host="0.0.0.0", port=int(os.getenv("FLASK_PORT", 5000))), daemon=True).start()
    run_polling()


def main():
    parser = argparse.ArgumentParser(description="ArtBeauty bot runner")
    parser.add_argument("--mode", choices=["bot", "flask", "flask+bot", "webhook"], default="flask+bot")
    args = parser.parse_args()

    if args.mode == "bot":
        run_polling()
    elif args.mode == "flask":
        run_flask_only()
    elif args.mode == "flask+bot":
        run_flask_with_polling()
    elif args.mode == "webhook":
        app = create_app()
        run_webhook(app)


if __name__ == "__main__":
    main()






