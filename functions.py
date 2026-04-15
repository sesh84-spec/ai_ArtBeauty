import logging
import os
import re
import time
from dataclasses import dataclass, asdict
from datetime import datetime, timedelta
from typing import Dict, List, Optional, Tuple

import pytz
import requests
from dotenv import load_dotenv
from google.oauth2.service_account import Credentials
from googleapiclient.discovery import build
from openai import OpenAI

# Load environment variables early
load_dotenv()

# Logging setup
logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s [%(levelname)s] %(name)s: %(message)s",
)
logger = logging.getLogger("functions")

# Environment values
TELEGRAM_BOT_TOKEN = os.getenv("TELEGRAM_BOT_TOKEN", "")
TELEGRAM_ADMIN_CHAT_ID = os.getenv("TELEGRAM_ADMIN_CHAT_ID", "")
OPENAI_API_KEY = os.getenv("OPENAI_API_KEY", "")
OPENAI_MODEL = os.getenv("OPENAI_MODEL", "gpt-4o-mini")
OPENAI_ASSISTANT_ID = os.getenv("OPENAI_ASSISTANT_ID", "")
SPREADSHEET_ID = os.getenv("GOOGLE_SHEETS_SPREADSHEET_ID", "")
GOOGLE_CREDENTIALS_FILE = os.getenv("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
SHEET_NAME = os.getenv("GOOGLE_SHEETS_SHEET_NAME", "Заявки")
DEFAULT_TIMEZONE = os.getenv("DEFAULT_TIMEZONE", "Europe/Moscow")


_RU_MONTHS = {
    "января": 1,
    "февраля": 2,
    "марта": 3,
    "апреля": 4,
    "мая": 5,
    "июня": 6,
    "июля": 7,
    "августа": 8,
    "сентября": 9,
    "октября": 10,
    "ноября": 11,
    "декабря": 12,
}


def _now_tz() -> datetime:
    return datetime.now(pytz.timezone(DEFAULT_TIMEZONE))


def normalize_booking_datetime(text: str) -> Tuple[Optional[str], bool]:
    """
    Normalize user-entered datetime into: DD.MM.YYYY HH:MM

    Supports common RU formats:
    - 15.04.2026 14:00 / 15.04 14:00 / 15/04 14:00
    - 15 апреля 2026 в 15 часов / 15 апреля в 15:30
    - завтра 12:00 / послезавтра 18
    """
    raw = (text or "").strip()
    if not raw:
        return None, False

    s = re.sub(r"\s+", " ", raw.lower()).strip()
    now = _now_tz()
    base_date = now.date()

    if "послезавтра" in s:
        base_date = (now + timedelta(days=2)).date()
    elif "завтра" in s:
        base_date = (now + timedelta(days=1)).date()
    elif "сегодня" in s:
        base_date = now.date()

    # Time parsing: "14:00", "14.00", "14", "14 часов", "14ч", "в 14"
    hh = mm = None
    # Prefer explicit HH:MM first to avoid confusing dates like 14.04 as time 14:04
    m = re.search(r"\b([01]?\d|2[0-3])\s*:\s*([0-5]\d)\b", s)
    if m:
        hh, mm = int(m.group(1)), int(m.group(2))
    else:
        # Accept HH.MM only when it's clearly a time, not a date (negative lookahead for ".YYYY")
        m = re.search(r"(?:\bв\b\s*)\b([01]?\d|2[0-3])\.\s*([0-5]\d)\b", s)
        if m:
            hh, mm = int(m.group(1)), int(m.group(2))
        else:
            m = re.search(r"\b([01]?\d|2[0-3])\.\s*([0-5]\d)\b(?!\s*\.\s*\d{2,4})", s)
            if m:
                hh, mm = int(m.group(1)), int(m.group(2))
            else:
                m = re.search(r"\b([01]?\d|2[0-3])\s*(?:ч|час|часа|часов)\b", s)
                if m:
                    hh, mm = int(m.group(1)), 0
                else:
                    m = re.search(r"(?:\bв\b\s*)\b([01]?\d|2[0-3])\b", s)
                    if m:
                        hh, mm = int(m.group(1)), 0
                    else:
                        # If user wrote just hour together with relative day keyword (e.g. "послезавтра 18")
                        m = re.search(r"\b(сегодня|завтра|послезавтра)\b\s*([01]?\d|2[0-3])\b", s)
                        if m:
                            hh, mm = int(m.group(2)), 0
                        else:
                            # If user wrote just hour (e.g. "18") and also has relative day keyword
                            if any(k in s for k in ["завтра", "послезавтра", "сегодня"]):
                                m = re.fullmatch(r"\s*([01]?\d|2[0-3])\s*", s)
                                if m:
                                    hh, mm = int(m.group(1)), 0

    if hh is None or mm is None:
        return None, False

    # Date parsing: numeric "15.04.2026" or "15.04" or "15/04"
    day = month = year = None
    m = re.search(r"\b([0-3]?\d)[./-]([01]?\d)(?:[./-](\d{2}|\d{4}))?\b", s)
    if m:
        day = int(m.group(1))
        month = int(m.group(2))
        y = m.group(3)
        if y:
            year = int(y)
            if year < 100:
                year += 2000
        else:
            year = base_date.year
    else:
        # "15 апреля 2026" / "15 апреля"
        m = re.search(r"\b([0-3]?\d)\s+([а-яё]+)(?:\s+(\d{4}))?\b", s)
        if m:
            day = int(m.group(1))
            month = _RU_MONTHS.get(m.group(2))
            year = int(m.group(3)) if m.group(3) else base_date.year

    if day is None or month is None or year is None:
        # fall back to relative keyword-based date if any
        if any(k in s for k in ["завтра", "послезавтра", "сегодня"]):
            day, month, year = base_date.day, base_date.month, base_date.year
        else:
            return None, False

    try:
        dt = datetime(year, month, day, hh, mm)
    except ValueError:
        return None, False

    return dt.strftime("%d.%m.%Y %H:%M"), True

# Dataclass for structured booking data
@dataclass
class BookingData:
    name: str
    phone: str
    service: str
    date_time: str  # ISO or human text; will be stored as is
    master: str
    comment: str = ""
    source: str = "telegram"  # or "web"

    def to_row(self) -> List[str]:
        """Convert booking to a Google Sheets row.

        Column order is aligned to a typical human-facing sheet:
        name, phone, service, desired date/time, master category/preference, comment, source, created_at.
        """
        created_at = datetime.now(pytz.timezone(DEFAULT_TIMEZONE)).strftime("%Y-%m-%d %H:%M:%S")
        return [
            self.name,
            self.phone,
            self.service,
            self.date_time,
            self.master,
            self.comment,
            self.source,
            created_at,
        ]


# OpenAI client
def get_openai_client() -> OpenAI:
    if not OPENAI_API_KEY:
        raise RuntimeError("OPENAI_API_KEY is not set")
    return OpenAI(api_key=OPENAI_API_KEY)


def get_assistant_reply(user_message: str, context: Optional[str] = None) -> str:
    """Ask OpenAI to respond as ArtBeauty assistant; prefer Assistants API if ID set."""
    if OPENAI_ASSISTANT_ID:
        try:
            return get_assistant_reply_via_assistants(user_message, context)
        except Exception as exc:
            # Assistants API can be slower / temporarily fail; fall back to chat completions.
            logger.warning("Assistants API failed, falling back to chat: %s", exc)
    return get_assistant_reply_via_chat(user_message, context)


def _knowledge_base_text() -> str:
    return (
        "База знаний (отвечай прямым текстом, без ссылок/цитат): "
        "1) Стандартное окрашивание включает осветление, тонирование и укладку. "
        "2) Окрашивание в день консультации возможно при наличии времени. "
        "3) Обучения: только индивидуальные; 1 день = 50 тыс; бронирование за 2 недели. "
        "4) Модели: AirTouch 7 тыс с 10:00 до 16:00. "
        "5) Контуринг: осветление зон; цены 5–25 тыс в зависимости от зоны/длины/квалификации. "
        "6) Предварительные консультации бесплатны. "
        "7) Категории мастеров: Стилист, Топ-Стилист, Ведущий Стилист, Арт-Директор. "
        "8) Сложное окрашивание: от 12 тыс (Стилист) до 30 тыс (Арт-Директор). "
        "9) Способы записи: сайт/бот/телефон/офлайн; есть онлайн-запись. "
        "10) Оплата: наличные, карта, электронные системы. "
        "11) Отмена <24ч — возможен штраф. "
        "12) Защита волос: профессиональные продукты, Olaplex. "
        "13) AirTouch: плавные переходы, от 12 тыс у стилиста. "
        "14) Уход после окрашивания: маски, увлажняющие процедуры. "
        "15) Поврежденные волосы — сначала консультация. "
        "16) Держится 4–6 недель. "
        "17) Есть услуги для мужчин (стрижки, уход, окрашивание, борода). "
        "18) Можно прийти на консультацию с сопровождающим. "
        "19) Используем профсредства; свои материалы не рекомендуем. "
        "20) Допуслуги: маникюр, педикюр, косметология. "
        "21) Подготовка: консультация, оценка состояния, подбор цвета. "
        "22) Недовольны результатом — обратиться в течение 48 часов. "
        "23) Беременность — по согласованию с врачом. "
        "24) Санитария: строгие нормы, одноразовые материалы. "
        "25) Подарочные сертификаты доступны. "
        "26) Часы работы: 10:00–20:00 пн–сб, вс — выходной. "
        "27) Адрес: Москва, ул. Новый Арбат 77. "
        "28) Ближайшая дата: сегодня занято; есть завтра 12:00 или послезавтра 12:00/18:00."
    )


def _base_system_prompt(kb: str) -> str:
    return (
        "Ты — профессиональный ассистент салона красоты ArtBeauty. "
        "Отвечай теплым, дружелюбным и профессиональным тоном. "
        "Никогда не используй технические ссылки или отметки источников, никаких символов вида 【】 или †. "
        "Услуги: различные техники окрашивания (AirTouch, контуринг), стильные стрижки, уход за волосами, "
        "маникюр, педикюр, косметология. "
        "Твоя главная особенность — не только консультировать, но и записывать клиентов. "
        "Как только видишь намерение записаться (например: хочу записаться, нужна стрижка/окрашивание, "
        "запишите меня, хочу к мастеру, мне нужна услуга), сразу начинай запись. "
        "Процесс записи: 1) имя, 2) телефон, 3) услуга, 4) желаемая дата и время, "
        "5) категория мастера (Стилист/Топ-Стилист/Ведущий Стилист/Арт-Директор), 6) дополнительные пожелания. "
        "Веди диалог сам, задавай вопросы по порядку и не жди спецкоманд. "
        "Когда все данные собраны, сообщи, что сохраняешь, и подтверди создание записи. "
        "Если вопрос не по теме салона, вежливо откажи. "
        f"{kb}"
    )


def get_assistant_reply_via_chat(user_message: str, context: Optional[str] = None) -> str:
    """Ask OpenAI via Chat Completions."""
    client = get_openai_client()
    kb = _knowledge_base_text()
    system_prompt = _base_system_prompt(kb)
    if context:
        system_prompt += f"\nДополнительная информация: {context}"

    completion = client.chat.completions.create(
        model=OPENAI_MODEL,
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        temperature=0.4,
        max_tokens=300,
    )
    return completion.choices[0].message.content.strip()


def get_assistant_reply_via_assistants(user_message: str, context: Optional[str] = None) -> str:
    """Ask OpenAI via Assistants API (threads/runs)."""
    client = get_openai_client()
    kb = _knowledge_base_text()
    system_prompt = _base_system_prompt(kb)
    thread = client.beta.threads.create()

    content_parts = [user_message]
    if context:
        content_parts.append(f"Контекст: {context}")
    content_text = "\n".join(content_parts)

    client.beta.threads.messages.create(
        thread_id=thread.id,
        role="user",
        content=content_text,
    )

    run = client.beta.threads.runs.create(
        thread_id=thread.id,
        assistant_id=OPENAI_ASSISTANT_ID,
        instructions=system_prompt,
    )

    # Assistants runs may take longer than chat completions, especially under load.
    timeout_s = int(os.getenv("OPENAI_ASSISTANTS_TIMEOUT_S", "75"))
    interval_s = 1
    start = time.time()
    while True:
        run = client.beta.threads.runs.retrieve(thread_id=thread.id, run_id=run.id)
        if run.status == "completed":
            break
        if run.status in {"failed", "cancelled", "expired"}:
            raise RuntimeError(f"Assistant run status: {run.status}")
        if time.time() - start > timeout_s:
            raise TimeoutError("Assistant response timed out")
        time.sleep(interval_s)

    messages = client.beta.threads.messages.list(thread_id=thread.id, order="desc", limit=20)
    for msg in messages.data:
        if msg.role == "assistant" and msg.content:
            texts = []
            for part in msg.content:
                if getattr(part, "type", None) == "text":
                    texts.append(part.text.value)
            if texts:
                return "\n".join(texts).strip()
    raise RuntimeError("No assistant reply received")


# Google Sheets helpers
def get_sheets_service():
    if not SPREADSHEET_ID:
        raise RuntimeError("GOOGLE_SHEETS_SPREADSHEET_ID is not set")

    credentials = Credentials.from_service_account_file(
        GOOGLE_CREDENTIALS_FILE,
        scopes=["https://www.googleapis.com/auth/spreadsheets"],
    )
    return build("sheets", "v4", credentials=credentials)


def append_booking_to_sheet(booking: BookingData) -> None:
    """Append a booking row to Google Sheets."""
    service = get_sheets_service()
    body = {"values": [booking.to_row()]}
    range_name = f"{SHEET_NAME}!A1"
    result = (
        service.spreadsheets()
        .values()
        .append(
            spreadsheetId=SPREADSHEET_ID,
            range=range_name,
            valueInputOption="USER_ENTERED",
            body=body,
        )
        .execute()
    )
    logger.info("Sheets append result: %s", result.get("updates", {}))


# Telegram helpers
def send_service_notification(message: str, bot_token: Optional[str] = None, chat_id: Optional[str] = None) -> None:
    """Send a text notification to the service Telegram chat."""
    token = bot_token or TELEGRAM_BOT_TOKEN
    target_chat = chat_id or TELEGRAM_ADMIN_CHAT_ID

    if not token or not target_chat:
        logger.warning("Telegram token/chat_id missing; skip notification")
        return

    url = f"https://api.telegram.org/bot{token}/sendMessage"
    payload: Dict[str, str] = {"chat_id": target_chat, "text": message}

    try:
        resp = requests.post(url, json=payload, timeout=10)
        resp.raise_for_status()
    except Exception as exc:
        logger.exception("Failed to send Telegram notification: %s", exc)


def format_booking_notification(booking: BookingData) -> str:
    """Build human-readable notification message."""
    parts = [
        "Новая заявка ArtBeauty:",
        f"Источник: {booking.source}",
        f"Имя: {booking.name}",
        f"Телефон: {booking.phone}",
        f"Услуга: {booking.service}",
        f"Дата/время: {booking.date_time}",
        f"Мастер: {booking.master}",
    ]
    if booking.comment:
        parts.append(f"Комментарий: {booking.comment}")
    return "\n".join(parts)


def format_booking_review_for_client(booking: BookingData) -> str:
    """Client-facing booking summary without internal headers/source."""
    parts = [
        f"Имя: {booking.name}",
        f"Телефон: {booking.phone}",
        f"Услуга: {booking.service}",
        f"Дата/время: {booking.date_time}",
        f"Мастер: {booking.master}",
    ]
    if booking.comment:
        parts.append(f"Комментарий: {booking.comment}")
    return "\n".join(parts)


# Utility to validate minimal booking data
def is_booking_complete(data: Dict[str, str]) -> bool:
    required_fields = ["name", "phone", "service", "date_time", "master"]
    return all(data.get(field) for field in required_fields)


__all__ = [
    "BookingData",
    "append_booking_to_sheet",
    "format_booking_review_for_client",
    "format_booking_notification",
    "get_assistant_reply",
    "is_booking_complete",
    "normalize_booking_datetime",
    "send_service_notification",
]

