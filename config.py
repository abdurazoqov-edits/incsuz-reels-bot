# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Konfiguratsiya va muhit o'zgaruvchilari (.env / Render Env Vars)."""
from __future__ import annotations

import hashlib
import os
import tempfile
from datetime import timedelta, timezone, tzinfo
from pathlib import Path
from zoneinfo import ZoneInfo

BASE_DIR = Path(__file__).resolve().parent


def _load_env_file(env_path: Path) -> None:
    """python-dotenv bo'lsa ham, bo'lmasa ham .env faylini xavfsiz yuklaydi."""
    try:
        from dotenv import load_dotenv  # type: ignore

        load_dotenv(env_path)
        return
    except ImportError:
        pass

    if not env_path.is_file():
        return
    for raw_line in env_path.read_text(encoding="utf-8").splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        key = key.strip()
        val = val.strip().strip('"').strip("'")
        if key and key not in os.environ:
            os.environ[key] = val


_load_env_file(BASE_DIR / ".env")


def get_tz(tz_name: str = "Asia/Tashkent") -> tzinfo:
    try:
        return ZoneInfo(tz_name)
    except Exception:
        return timezone(timedelta(hours=5))


BOT_TOKEN: str = (os.getenv("BOT_TOKEN") or "").strip()
BOT_USERNAME: str = (os.getenv("BOT_USERNAME") or "Yumshoq_h_bot").strip().lstrip("@")
BOT_LINK: str = f"https://t.me/{BOT_USERNAME}"

_raw_admins = os.getenv("ADMIN_IDS") or os.getenv("ADMIN_ID") or "8426582765"
ADMIN_IDS: set[int] = {
    int(x.strip())
    for x in _raw_admins.split(",")
    if x.strip().lstrip("-").isdigit()
}
PRIMARY_ADMIN_ID: int = next(iter(sorted(ADMIN_IDS)), 8426582765)

FIREBASE_DB_URL: str = (os.getenv("FIREBASE_DB_URL") or "").strip().rstrip("/")

IG_USER_ID: str = (os.getenv("IG_USER_ID") or "17841464703127192").strip()
IG_USERNAME: str = (os.getenv("IG_USERNAME") or "incsuz").strip().lstrip("@")

ZAPIER_WEBHOOK_URL: str = (os.getenv("ZAPIER_WEBHOOK_URL") or "").strip()
IG_ACCESS_TOKEN: str = (os.getenv("IG_ACCESS_TOKEN") or "").strip()
OPENROUTER_API_KEY: str = (os.getenv("OPENROUTER_API_KEY") or "").strip()

PUBLIC_BASE_URL: str = (
    os.getenv("PUBLIC_BASE_URL")
    or os.getenv("RENDER_EXTERNAL_URL")
    or ""
).strip().rstrip("/")

_raw_secret = (os.getenv("APP_SECRET") or "").strip()
if _raw_secret:
    APP_SECRET: str = _raw_secret
elif BOT_TOKEN:
    APP_SECRET = hashlib.sha256(f"{BOT_TOKEN}:incsuz-reels-secret".encode("utf-8")).hexdigest()[:32]
else:
    APP_SECRET = "local-dev-secret-change-me"

WEBHOOK_PATH: str = f"/webhook/{hashlib.sha256(APP_SECRET.encode('utf-8')).hexdigest()[:24]}"

PORT: int = int(os.getenv("PORT") or "10000")
BOT_MODE: str = (os.getenv("BOT_MODE") or "auto").strip().lower()
DEFAULT_TIMEZONE: str = (os.getenv("TZ") or "Asia/Tashkent").strip()

TEMP_MEDIA_DIR: Path = Path(
    os.getenv("TEMP_MEDIA_DIR") or (Path(tempfile.gettempdir()) / "incsuz_reels")
)
MAX_VIDEO_MB_TELEGRAM: int = 20
MAX_VIDEO_MB_LINK: int = 120
TEMP_FILE_TTL_SEC: int = 1800  # 30 daqiqadan keyin temp fayllar avtomatik tozalanadi

CREATOR_NAME: str = "Abdurazokov"
CREATOR_USERNAME: str = "@incsuz"
