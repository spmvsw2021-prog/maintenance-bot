import os
from zoneinfo import ZoneInfo


def _db(url: str) -> str:
    for old in ("postgres://", "postgresql://"):
        if url.startswith(old):
            return "postgresql+asyncpg://" + url[len(old):]
    return url


BOT_TOKEN = os.environ["BOT_TOKEN"]
DATABASE_URL = _db(os.environ["DATABASE_URL"])
BASE_URL = os.getenv("BASE_URL", "").rstrip("/")
USE_WEBHOOK = os.getenv("USE_WEBHOOK", "0") == "1"
WEBHOOK_SECRET = os.getenv("WEBHOOK_SECRET", "change-me")
SECRET_KEY = os.getenv("SECRET_KEY", "change-me")
TZ = ZoneInfo(os.getenv("TIMEZONE", "Asia/Kolkata"))
ADMIN_IDS = {int(x) for x in os.getenv("ADMIN_TELEGRAM_IDS", "").split(",") if x.strip()}
