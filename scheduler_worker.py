# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Reels nashr qiluvchi (Publisher), avto-javob tekshiruvchi va fon jadvali (Scheduler)."""
from __future__ import annotations

import logging
import threading
import time
from datetime import datetime
from typing import Any, Callable

from config import DEFAULT_TIMEZONE, get_tz
from content_engine import build_post_caption, generate_comment_reply
from firebase_db import FirebaseDB
from instagram_client import InstagramClient, InstagramError
from video_processor import TempMediaRegistry, VideoError, prepare_media_for_publish

log = logging.getLogger("incsuz_reels.scheduler")


class ReelsAutomationEngine:
    """Video tayyorlash, Reels joylash, kommentariyaga javob va jadval nazorati."""

    def __init__(
        self,
        db: FirebaseDB,
        registry: TempMediaRegistry,
        ig: InstagramClient,
        bot_token: str,
        notify_admin: Callable[[str], None] | None = None,
    ) -> None:
        self.db = db
        self.registry = registry
        self.ig = ig
        self.bot_token = bot_token
        self.notify_admin = notify_admin

        self._publish_lock = threading.Lock()
        self._reply_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._thread: threading.Thread | None = None

    def start(self) -> None:
        if self._thread and self._thread.is_alive():
            return
        self._stop_event.clear()
        self._thread = threading.Thread(target=self._run_loop, name="reels-scheduler", daemon=True)
        self._thread.start()
        log.info("Reels scheduler ishga tushdi.")

    def stop(self) -> None:
        self._stop_event.set()

    def _notify(self, text: str) -> None:
        if self.notify_admin:
            try:
                self.notify_admin(text)
            except Exception as e:
                log.warning("Admin xabarnoma xatosi: %s", e)

    def _is_within_active_hours(self, settings: dict[str, Any]) -> bool:
        tz = get_tz(str(settings.get("timezone") or DEFAULT_TIMEZONE))
        now_h = datetime.now(tz).hour
        start_h = max(0, min(23, int(settings.get("active_start_hour") or 0)))
        end_h = max(1, min(24, int(settings.get("active_end_hour") or 24)))
        if end_h <= start_h:
            return True
        return start_h <= now_h < end_h

    def publish_item(
        self,
        qid: str,
        manual: bool = False,
        progress_cb: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        """Navbatdagi yoki tanlangan bitta videoni HDR formatlab Instagramga joylaydi."""
        if not self._publish_lock.acquire(blocking=False):
            return {"ok": False, "error": "Hozir boshqa video yuklanmoqda, biroz kuting."}

        media_token = ""
        release_immediately = True
        try:
            item = self.db.get_queue_item(qid)
            if not item:
                return {"ok": False, "error": "Video navbatda topilmadi."}

            settings = self.db.get_settings()
            public_base = str(settings.get("public_base_url") or "").strip().rstrip("/")
            if not public_base:
                return {
                    "ok": False,
                    "error": (
                        "PUBLIC_BASE_URL hali aniqlanmagan! Render URL'ingizni "
                        "Sozlamalar -> Public URL ga kiriting yoki /health ni bir marta oching."
                    ),
                }

            mode = self.ig.connection_mode()
            if mode == "unconfigured":
                return {
                    "ok": False,
                    "error": (
                        "Instagram ulanishi kiritilmagan: Sozlamalar bo'limidan "
                        "ZAPIER_WEBHOOK_URL yoki IG_ACCESS_TOKEN ni kiriting."
                    ),
                }

            self.db.update_queue_item(qid, status="publishing", attempts=int(item.get("attempts") or 0) + 1)

            media_token, _ = prepare_media_for_publish(
                bot_token=self.bot_token,
                item=item,
                settings=settings,
                registry=self.registry,
                progress_cb=progress_cb,
            )
            video_url = f"{public_base}/media/{media_token}.mp4"
            caption, used_tags = build_post_caption(self.db, item=item)

            if progress_cb:
                progress_cb("📤 3/3: @incsuz Instagram sahifasiga joylanmoqda...")

            result = self.ig.publish_reel(
                video_url=video_url,
                caption=caption,
                media_token=media_token,
                title=str(item.get("title") or "Reels"),
            )

            if result.get("pending"):
                # Zapier asinxron callback kelguncha /media faylini TTL tugaguncha qoldiramiz
                release_immediately = False
                self.db.delete_queue_item(qid)
                if not manual:
                    self.db.recalculate_next_post()
                return {
                    "ok": True,
                    "pending": True,
                    "title": item.get("title"),
                    "caption": caption,
                    "note": result.get("note") or "Zapier'ga yuborildi.",
                }

            # Muvaffaqiyatli yakunlandi
            self.db.delete_queue_item(qid)
            self.db.record_post_result(
                ok=True,
                title=str(item.get("title") or "Reels"),
                source_type=str(item.get("source_type") or ""),
                caption=caption,
                permalink=str(result.get("permalink") or ""),
                post_id=str(result.get("post_id") or ""),
                used_hashtags=used_tags,
            )
            if not manual:
                self.db.recalculate_next_post()

            return {
                "ok": True,
                "title": item.get("title"),
                "caption": caption,
                "post_id": result.get("post_id") or "",
                "permalink": result.get("permalink") or "",
                "mode": result.get("mode") or mode,
            }

        except (VideoError, InstagramError, Exception) as e:
            err_msg = str(e)
            log.exception("Reels joylashda xato (%s): %s", qid, err_msg)
            item = self.db.get_queue_item(qid)
            if item:
                attempts = int(item.get("attempts") or 1)
                new_status = "failed" if attempts >= 3 else "pending"
                self.db.update_queue_item(qid, status=new_status, last_error=err_msg[:350])
                self.db.record_post_result(
                    ok=False,
                    title=str(item.get("title") or "Reels"),
                    source_type=str(item.get("source_type") or ""),
                    error=err_msg,
                )
            if not manual:
                self.db.recalculate_next_post()
            return {"ok": False, "error": err_msg}
        finally:
            if release_immediately and media_token:
                self.registry.release(media_token)
            self._publish_lock.release()

    def publish_next(
        self,
        manual: bool = False,
        progress_cb: Callable[[str], None] | None = None,
    ) -> dict[str, Any]:
        nxt = self.db.next_pending_item()
        if not nxt:
            return {"ok": False, "error": "Navbat bo'sh — joylash uchun video yo'q."}
        return self.publish_item(str(nxt["id"]), manual=manual, progress_cb=progress_cb)

    def check_and_reply_comments(self) -> dict[str, Any]:
        """Yangi kommentariyalarni tekshiradi va avto-javob yuboradi."""
        if not self._reply_lock.acquire(blocking=False):
            return {"ok": False, "error": "Avto-javob tekshiruvi hozir ketmoqda."}
        try:
            if self.ig.connection_mode() == "unconfigured":
                return {"ok": False, "error": "Instagram ulanishi sozlanmagan."}

            res = self.ig.fetch_recent_comments()
            self.db.update_settings(autoreply_last_check_at=int(time.time()))
            if res.get("pending"):
                return {"ok": True, "pending": True, "replied": 0}

            posts = res.get("posts") or []
            settings = self.db.get_settings()
            own_username = str(settings.get("ig_username") or "incsuz").lower()
            replied_list: list[dict[str, str]] = []

            for post in posts:
                post_caption = str(post.get("caption") or "")
                comments_obj = post.get("comments") or {}
                comments = comments_obj.get("data") if isinstance(comments_obj, dict) else comments_obj
                if not isinstance(comments, list):
                    continue
                for c in comments:
                    cid = str(c.get("id") or "")
                    text = str(c.get("text") or "").strip()
                    uname = str(c.get("username") or "").strip()
                    if not cid or not text:
                        continue
                    if uname.lower() == own_username:
                        continue
                    if self.db.is_comment_replied(cid):
                        continue

                    # Agar allaqachon o'zimizdan reply bo'lsa, o'tkazib yuboramiz
                    replies_obj = c.get("replies") or {}
                    replies = replies_obj.get("data") if isinstance(replies_obj, dict) else replies_obj
                    already_ours = any(
                        str(r.get("username") or "").lower() == own_username
                        for r in (replies or [])
                        if isinstance(r, dict)
                    )
                    if already_ours:
                        self.db.mark_comment_replied(cid)
                        continue

                    reply_msg = generate_comment_reply(
                        self.db,
                        comment_text=text,
                        commenter_username=uname,
                        post_caption=post_caption,
                    )
                    self.ig.reply_to_comment(cid, reply_msg)
                    self.db.mark_comment_replied(cid)
                    self.db.increment_replies(1)
                    replied_list.append({"username": uname, "comment": text, "reply": reply_msg})
                    if len(replied_list) >= 5:
                        break
                if len(replied_list) >= 5:
                    break

            if replied_list and settings.get("notify_on_reply", True):
                lines = ["💬 <b>Avto-javob yuborildi:</b>"]
                for r in replied_list:
                    lines.append(f"• @{r['username']}: <i>{r['comment'][:60]}</i>\n  ↳ {r['reply'][:100]}")
                self._notify("\n".join(lines))

            return {"ok": True, "replied": len(replied_list), "items": replied_list}
        except Exception as e:
            log.warning("Kommentariya tekshiruv xatosi: %s", e)
            return {"ok": False, "error": str(e)}
        finally:
            self._reply_lock.release()

    def _run_loop(self) -> None:
        while not self._stop_event.is_set():
            try:
                self.registry.cleanup_expired()
                now = int(time.time())
                settings = self.db.get_settings()

                # 1) Avto-post tekshiruvi
                if settings.get("autopost_enabled"):
                    next_at = int(settings.get("next_post_at") or 0)
                    if next_at <= 0:
                        next_at = self.db.recalculate_next_post()
                    if now >= next_at:
                        stats = self.db.get_stats()
                        daily_limit = max(1, min(100, int(settings.get("daily_limit") or 24)))
                        if int(stats.get("today_posted") or 0) >= daily_limit:
                            self.db.recalculate_next_post()
                        elif not self._is_within_active_hours(settings):
                            self.db.recalculate_next_post()
                        elif self.db.next_pending_item():
                            res = self.publish_next(manual=False)
                            if settings.get("notify_on_post", True):
                                if res.get("ok") and not res.get("pending"):
                                    link = res.get("permalink") or ""
                                    msg = f"✅ <b>Avto-post joylandi!</b>\n🎬 {res.get('title')}"
                                    if link:
                                        msg += f"\n🔗 {link}"
                                    self._notify(msg)
                                elif not res.get("ok"):
                                    self._notify(f"⚠️ <b>Avto-post xatosi:</b>\n{res.get('error')}")
                        else:
                            # Navbat bo'sh bo'lsa keyingi oynani belgilab qo'yamiz
                            self.db.recalculate_next_post()

                # 2) Kommentariyaga avto-javob tekshiruvi
                if settings.get("autoreply_enabled"):
                    last_chk = int(settings.get("autoreply_last_check_at") or 0)
                    chk_sec = max(3, int(settings.get("autoreply_interval_min") or 10)) * 60
                    if now - last_chk >= chk_sec:
                        self.check_and_reply_comments()
            except Exception as e:
                log.exception("Scheduler loop xatosi: %s", e)

            self._stop_event.wait(15)
