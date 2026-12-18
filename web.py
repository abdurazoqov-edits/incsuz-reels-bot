# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Render Web Service, UptimeRobot, vaqtinchalik /media va Telegram Webhook uchun Flask server."""
from __future__ import annotations

import hmac
import logging
import threading
import time
from typing import Any, Callable

from flask import Flask, abort, jsonify, request, send_file
from werkzeug.serving import make_server

from config import APP_SECRET, BOT_USERNAME, CREATOR_NAME, CREATOR_USERNAME, IG_USERNAME, WEBHOOK_PATH
from firebase_db import FirebaseDB
from instagram_client import JobBroker
from video_processor import TempMediaRegistry

log = logging.getLogger("incsuz_reels.web")
_START_TIME = time.time()


def _detect_public_base_url() -> str:
    host = (request.headers.get("X-Forwarded-Host") or request.host or "").split(",")[0].strip()
    if not host or host.startswith("127.0.0.1") or host.startswith("localhost"):
        return ""
    proto = (request.headers.get("X-Forwarded-Proto") or request.scheme or "https").split(",")[0].strip()
    if host.endswith(".onrender.com"):
        proto = "https"
    return f"{proto}://{host}".rstrip("/")


def create_flask_app(
    db: FirebaseDB,
    registry: TempMediaRegistry,
    broker: JobBroker,
    telegram_update_handler: Callable[[str], None] | None = None,
    zapier_callback_handler: Callable[[dict[str, Any], dict[str, Any] | None], None] | None = None,
    status_provider: Callable[[], dict[str, Any]] | None = None,
) -> Flask:
    app = Flask("incsuz_reels_service")
    logging.getLogger("werkzeug").setLevel(logging.WARNING)

    @app.before_request
    def _capture_public_url() -> None:
        settings = db.get_settings()
        if not str(settings.get("public_base_url") or "").strip():
            detected = _detect_public_base_url()
            if detected:
                db.update_settings(public_base_url=detected)
                log.info("PUBLIC_BASE_URL avtomatik aniqlandi: %s", detected)

    @app.route("/", methods=["GET", "HEAD"])
    @app.route("/health", methods=["GET", "HEAD"])
    @app.route("/ping", methods=["GET", "HEAD"])
    def health():
        settings = db.get_settings()
        stats = db.get_stats()
        payload = {
            "status": "ok",
            "service": "incsuz Reels Automation Bot",
            "bot": f"@{BOT_USERNAME}",
            "instagram": f"@{IG_USERNAME}",
            "creator": f"{CREATOR_NAME} ({CREATOR_USERNAME})",
            "firebase_connected": db.is_connected,
            "autopost_enabled": bool(settings.get("autopost_enabled")),
            "queue_count": len(db.get_queue()),
            "today_posted": int(stats.get("today_posted") or 0),
            "temp_disk_mb": registry.disk_usage_mb(),
            "uptime_sec": int(time.time() - _START_TIME),
        }
        if status_provider:
            try:
                payload.update(status_provider())
            except Exception:
                pass
        return jsonify(payload), 200

    @app.route("/media/<path:token_name>", methods=["GET", "HEAD"])
    def serve_temp_media(token_name: str):
        file_path = registry.resolve(token_name)
        if not file_path:
            abort(404)
        return send_file(
            file_path,
            mimetype="video/mp4",
            as_attachment=False,
            conditional=True,
        )

    @app.route("/api/zapier-callback", methods=["POST"])
    def zapier_callback():
        data = request.get_json(silent=True) or {}
        incoming_secret = str(data.get("secret") or request.headers.get("X-App-Secret") or "")
        if not incoming_secret or not hmac.compare_digest(incoming_secret, APP_SECRET):
            abort(403)

        media_token = str(data.get("media_token") or "")
        if media_token:
            registry.release(media_token)

        job_id = str(data.get("job_id") or "")
        meta = broker.resolve(job_id, data) if job_id else None
        if meta and meta.get("media_token"):
            registry.release(str(meta["media_token"]))

        if zapier_callback_handler:
            try:
                zapier_callback_handler(data, meta)
            except Exception as e:
                log.warning("Zapier callback handler xatosi: %s", e)

        return jsonify({"ok": True}), 200

    @app.route(WEBHOOK_PATH, methods=["POST"])
    def telegram_webhook():
        if not telegram_update_handler:
            abort(404)
        raw_json = request.get_data(as_text=True)
        if not raw_json:
            abort(400)
        telegram_update_handler(raw_json)
        return jsonify({"ok": True}), 200

    return app


class WebServer:
    """Flask HTTP serverni alohida thread'da xavfsiz ishga tushiradi."""

    def __init__(
        self,
        host: str,
        port: int,
        app: Flask,
    ) -> None:
        self.host = host
        self.port = port
        self.app = app
        self._server = None
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._server = make_server(self.host, self.port, self.app, threaded=True)
        self._thread = threading.Thread(
            target=self._server.serve_forever,
            name="flask-web",
            daemon=True,
        )
        self._thread.start()
        log.info("Flask web servis ishga tushdi: http://%s:%s", self.host, self.port)

    def stop(self) -> None:
        if self._server:
            try:
                self._server.shutdown()
            except Exception:
                pass
            self._server = None
