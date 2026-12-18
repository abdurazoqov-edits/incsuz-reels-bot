# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Instagram Business (@incsuz) bilan ishlash mijozi:
1) To'g'ridan-to'g'ri Meta Graph API (IG_ACCESS_TOKEN bo'lsa)
2) Zapier Webhook Bridge (ZAPIER_WEBHOOK_URL bo'lsa)
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from typing import Any, Callable

import requests

from config import APP_SECRET
from firebase_db import FirebaseDB

log = logging.getLogger("incsuz_reels.instagram")

GRAPH_API_BASE = "https://graph.facebook.com/v20.0"


class InstagramError(RuntimeError):
    """Instagram API yoki Zapier Bridge xatosi."""


class JobBroker:
    """Zapier webhook callback javoblarini kutish va sinxronlashtirish."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._waiters: dict[str, dict[str, Any]] = {}

    def register(self, job_id: str, meta: dict[str, Any] | None = None) -> threading.Event:
        ev = threading.Event()
        with self._lock:
            self._waiters[job_id] = {
                "event": ev,
                "result": None,
                "meta": dict(meta or {}),
                "created_at": time.time(),
            }
        return ev

    def resolve(self, job_id: str, payload: dict[str, Any]) -> dict[str, Any] | None:
        with self._lock:
            entry = self._waiters.get(job_id)
            if not entry:
                return None
            entry["result"] = dict(payload)
            entry["event"].set()
            return dict(entry.get("meta") or {})

    def wait(self, job_id: str, timeout: int = 150) -> dict[str, Any] | None:
        with self._lock:
            entry = self._waiters.get(job_id)
        if not entry:
            return None
        signaled = entry["event"].wait(timeout=timeout)
        with self._lock:
            final = self._waiters.pop(job_id, None)
        if signaled and final:
            return final.get("result")
        return None

    def pop_meta(self, job_id: str) -> dict[str, Any] | None:
        with self._lock:
            entry = self._waiters.get(job_id)
            return dict(entry.get("meta") or {}) if entry else None


class InstagramClient:
    def __init__(
        self,
        db: FirebaseDB,
        broker: JobBroker,
        on_async_callback: Callable[[dict[str, Any]], None] | None = None,
    ) -> None:
        self.db = db
        self.broker = broker
        self.on_async_callback = on_async_callback
        self._session = requests.Session()

    def connection_mode(self) -> str:
        s = self.db.get_settings()
        if str(s.get("ig_access_token") or "").strip():
            return "meta_api"
        if str(s.get("zapier_webhook_url") or "").strip():
            return "zapier_webhook"
        return "unconfigured"

    def _public_base(self) -> str:
        s = self.db.get_settings()
        return str(s.get("public_base_url") or "").strip().rstrip("/")

    # --- Direct Meta Graph API ---

    def _graph_req(self, method: str, path: str, token: str, **kwargs: Any) -> dict[str, Any]:
        url = f"{GRAPH_API_BASE}/{path.lstrip('/')}"
        params = dict(kwargs.pop("params", {}) or {})
        params["access_token"] = token
        resp = self._session.request(method, url, params=params, timeout=30, **kwargs)
        try:
            body = resp.json()
        except Exception:
            body = {"raw": resp.text[:300]}
        if resp.status_code >= 400 or "error" in body:
            err = body.get("error") if isinstance(body, dict) else body
            if isinstance(err, dict):
                msg = f"{err.get('message', 'API xatosi')} (code={err.get('code')}, subcode={err.get('error_subcode')})"
            else:
                msg = str(err)
            raise InstagramError(msg)
        return body

    def _meta_publish_reel(self, ig_user_id: str, token: str, video_url: str, caption: str) -> dict[str, Any]:
        created = self._graph_req(
            "POST",
            f"{ig_user_id}/media",
            token,
            data={
                "media_type": "REELS",
                "video_url": video_url,
                "caption": caption,
                "share_to_feed": "true",
            },
        )
        creation_id = created.get("id")
        if not creation_id:
            raise InstagramError("Meta API konteyner ID qaytarmadi.")

        # Konteyner tayyor bo'lishini kutamiz (max ~3 daqiqa)
        deadline = time.time() + 180
        last_status = ""
        while time.time() < deadline:
            st = self._graph_req(
                "GET",
                creation_id,
                token,
                params={"fields": "status_code,status"},
            )
            code = str(st.get("status_code") or "").upper()
            last_status = f"{code}: {st.get('status', '')}".strip(": ")
            if code == "FINISHED":
                break
            if code in {"ERROR", "EXPIRED"}:
                raise InstagramError(f"Instagram video qayta ishlashda rad etdi ({last_status}).")
            time.sleep(5)
        else:
            raise InstagramError(f"Instagram video konteyneri vaqtida tayyor bo'lmadi ({last_status}).")

        pub = self._graph_req(
            "POST",
            f"{ig_user_id}/media_publish",
            token,
            data={"creation_id": creation_id},
        )
        post_id = str(pub.get("id") or "")
        permalink = ""
        if post_id:
            try:
                info = self._graph_req("GET", post_id, token, params={"fields": "id,permalink,timestamp"})
                permalink = str(info.get("permalink") or "")
            except Exception:
                pass
        return {"ok": True, "post_id": post_id, "permalink": permalink, "mode": "meta_api"}

    # --- Zapier Webhook Bridge ---

    def _call_zapier(
        self,
        action: str,
        payload: dict[str, Any],
        wait_timeout: int = 160,
        meta: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        s = self.db.get_settings()
        webhook_url = str(s.get("zapier_webhook_url") or "").strip()
        if not webhook_url:
            raise InstagramError(
                "Instagram ulanishi sozlanmagan: Render'da ZAPIER_WEBHOOK_URL yoki IG_ACCESS_TOKEN kiriting."
            )

        base = self._public_base()
        job_id = f"job_{int(time.time())}_{secrets.token_hex(4)}"
        callback_url = f"{base}/api/zapier-callback" if base else ""

        body = {
            "secret": APP_SECRET,
            "job_id": job_id,
            "action": action,
            "ig_user_id": str(s.get("ig_user_id") or ""),
            "ig_username": str(s.get("ig_username") or "incsuz"),
            "callback_url": callback_url,
            **payload,
        }

        ev = self.broker.register(job_id, meta=meta) if callback_url else None
        resp = self._session.post(webhook_url, json=body, timeout=25)
        if resp.status_code >= 400:
            if ev:
                self.broker.wait(job_id, timeout=0)
            raise InstagramError(f"Zapier webhook xatosi (HTTP {resp.status_code}): {resp.text[:200]}")

        if not callback_url:
            return {
                "ok": True,
                "accepted": True,
                "job_id": job_id,
                "mode": "zapier_webhook",
                "note": "Zapier'ga yuborildi (PUBLIC_BASE_URL hali aniqlanmagani uchun callback kutilmadi).",
            }

        result = self.broker.wait(job_id, timeout=wait_timeout)
        if result is None:
            return {
                "ok": True,
                "pending": True,
                "job_id": job_id,
                "mode": "zapier_webhook",
                "note": "So'rov Zapier'ga yuborildi va fon rejimida bajarilmoqda.",
            }
        if not result.get("ok", True):
            raise InstagramError(str(result.get("error") or "Zapier workflow xato qaytardi."))
        return result

    # --- Public Unified Interface ---

    def publish_reel(
        self,
        video_url: str,
        caption: str,
        media_token: str = "",
        title: str = "",
    ) -> dict[str, Any]:
        s = self.db.get_settings()
        ig_user_id = str(s.get("ig_user_id") or "")
        token = str(s.get("ig_access_token") or "").strip()
        if token:
            return self._meta_publish_reel(ig_user_id, token, video_url, caption)

        return self._call_zapier(
            "publish_video",
            {"video_url": video_url, "caption": caption, "media_token": media_token},
            wait_timeout=170,
            meta={"action": "publish_video", "media_token": media_token, "title": title, "caption": caption},
        )

    def fetch_account_stats(self) -> dict[str, Any]:
        s = self.db.get_settings()
        ig_user_id = str(s.get("ig_user_id") or "")
        token = str(s.get("ig_access_token") or "").strip()
        if token:
            data = self._graph_req(
                "GET",
                ig_user_id,
                token,
                params={
                    "fields": (
                        "id,username,name,followers_count,media_count,"
                        "media.limit(8){id,caption,media_type,timestamp,permalink,like_count,comments_count}"
                    )
                },
            )
            cached = self.db.update_ig_cache({"profile": data})
            return {"ok": True, "profile": cached.get("profile") or data, "mode": "meta_api"}

        res = self._call_zapier("get_stats", {}, wait_timeout=35, meta={"action": "get_stats"})
        if res.get("profile"):
            self.db.update_ig_cache({"profile": res["profile"]})
        return res

    def fetch_recent_comments(self) -> dict[str, Any]:
        s = self.db.get_settings()
        ig_user_id = str(s.get("ig_user_id") or "")
        token = str(s.get("ig_access_token") or "").strip()
        if token:
            data = self._graph_req(
                "GET",
                f"{ig_user_id}/media",
                token,
                params={
                    "limit": 10,
                    "fields": "id,caption,permalink,comments.limit(20){id,text,username,timestamp,replies{id,text,username}}",
                },
            )
            posts = data.get("data") or []
            self.db.update_ig_cache({"recent_media_comments": posts})
            return {"ok": True, "posts": posts, "mode": "meta_api"}

        res = self._call_zapier("sync_comments", {}, wait_timeout=35, meta={"action": "sync_comments"})
        if isinstance(res.get("posts"), list):
            self.db.update_ig_cache({"recent_media_comments": res["posts"]})
        return res

    def reply_to_comment(self, comment_id: str, message: str) -> dict[str, Any]:
        s = self.db.get_settings()
        token = str(s.get("ig_access_token") or "").strip()
        if token:
            res = self._graph_req("POST", f"{comment_id}/replies", token, data={"message": message})
            return {"ok": True, "reply_id": res.get("id", ""), "mode": "meta_api"}

        return self._call_zapier(
            "reply_comment",
            {"comment_id": comment_id, "message": message},
            wait_timeout=25,
            meta={"action": "reply_comment", "comment_id": comment_id},
        )
