import json
import os
import sys
import time
from urllib.parse import urljoin

import requests


def _req(name: str) -> str:
    v = os.getenv(name, "").strip()
    if not v:
        raise SystemExit(f"Missing required env var: {name}")
    return v


def _opt(name: str, default: str = "") -> str:
    return os.getenv(name, default).strip()


def _bool(name: str, default: str = "0") -> bool:
    return _opt(name, default) in {"1", "true", "True", "yes", "YES", "y", "on"}


def check_files() -> None:
    cred_path = _opt("GOOGLE_APPLICATION_CREDENTIALS", "credentials.json")
    if cred_path:
        if not os.path.isabs(cred_path):
            cred_path = os.path.join(os.getcwd(), cred_path)
        if os.path.exists(cred_path):
            try:
                with open(cred_path, "r", encoding="utf-8") as f:
                    json.load(f)
            except Exception as exc:
                raise SystemExit(f"Bad credentials json at {cred_path}: {exc}")
        else:
            print(f"[WARN] credentials file not found: {cred_path}")


def check_local_flask() -> None:
    # Avoid network calls: stub reply function on imported module
    import main

    main.get_assistant_reply = lambda message, context=None: "stub-reply"
    app = main.create_app()
    c = app.test_client()

    r = c.get("/health")
    assert r.status_code == 200 and r.get_json().get("status") == "ok"

    r = c.post("/api/chat", json={"message": "ping"})
    assert r.status_code == 200 and r.get_json().get("reply") == "stub-reply"


def live_check_openai() -> None:
    from functions import get_assistant_reply

    _req("OPENAI_API_KEY")
    msg = get_assistant_reply("Скажи 'ok' одним словом.", context="smoke-test")
    if not msg:
        raise SystemExit("OpenAI returned empty response")


def live_check_telegram_notify() -> None:
    from functions import send_service_notification

    _req("TELEGRAM_BOT_TOKEN")
    _req("TELEGRAM_ADMIN_CHAT_ID")
    send_service_notification("smoke-test: telegram notification")


def live_check_google_sheets_append() -> None:
    from functions import BookingData, append_booking_to_sheet

    _req("GOOGLE_SHEETS_SPREADSHEET_ID")
    cred_path = _req("GOOGLE_APPLICATION_CREDENTIALS")
    if not os.path.exists(cred_path):
        raise SystemExit(f"GOOGLE_APPLICATION_CREDENTIALS not found: {cred_path}")

    booking = BookingData(
        name="Smoke",
        phone="+70000000000",
        service="smoke-test",
        date_time=time.strftime("%Y-%m-%d %H:%M"),
        master="smoke",
        comment="automated test row",
        source="smoke",
    )
    append_booking_to_sheet(booking)


def live_check_tilda() -> None:
    base = _req("TILDA_SITE_URL")
    r = requests.get(base, timeout=15)
    if r.status_code >= 400:
        raise SystemExit(f"Tilda URL not reachable: {base} -> HTTP {r.status_code}")

    # Heuristic: see if the site HTML references our widget or /api/chat
    html = r.text or ""
    markers = ["tilda_chat_widget", "/api/chat", "ArtBeauty"]
    found = [m for m in markers if m in html]
    print(f"[INFO] Tilda reachable, markers found: {found or 'none'}")

    # If you host the widget JS/HTML on Tilda, the API URL must be absolute to your backend,
    # because Tilda can't proxy to your VPS by default.
    api_base = _opt("PUBLIC_API_BASE_URL", "").rstrip("/")
    if api_base:
        # Check that backend is reachable from public Internet
        health = urljoin(api_base + "/", "health")
        rr = requests.get(health, timeout=15)
        if rr.status_code != 200:
            raise SystemExit(f"Backend health not reachable at {health}: HTTP {rr.status_code}")


def main() -> None:
    print("== smoke_test ==")
    check_files()
    check_local_flask()
    print("[OK] local flask handlers")

    if _bool("LIVE_OPENAI"):
        live_check_openai()
        print("[OK] openai live call")

    if _bool("LIVE_TELEGRAM"):
        live_check_telegram_notify()
        print("[OK] telegram notify live call")

    if _bool("LIVE_SHEETS"):
        live_check_google_sheets_append()
        print("[OK] google sheets append live call")

    if _bool("LIVE_TILDA"):
        live_check_tilda()
        print("[OK] tilda reachability check")


if __name__ == "__main__":
    try:
        main()
    except AssertionError as exc:
        raise SystemExit(f"Assertion failed: {exc}")
