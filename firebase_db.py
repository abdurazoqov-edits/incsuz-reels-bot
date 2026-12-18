# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Firebase Realtime Database qatlami (in-memory kesh + darhol sinxronizatsiya).
Video fayllar bazaga va Render diskiga saqlanmaydi — faqat metadata, navbat,
jadval sozlamalari, hashtag to'plamlari va tarix saqlanadi.
"""
from __future__ import annotations

import logging
import secrets
import threading
import time
from datetime import datetime, timedelta
from typing import Any

import requests
from requests.adapters import HTTPAdapter
from urllib3.util.retry import Retry

from config import (
    DEFAULT_TIMEZONE,
    FIREBASE_DB_URL,
    IG_ACCESS_TOKEN,
    IG_USER_ID,
    IG_USERNAME,
    OPENROUTER_API_KEY,
    PUBLIC_BASE_URL,
    ZAPIER_WEBHOOK_URL,
    get_tz,
)

log = logging.getLogger("incsuz_reels.firebase")


def _as_dict(node: Any) -> dict[str, Any]:
    if isinstance(node, dict):
        return {str(k): v for k, v in node.items() if v is not None}
    if isinstance(node, list):
        return {str(i): v for i, v in enumerate(node) if v is not None}
    return {}


def default_hashtag_packs() -> dict[str, list[str]]:
    return {
        "uzbek_rek": [
            "#uzbekistan",
            "#tashkent",
            "#uzb",
            "#rek",
            "#rekomendatsiya",
            "#uzbekvideo",
            "#trenduz",
            "#uzbekcha",
            "#toshkent",
            "#samarqand",
            "#buxoro",
            "#andijon",
            "#fargona",
            "#namangan",
            "#uzbekreels",
        ],
        "romantic": [
            "#sevgi",
            "#muhabbat",
            "#romantika",
            "#yuragim",
            "#hayotim",
            "#baxt",
            "#qalbim",
            "#statuslar",
            "#sevgim",
            "#love",
            "#couple",
            "#aesthetic",
            "#mood",
            "#feelings",
            "#duet",
        ],
        "viral": [
            "#reels",
            "#reelsuz",
            "#reelsuzbekistan",
            "#viral",
            "#explore",
            "#trending",
            "#fyp",
            "#explorepage",
            "#instareels",
            "#top",
            "#video",
            "#shorts",
            "#rekga",
            "#trend",
        ],
        "motivation": [
            "#hayot",
            "#motivatsiya",
            "#psixologiya",
            "#ibrat",
            "#hikmat",
            "#maqsad",
            "#foydali",
            "#tafakkur",
            "#qadriyat",
            "#dunyo",
        ],
        "custom": [],
    }


def default_hooks() -> dict[str, list[str]]:
    return {
        "romantic": [
            "Oxirigacha ko'ring... 🤍✨",
            "Kimnidir eslatdimi? 💬❤️",
            "Shu hisni tushunganlar bormi? 🥀",
            "Ba'zi tuyg'ular so'zsiz ham seziladi... 💫",
            "Yurakka yetib boradigan kadr 🎥❤️",
            "Eng chiroyli lahza — kutilmaganida... ✨",
        ],
        "viral": [
            "To'xtang, oxirigacha ko'ring! 👀🔥",
            "99% odam buni oxirida tushunadi... ⚡",
            "Saqlab qo'ying, albatta kerak bo'ladi 📌✨",
            "Sizningcha to'g'rimi? Izohda qoldiring 👇🔥",
            "Buni ko'rmasdan o'tib ketmang 🎬✨",
        ],
        "motivation": [
            "Har bir lahza qadrli ⏳✨",
            "Bugungi eng muhim eslatma 💡",
            "O'zingizga ishoning, hammasi oldinda 🚀",
            "Kichik qadam — katta natija boshlanishi ✨",
        ],
    }


def default_autoreply_rules() -> dict[str, Any]:
    return {
        "keywords": {
            "salom": "Assalomu alaykum! Sahifamizga xush kelibsiz 🤍✨",
            "assalom": "Va alaykum assalom! Rahmat, kuningiz xayrli o'tsin 😊",
            "musiqa": "Trek nomi tez orada izohlarda yoki story'da chiqadi 🎵✨",
            "qo'shiq": "Qo'shiq nomi bilan qiziqqaningiz uchun rahmat, yaqin orada yozib qo'yamiz 🎶",
            "trek": "Musiqa yoqqanidan xursandmiz! 🎧🔥",
            "narx": "Batafsil ma'lumot uchun sahifamizni kuzatib boring yoki izohda yozib qoldiring ✨",
            "zo'r": "Katta rahmat! Sizning qo'llab-quvvatlashingiz biz uchun muhim ❤️🔥",
            "ajoyib": "Rahmat! Fikringiz bizni yanada ilhomlantiradi ✨🤍",
        },
        "defaults": [
            "Katta rahmat! Fikringiz biz uchun juda qadrli 🤍✨",
            "E'tiboringiz va qo'llab-quvvatlashingiz uchun rahmat! 🙌🔥",
            "Yoqqanidan xursandmiz! Obuna bo'lib qo'yishni unutmang ✨❤️",
            "Rahmat! Har kuni yangi va qiziqarli Reels'lar siz uchun 🎬💫",
        ],
    }


def default_settings() -> dict[str, Any]:
    return {
        "autopost_enabled": True,
        "schedule_mode": "interval",  # "interval" | "fixed_times"
        "interval_minutes": 60,  # Har soatda
        "fixed_times": ["09:00", "12:00", "15:00", "18:00", "21:00"],
        "active_start_hour": 0,  # 0..23
        "active_end_hour": 24,  # 1..24 (24 = kunu tun)
        "timezone": DEFAULT_TIMEZONE,
        "daily_limit": 24,
        "next_post_at": 0,
        "last_post_at": 0,
        "hdr_mode": "original",
        "smart_vertical_frame": False,
        "target_fps": 30,
        "caption_mode": "auto",  # "auto" | "manual_plus_auto" | "manual_only" | "empty"
        "hashtag_count": 8,
        "active_niche": "mixed",  # "mixed" | "romantic" | "viral" | "motivation" | "custom"
        "ai_captions_enabled": True,
        "autoreply_enabled": False,
        "autoreply_interval_min": 10,
        "autoreply_mode": "ai_or_template",  # "ai_or_template" | "template_only"
        "autoreply_last_check_at": 0,
        "notify_on_post": True,
        "notify_on_reply": True,
        "ig_user_id": IG_USER_ID,
        "ig_username": IG_USERNAME,
        "zapier_webhook_url": ZAPIER_WEBHOOK_URL,
        "ig_access_token": IG_ACCESS_TOKEN,
        "openrouter_api_key": OPENROUTER_API_KEY,
        "public_base_url": PUBLIC_BASE_URL,
    }


def _default_stats() -> dict[str, Any]:
    return {
        "total_posted": 0,
        "total_failed": 0,
        "total_replies": 0,
        "today_date": "",
        "today_posted": 0,
        "last_hashtags": [],
    }


class FirebaseDB:
    """Firebase RTDB REST bilan ishlaydigan barqaror saqlash qatlami."""

    def __init__(self, base_url: str = FIREBASE_DB_URL) -> None:
        self.base_url = (base_url or "").strip().rstrip("/")
        self._lock = threading.RLock()
        self._session = requests.Session()
        retries = Retry(
            total=3,
            backoff_factor=0.5,
            status_forcelist=[429, 500, 502, 503, 504],
            allowed_methods=["GET", "PUT", "PATCH", "DELETE"],
        )
        self._session.mount("https://", HTTPAdapter(max_retries=retries))

        self._settings: dict[str, Any] = default_settings()
        self._queue: dict[str, dict[str, Any]] = {}
        self._hashtag_packs: dict[str, list[str]] = default_hashtag_packs()
        self._hooks: dict[str, list[str]] = default_hooks()
        self._autoreply_rules: dict[str, Any] = default_autoreply_rules()
        self._replied_comments: dict[str, int] = {}
        self._history: dict[str, dict[str, Any]] = {}
        self._ig_cache: dict[str, Any] = {}
        self._stats: dict[str, Any] = _default_stats()
        self._admin_states: dict[str, dict[str, Any]] = {}
        self._pending_drafts: dict[str, dict[str, Any]] = {}
        self._connected: bool = False
        self._last_error: str = ""

    def _url(self, path: str = "") -> str:
        clean = path.strip("/")
        return f"{self.base_url}/{clean}.json" if clean else f"{self.base_url}/.json"

    def _req(self, method: str, path: str = "", json_data: Any = None, timeout: int = 12) -> Any:
        if not self.base_url:
            return None
        resp = self._session.request(method, self._url(path), json=json_data, timeout=timeout)
        if resp.status_code >= 400:
            raise RuntimeError(f"Firebase HTTP {resp.status_code} ({path}): {resp.text[:220]}")
        if not resp.text or resp.text == "null":
            return None
        return resp.json()

    def _safe_write(self, method: str, path: str, data: Any) -> bool:
        if not self.base_url:
            return False
        try:
            self._req(method, path, json_data=data)
            self._connected = True
            self._last_error = ""
            return True
        except Exception as e:
            self._last_error = str(e)
            log.warning("Firebase yozish xatosi (%s): %s", path, e)
            return False

    def connect(self) -> bool:
        """Firebase'dan barcha holatni yuklaydi; bo'sh bo'lsa boshlang'ich sozlamalarni yozadi."""
        if not self.base_url:
            log.warning("FIREBASE_DB_URL berilmagan — faqat xotirada ishlaydi.")
            self._connected = False
            return False

        raw = self._req("GET", "")
        root = _as_dict(raw)

        with self._lock:
            merged_settings = default_settings()
            stored_settings = _as_dict(root.get("settings"))
            for k, v in stored_settings.items():
                if k in merged_settings and v is not None:
                    # Agar Env Var yangi berilgan bo'lsa va bazadagi bo'sh bo'lsa, env ustun turadi
                    if k in {"zapier_webhook_url", "ig_access_token", "openrouter_api_key", "public_base_url"}:
                        merged_settings[k] = str(v) if str(v).strip() else merged_settings[k]
                    else:
                        merged_settings[k] = v
            # Env var explicitly non-empty overrides blank or outdated env-level identity
            if PUBLIC_BASE_URL:
                merged_settings["public_base_url"] = PUBLIC_BASE_URL
            if IG_USER_ID:
                merged_settings["ig_user_id"] = IG_USER_ID
            if IG_USERNAME:
                merged_settings["ig_username"] = IG_USERNAME
            if ZAPIER_WEBHOOK_URL and not stored_settings.get("zapier_webhook_url"):
                merged_settings["zapier_webhook_url"] = ZAPIER_WEBHOOK_URL
            if IG_ACCESS_TOKEN and not stored_settings.get("ig_access_token"):
                merged_settings["ig_access_token"] = IG_ACCESS_TOKEN
            if OPENROUTER_API_KEY and not stored_settings.get("openrouter_api_key"):
                merged_settings["openrouter_api_key"] = OPENROUTER_API_KEY

            if int(merged_settings.get("next_post_at") or 0) <= 0:
                merged_settings["next_post_at"] = self._calc_next_post_ts(merged_settings)

            # Og'ir HDR qayta kodlash Render Free CPU da timeout bergani uchun original HD ga o'tkazamiz
            if merged_settings.get("hdr_mode") in {"hdr_boost", "hdr_cinema"}:
                merged_settings["hdr_mode"] = "original"
                merged_settings["target_fps"] = 30
                merged_settings["smart_vertical_frame"] = False

            self._settings = merged_settings

            packs = default_hashtag_packs()
            stored_packs = _as_dict(root.get("hashtag_packs"))
            for name, tags in stored_packs.items():
                if isinstance(tags, list):
                    packs[name] = [str(t) for t in tags if str(t).strip()]
            self._hashtag_packs = packs

            hooks = default_hooks()
            stored_hooks = _as_dict(root.get("hooks"))
            for name, lines in stored_hooks.items():
                if isinstance(lines, list) and lines:
                    hooks[name] = [str(x) for x in lines if str(x).strip()]
            self._hooks = hooks

            rules = default_autoreply_rules()
            stored_rules = _as_dict(root.get("autoreply_rules"))
            if isinstance(stored_rules.get("keywords"), dict):
                rules["keywords"] = {str(k).lower(): str(v) for k, v in stored_rules["keywords"].items()}
            if isinstance(stored_rules.get("defaults"), list) and stored_rules["defaults"]:
                rules["defaults"] = [str(x) for x in stored_rules["defaults"] if str(x).strip()]
            self._autoreply_rules = rules

            recovered_patches: dict[str, dict[str, Any]] = {}
            self._queue = {}
            for qid, qval in _as_dict(root.get("queue")).items():
                if isinstance(qval, dict):
                    item = self._normalize_queue_item(qid, qval)
                    # Qayta ishga tushganda 'publishing' da uzilib qolganlarni tiklaymiz
                    if item["status"] == "publishing":
                        if int(item.get("attempts") or 0) >= 3:
                            item["status"] = "failed"
                            if not item.get("last_error"):
                                item["last_error"] = "Oldingi urinishda server uzilib qoldi (RAM/Timeout)."
                        else:
                            item["status"] = "pending"
                        recovered_patches[qid] = {
                            "status": item["status"],
                            "last_error": item["last_error"],
                        }
                    self._queue[qid] = item

            self._history = {}
            for hid, hval in _as_dict(root.get("history")).items():
                if isinstance(hval, dict):
                    self._history[hid] = hval

            self._replied_comments = {
                str(k): int(v) for k, v in _as_dict(root.get("replied_comments")).items()
            }
            self._ig_cache = _as_dict(root.get("ig_cache"))

            stats = _default_stats()
            stats.update(_as_dict(root.get("stats")))
            self._stats = stats

            self._admin_states = {
                str(k): v for k, v in _as_dict(root.get("admin_states")).items() if isinstance(v, dict)
            }
            self._pending_drafts = {
                str(k): v for k, v in _as_dict(root.get("pending_drafts")).items() if isinstance(v, dict)
            }

        for r_qid, r_patch in recovered_patches.items():
            self._safe_write("PATCH", f"queue/{r_qid}", r_patch)

        # Yangi/to'ldirilgan defaultlarni Firebase'ga sinxronlaymiz
        self._safe_write("PUT", "settings", self._settings)
        if not stored_packs:
            self._safe_write("PUT", "hashtag_packs", self._hashtag_packs)
        if not stored_hooks:
            self._safe_write("PUT", "hooks", self._hooks)
        if not stored_rules:
            self._safe_write("PUT", "autoreply_rules", self._autoreply_rules)
        if not root.get("stats"):
            self._safe_write("PUT", "stats", self._stats)

        self._connected = True
        log.info(
            "Firebase RTDB ulandi | Navbat: %d | Tarix: %d | Avtopost: %s",
            len(self._queue),
            len(self._history),
            self._settings.get("autopost_enabled"),
        )
        return True

    @property
    def is_connected(self) -> bool:
        return self._connected

    @property
    def last_error(self) -> str:
        return self._last_error

    @staticmethod
    def _normalize_queue_item(qid: str, raw: dict[str, Any]) -> dict[str, Any]:
        now = int(time.time())
        return {
            "id": str(raw.get("id") or qid),
            "source_type": str(raw.get("source_type") or "direct_url"),
            "source_ref": str(raw.get("source_ref") or ""),
            "title": str(raw.get("title") or "Video")[:120],
            "caption_mode": str(raw.get("caption_mode") or "inherit"),
            "custom_caption": str(raw.get("custom_caption") or ""),
            "custom_hashtags": str(raw.get("custom_hashtags") or ""),
            "niche": str(raw.get("niche") or "inherit"),
            "hdr_mode": str(raw.get("hdr_mode") or "inherit"),
            "priority": int(raw.get("priority") or 0),
            "status": str(raw.get("status") or "pending"),
            "attempts": int(raw.get("attempts") or 0),
            "last_error": str(raw.get("last_error") or ""),
            "created_at": int(raw.get("created_at") or now),
            "updated_at": int(raw.get("updated_at") or now),
        }

    # --- Settings ---

    def get_settings(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._settings)

    def update_settings(self, **kwargs: Any) -> dict[str, Any]:
        with self._lock:
            self._settings.update(kwargs)
            snapshot = dict(self._settings)
        self._safe_write("PATCH", "settings", kwargs)
        return snapshot

    # --- Schedule helpers ---

    def _calc_next_post_ts(self, settings: dict[str, Any], from_ts: int | None = None) -> int:
        tz = get_tz(str(settings.get("timezone") or DEFAULT_TIMEZONE))
        base_ts = int(from_ts or time.time())
        now_dt = datetime.fromtimestamp(base_ts, tz=tz)

        start_h = max(0, min(23, int(settings.get("active_start_hour") or 0)))
        end_h = max(1, min(24, int(settings.get("active_end_hour") or 24)))
        if end_h <= start_h:
            start_h, end_h = 0, 24

        mode = str(settings.get("schedule_mode") or "interval")
        if mode == "fixed_times":
            times = settings.get("fixed_times") or ["09:00", "12:00", "15:00", "18:00", "21:00"]
            parsed: list[tuple[int, int]] = []
            for t in times:
                try:
                    hh, mm = str(t).strip().split(":")
                    h_i, m_i = int(hh), int(mm)
                    if 0 <= h_i <= 23 and 0 <= m_i <= 59:
                        parsed.append((h_i, m_i))
                except Exception:
                    continue
            if not parsed:
                parsed = [(9, 0), (12, 0), (15, 0), (18, 0), (21, 0)]
            parsed = sorted(set(parsed))
            for day_offset in (0, 1):
                day = now_dt.date() + timedelta(days=day_offset)
                for h_i, m_i in parsed:
                    cand = datetime(day.year, day.month, day.day, h_i, m_i, 0, tzinfo=tz)
                    if cand > now_dt and start_h <= h_i < end_h:
                        return int(cand.timestamp())

        interval_min = max(5, int(settings.get("interval_minutes") or 60))
        cand = now_dt + timedelta(minutes=interval_min)
        if not (start_h <= cand.hour < end_h):
            if cand.hour >= end_h:
                next_day = cand.date() + timedelta(days=1)
                cand = datetime(next_day.year, next_day.month, next_day.day, start_h, 0, 0, tzinfo=tz)
            else:
                cand = datetime(cand.year, cand.month, cand.day, start_h, 0, 0, tzinfo=tz)
        return int(cand.timestamp())

    def recalculate_next_post(self, from_ts: int | None = None) -> int:
        with self._lock:
            nxt = self._calc_next_post_ts(self._settings, from_ts=from_ts)
            self._settings["next_post_at"] = nxt
        self._safe_write("PATCH", "settings", {"next_post_at": nxt})
        return nxt

    def reset_today_if_needed(self) -> dict[str, Any]:
        with self._lock:
            tz = get_tz(str(self._settings.get("timezone") or DEFAULT_TIMEZONE))
            today = datetime.now(tz).strftime("%Y-%m-%d")
            if self._stats.get("today_date") != today:
                self._stats["today_date"] = today
                self._stats["today_posted"] = 0
                patch = {"today_date": today, "today_posted": 0}
                self._safe_write("PATCH", "stats", patch)
            return dict(self._stats)

    # --- Queue ---

    def add_queue_item(
        self,
        source_type: str,
        source_ref: str,
        title: str = "Video",
        caption_mode: str = "inherit",
        custom_caption: str = "",
        custom_hashtags: str = "",
        niche: str = "inherit",
        hdr_mode: str = "inherit",
        priority: int = 0,
    ) -> dict[str, Any]:
        now = int(time.time())
        qid = f"q_{now}_{secrets.token_hex(3)}"
        item = self._normalize_queue_item(
            qid,
            {
                "id": qid,
                "source_type": source_type,
                "source_ref": source_ref,
                "title": title,
                "caption_mode": caption_mode,
                "custom_caption": custom_caption,
                "custom_hashtags": custom_hashtags,
                "niche": niche,
                "hdr_mode": hdr_mode,
                "priority": priority,
                "status": "pending",
                "attempts": 0,
                "last_error": "",
                "created_at": now,
                "updated_at": now,
            },
        )
        with self._lock:
            self._queue[qid] = item
        self._safe_write("PUT", f"queue/{qid}", item)
        return dict(item)

    def get_queue(self, include_failed: bool = True) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._queue.values())
        if not include_failed:
            items = [x for x in items if x.get("status") == "pending"]
        items.sort(key=lambda x: (-int(x.get("priority") or 0), int(x.get("created_at") or 0)))
        return [dict(x) for x in items]

    def get_queue_item(self, qid: str) -> dict[str, Any] | None:
        with self._lock:
            item = self._queue.get(qid)
            return dict(item) if item else None

    def update_queue_item(self, qid: str, **kwargs: Any) -> dict[str, Any] | None:
        kwargs["updated_at"] = int(time.time())
        with self._lock:
            if qid not in self._queue:
                return None
            self._queue[qid].update(kwargs)
            item = dict(self._queue[qid])
        self._safe_write("PATCH", f"queue/{qid}", kwargs)
        return item

    def move_queue_item_top(self, qid: str) -> dict[str, Any] | None:
        with self._lock:
            if qid not in self._queue:
                return None
            max_p = max((int(x.get("priority") or 0) for x in self._queue.values()), default=0)
            new_p = max_p + 1
            self._queue[qid]["priority"] = new_p
            self._queue[qid]["status"] = "pending"
            self._queue[qid]["updated_at"] = int(time.time())
            item = dict(self._queue[qid])
        self._safe_write(
            "PATCH",
            f"queue/{qid}",
            {"priority": new_p, "status": "pending", "updated_at": item["updated_at"]},
        )
        return item

    def delete_queue_item(self, qid: str) -> bool:
        with self._lock:
            existed = qid in self._queue
            self._queue.pop(qid, None)
        if existed:
            self._safe_write("DELETE", f"queue/{qid}", None)
        return existed

    def clear_queue(self) -> int:
        with self._lock:
            count = len(self._queue)
            self._queue.clear()
        self._safe_write("DELETE", "queue", None)
        return count

    def next_pending_item(self) -> dict[str, Any] | None:
        items = self.get_queue(include_failed=False)
        return items[0] if items else None

    # --- Hashtags & Hooks ---

    def get_hashtag_packs(self) -> dict[str, list[str]]:
        with self._lock:
            return {k: list(v) for k, v in self._hashtag_packs.items()}

    def set_hashtag_pack(self, name: str, tags: list[str]) -> list[str]:
        clean = []
        seen = set()
        for t in tags:
            t = t.strip()
            if not t:
                continue
            if not t.startswith("#"):
                t = f"#{t}"
            low = t.lower()
            if low not in seen:
                seen.add(low)
                clean.append(t)
        with self._lock:
            self._hashtag_packs[name] = clean
        self._safe_write("PUT", f"hashtag_packs/{name}", clean)
        return clean

    def get_hooks(self) -> dict[str, list[str]]:
        with self._lock:
            return {k: list(v) for k, v in self._hooks.items()}

    def add_hook(self, category: str, text: str) -> list[str]:
        text = text.strip()
        with self._lock:
            lst = list(self._hooks.get(category) or [])
            if text and text not in lst:
                lst.append(text)
            self._hooks[category] = lst
        self._safe_write("PUT", f"hooks/{category}", lst)
        return lst

    def remove_hook(self, category: str, index: int) -> bool:
        with self._lock:
            lst = list(self._hooks.get(category) or [])
            if not (0 <= index < len(lst)):
                return False
            lst.pop(index)
            self._hooks[category] = lst
        self._safe_write("PUT", f"hooks/{category}", lst)
        return True

    # --- Auto-reply rules & replied tracking ---

    def get_autoreply_rules(self) -> dict[str, Any]:
        with self._lock:
            return {
                "keywords": dict(self._autoreply_rules.get("keywords") or {}),
                "defaults": list(self._autoreply_rules.get("defaults") or []),
            }

    def set_keyword_reply(self, keyword: str, reply_text: str) -> None:
        kw = keyword.strip().lower()
        with self._lock:
            kws = dict(self._autoreply_rules.get("keywords") or {})
            kws[kw] = reply_text.strip()
            self._autoreply_rules["keywords"] = kws
        self._safe_write("PUT", "autoreply_rules/keywords", kws)

    def delete_keyword_reply(self, keyword: str) -> bool:
        kw = keyword.strip().lower()
        with self._lock:
            kws = dict(self._autoreply_rules.get("keywords") or {})
            if kw not in kws:
                return False
            kws.pop(kw)
            self._autoreply_rules["keywords"] = kws
        self._safe_write("PUT", "autoreply_rules/keywords", kws)
        return True

    def is_comment_replied(self, comment_id: str) -> bool:
        with self._lock:
            return str(comment_id) in self._replied_comments

    def mark_comment_replied(self, comment_id: str) -> None:
        cid = str(comment_id)
        now = int(time.time())
        trimmed = False
        with self._lock:
            self._replied_comments[cid] = now
            if len(self._replied_comments) > 500:
                sorted_ids = sorted(self._replied_comments.items(), key=lambda kv: kv[1])
                for old_id, _ in sorted_ids[: len(self._replied_comments) - 500]:
                    self._replied_comments.pop(old_id, None)
                trimmed = True
        if trimmed:
            self._safe_write("PUT", "replied_comments", self._replied_comments)
        else:
            self._safe_write("PUT", f"replied_comments/{cid}", now)

    # --- History & Stats ---

    def record_post_result(
        self,
        ok: bool,
        title: str,
        source_type: str,
        caption: str = "",
        permalink: str = "",
        post_id: str = "",
        error: str = "",
        used_hashtags: list[str] | None = None,
    ) -> dict[str, Any]:
        now = int(time.time())
        hid = f"h_{now}_{secrets.token_hex(2)}"
        entry = {
            "id": hid,
            "ok": bool(ok),
            "title": str(title)[:120],
            "source_type": source_type,
            "caption": str(caption)[:300],
            "permalink": str(permalink),
            "post_id": str(post_id),
            "error": str(error)[:400],
            "created_at": now,
        }
        self.reset_today_if_needed()
        trimmed = False
        with self._lock:
            self._history[hid] = entry
            if len(self._history) > 100:
                sorted_h = sorted(self._history.items(), key=lambda kv: int(kv[1].get("created_at") or 0))
                for old_id, _ in sorted_h[: len(self._history) - 100]:
                    self._history.pop(old_id, None)
                trimmed = True
            if ok:
                self._stats["total_posted"] = int(self._stats.get("total_posted") or 0) + 1
                self._stats["today_posted"] = int(self._stats.get("today_posted") or 0) + 1
                if used_hashtags is not None:
                    self._stats["last_hashtags"] = list(used_hashtags)
                self._settings["last_post_at"] = now
            else:
                self._stats["total_failed"] = int(self._stats.get("total_failed") or 0) + 1

        if trimmed:
            self._safe_write("PUT", "history", self._history)
        else:
            self._safe_write("PUT", f"history/{hid}", entry)
        self._safe_write("PUT", "stats", self._stats)
        if ok:
            self._safe_write("PATCH", "settings", {"last_post_at": now})
        return entry

    def increment_replies(self, count: int = 1) -> int:
        with self._lock:
            self._stats["total_replies"] = int(self._stats.get("total_replies") or 0) + count
            val = self._stats["total_replies"]
        self._safe_write("PATCH", "stats", {"total_replies": val})
        return val

    def get_history(self, limit: int = 15) -> list[dict[str, Any]]:
        with self._lock:
            items = list(self._history.values())
        items.sort(key=lambda x: -int(x.get("created_at") or 0))
        return [dict(x) for x in items[:limit]]

    def get_stats(self) -> dict[str, Any]:
        self.reset_today_if_needed()
        with self._lock:
            return dict(self._stats)

    # --- Instagram cache ---

    def update_ig_cache(self, data: dict[str, Any]) -> dict[str, Any]:
        data = dict(data)
        data["updated_at"] = int(time.time())
        with self._lock:
            self._ig_cache.update(data)
            snap = dict(self._ig_cache)
        self._safe_write("PATCH", "ig_cache", data)
        return snap

    def get_ig_cache(self) -> dict[str, Any]:
        with self._lock:
            return dict(self._ig_cache)

    # --- Admin interactive state ---

    def set_admin_state(self, admin_id: int, state: dict[str, Any] | None) -> None:
        key = str(admin_id)
        with self._lock:
            if state is None:
                self._admin_states.pop(key, None)
            else:
                self._admin_states[key] = dict(state)
        if state is None:
            self._safe_write("DELETE", f"admin_states/{key}", None)
        else:
            self._safe_write("PUT", f"admin_states/{key}", state)

    def get_admin_state(self, admin_id: int) -> dict[str, Any] | None:
        with self._lock:
            st = self._admin_states.get(str(admin_id))
            return dict(st) if st else None

    # --- Multi-draft intake store ---

    def save_pending_draft(self, draft: dict[str, Any]) -> str:
        did = f"d_{secrets.token_hex(4)}"
        rec = dict(draft)
        rec["saved_at"] = int(time.time())
        trimmed = False
        with self._lock:
            self._pending_drafts[did] = rec
            if len(self._pending_drafts) > 25:
                oldest = sorted(
                    self._pending_drafts.items(),
                    key=lambda kv: int(kv[1].get("saved_at") or 0),
                )
                for old_id, _ in oldest[: len(self._pending_drafts) - 25]:
                    self._pending_drafts.pop(old_id, None)
                trimmed = True
        if trimmed:
            self._safe_write("PUT", "pending_drafts", self._pending_drafts)
        else:
            self._safe_write("PUT", f"pending_drafts/{did}", rec)
        return did

    def get_pending_draft(self, draft_id: str) -> dict[str, Any] | None:
        with self._lock:
            d = self._pending_drafts.get(str(draft_id))
            return dict(d) if d else None

    def pop_pending_draft(self, draft_id: str) -> dict[str, Any] | None:
        key = str(draft_id)
        with self._lock:
            d = self._pending_drafts.pop(key, None)
        if d is not None:
            self._safe_write("DELETE", f"pending_drafts/{key}", None)
        return dict(d) if d else None
