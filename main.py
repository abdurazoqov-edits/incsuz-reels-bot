# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Asosiy ishga tushirish nuqtasi: Flask Web Service + Telegram Bot + Scheduler."""
from __future__ import annotations

import logging
import signal
import sys
import time
from typing import Any

import telebot
from telebot import apihelper, types

import config
from bot_handlers import register_handlers
from firebase_db import FirebaseDB
from instagram_client import InstagramClient, JobBroker
from scheduler_worker import ReelsAutomationEngine
from video_processor import TempMediaRegistry
from web import WebServer, create_flask_app

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
)
log = logging.getLogger("incsuz_reels.main")

apihelper.CONNECT_TIMEOUT = 30
apihelper.READ_TIMEOUT = 60


def main() -> None:
    if not config.BOT_TOKEN:
        log.error("BOT_TOKEN topilmadi! .env yoki Render Environment Variables ni tekshiring.")
        sys.exit(1)

    db = FirebaseDB(config.FIREBASE_DB_URL)
    try:
        db.connect()
    except Exception as e:
        log.warning("Firebase RTDB ulanishda ogohlantirish: %s", e)

    registry = TempMediaRegistry(config.TEMP_MEDIA_DIR, config.TEMP_FILE_TTL_SEC)
    broker = JobBroker()

    bot = telebot.TeleBot(config.BOT_TOKEN, threaded=True, num_threads=8)

    def notify_admin(text: str) -> None:
        for aid in sorted(config.ADMIN_IDS):
            try:
                bot.send_message(aid, text, parse_mode="HTML", disable_web_page_preview=True)
            except Exception as e:
                log.warning("Admin (%s) ga xabar yuborilmadi: %s", aid, e)

    def on_zapier_callback(data: dict[str, Any], meta: dict[str, Any] | None) -> None:
        action = str(data.get("action") or (meta or {}).get("action") or "")
        if data.get("profile"):
            db.update_ig_cache({"profile": data["profile"]})
        if isinstance(data.get("posts"), list):
            db.update_ig_cache({"recent_media_comments": data["posts"]})

        # Agar webhook wait timeoutidan keyin kechikib javob kelsa, adminni xabardor qilamiz
        if meta is None and action == "publish_video":
            ok = bool(data.get("ok", True))
            title = str(data.get("title") or "Reels")
            if ok:
                db.record_post_result(
                    ok=True,
                    title=title,
                    source_type="zapier_async",
                    permalink=str(data.get("permalink") or ""),
                    post_id=str(data.get("post_id") or ""),
                )
                msg = f"✅ <b>Zapier Reels joyladi!</b>\n🎬 {title}"
                if data.get("permalink"):
                    msg += f"\n🔗 {data['permalink']}"
                notify_admin(msg)
            else:
                err = str(data.get("error") or "Noma'lum xato")
                db.record_post_result(ok=False, title=title, source_type="zapier_async", error=err)
                notify_admin(f"❌ <b>Zapier joylashda xato:</b>\n{err}")

    ig = InstagramClient(db=db, broker=broker, on_async_callback=on_zapier_callback)
    engine = ReelsAutomationEngine(
        db=db,
        registry=registry,
        ig=ig,
        bot_token=config.BOT_TOKEN,
        notify_admin=notify_admin,
    )

    register_handlers(bot=bot, db=db, registry=registry, ig=ig, engine=engine)

    def handle_telegram_webhook(raw_json: str) -> None:
        update = types.Update.de_json(raw_json)
        if update:
            bot.process_new_updates([update])

    flask_app = create_flask_app(
        db=db,
        registry=registry,
        broker=broker,
        telegram_update_handler=handle_telegram_webhook,
        zapier_callback_handler=on_zapier_callback,
    )
    server = WebServer(host="0.0.0.0", port=config.PORT, app=flask_app)
    server.start()

    try:
        bot.set_my_commands(
            [
                types.BotCommand("start", "Boshqaruv panelini ochish"),
                types.BotCommand("admin", "Admin panel"),
                types.BotCommand("cancel", "Joriy amalni bekor qilish"),
                types.BotCommand("help", "Qo'llanma"),
            ]
        )
    except Exception as e:
        log.warning("Komandalarni o'rnatishda ogohlantirish: %s", e)

    engine.start()

    settings = db.get_settings()
    public_base = str(settings.get("public_base_url") or config.PUBLIC_BASE_URL or "").strip().rstrip("/")
    use_webhook = config.BOT_MODE == "webhook" or (config.BOT_MODE == "auto" and bool(public_base))

    stopping = False

    def _handle_sig(_signum, _frame) -> None:
        nonlocal stopping
        stopping = True
        log.info("To'xtatish signali qabul qilindi...")
        engine.stop()
        try:
            bot.stop_polling()
        except Exception:
            pass
        server.stop()

    signal.signal(signal.SIGTERM, _handle_sig)
    signal.signal(signal.SIGINT, _handle_sig)

    if use_webhook and public_base:
        webhook_url = f"{public_base}{config.WEBHOOK_PATH}"
        try:
            bot.remove_webhook()
            time.sleep(0.3)
            bot.set_webhook(url=webhook_url, drop_pending_updates=False)
            log.info("Telegram Webhook ulandi: %s", webhook_url)
            while not stopping:
                time.sleep(1)
            return
        except Exception as e:
            log.warning("Webhook ulashda xato, polling rejimiga o'tilmoqda: %s", e)

    try:
        bot.remove_webhook()
    except Exception:
        pass

    log.info("Bot polling rejimida ishga tushdi: @%s | Instagram: @%s", config.BOT_USERNAME, config.IG_USERNAME)
    while not stopping:
        try:
            bot.infinity_polling(timeout=60, long_polling_timeout=30, skip_pending=True)
        except Exception as e:
            if stopping:
                break
            log.warning("Polling xatosi (5 soniyadan so'ng qayta ulanadi): %s", e)
            time.sleep(5)


if __name__ == "__main__":
    main()
