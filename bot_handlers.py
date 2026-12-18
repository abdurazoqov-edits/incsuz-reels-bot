# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""To'liq Telegram Admin Panel (@Yumshoq_h_bot) — barcha boshqaruv tugmalari."""
from __future__ import annotations

import html
import logging
import threading
import time
from datetime import datetime
from typing import Any

import telebot
from telebot import types

from config import ADMIN_IDS, BOT_USERNAME, DEFAULT_TIMEZONE, MAX_VIDEO_MB_TELEGRAM, get_tz
from content_engine import build_post_caption
from firebase_db import FirebaseDB
from instagram_client import InstagramClient
from scheduler_worker import ReelsAutomationEngine
from video_processor import TempMediaRegistry, classify_url, extract_video_url

log = logging.getLogger("incsuz_reels.bot")

PAGE_SIZE = 5


def _esc(val: Any) -> str:
    return html.escape(str(val or ""), quote=False)


def _fmt_ts(ts: int, tz_name: str = DEFAULT_TIMEZONE) -> str:
    if not ts:
        return "—"
    dt = datetime.fromtimestamp(int(ts), tz=get_tz(tz_name))
    return dt.strftime("%d.%m %H:%M")


def _mask_secret(val: str) -> str:
    s = (val or "").strip()
    if not s:
        return "❌ Kiritilmagan"
    if len(s) <= 12:
        return "✅ Kiritilgan"
    return f"✅ {s[:8]}…{s[-4:]}"


def _mode_label(mode: str) -> str:
    return {
        "auto": "🤖 Avto (Hook + Rek #hashtag)",
        "manual_plus_auto": "✍️ Izoh + Avto #hashtag",
        "manual_only": "📝 Faqat qo'lda izoh",
        "empty": "🚫 Bo'sh (Tashlab ketish)",
        "inherit": "⚙️ Umumiy sozlama",
    }.get(mode, mode)


def _hdr_label(mode: str) -> str:
    return {
        "hdr_boost": "✨ HDR Boost (1080p Vivid)",
        "hdr_cinema": "🎬 HDR Cinema (Kinematografik)",
        "original": "⚡ Original (Tezkor)",
        "inherit": "⚙️ Umumiy sozlama",
    }.get(mode, mode)


def _niche_label(niche: str) -> str:
    return {
        "mixed": "🎭 Aralash (Romantik + Rek)",
        "romantic": "❤️ Romantik",
        "viral": "🔥 Viral / Rek",
        "motivation": "💡 Hayotiy / Motivatsiya",
        "custom": "⭐ Maxsus to'plam",
        "inherit": "⚙️ Umumiy",
    }.get(niche, niche)


def _source_badge(src_type: str) -> str:
    return {
        "telegram_file": "📹 TG Video",
        "tiktok_url": "🎵 TikTok",
        "instagram_url": "📸 Instagram",
        "direct_url": "🔗 Link",
    }.get(src_type, "🎬 Video")


def register_handlers(
    bot: telebot.TeleBot,
    db: FirebaseDB,
    registry: TempMediaRegistry,
    ig: InstagramClient,
    engine: ReelsAutomationEngine,
) -> None:
    def is_admin(uid: int | None) -> bool:
        return uid is not None and int(uid) in ADMIN_IDS

    def _safe_edit(chat_id: int, msg_id: int, text: str, markup: types.InlineKeyboardMarkup) -> None:
        try:
            bot.edit_message_text(
                text,
                chat_id=chat_id,
                message_id=msg_id,
                parse_mode="HTML",
                reply_markup=markup,
                disable_web_page_preview=True,
            )
        except Exception as e:
            if "message is not modified" not in str(e).lower():
                bot.send_message(
                    chat_id,
                    text,
                    parse_mode="HTML",
                    reply_markup=markup,
                    disable_web_page_preview=True,
                )

    def _reply_kb_main() -> types.ReplyKeyboardMarkup:
        kb = types.ReplyKeyboardMarkup(resize_keyboard=True)
        kb.row("🎛 Boshqaruv paneli", "📋 Navbat")
        kb.row("🚀 Navbatdagini joylash", "📊 Statistika")
        return kb

    # ------------------------------------------------------------------
    # Screen Builders
    # ------------------------------------------------------------------

    def render_home() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        stats = db.get_stats()
        queue = db.get_queue()
        pending_n = sum(1 for x in queue if x.get("status") == "pending")
        failed_n = sum(1 for x in queue if x.get("status") == "failed")
        tz = str(s.get("timezone") or DEFAULT_TIMEZONE)

        conn_map = {
            "meta_api": "✅ Meta Graph API",
            "zapier_webhook": "✅ Zapier Webhook Bridge",
            "unconfigured": "⚠️ Ulanmagan (Sozlamalarda kiriting)",
        }
        conn_str = conn_map.get(ig.connection_mode(), "⚠️ Ulanmagan")

        sched_desc = (
            f"Har {s.get('interval_minutes')} daqiqada"
            if s.get("schedule_mode") == "interval"
            else f"Aniq soatlar: {', '.join(s.get('fixed_times') or [])}"
        )
        next_str = _fmt_ts(int(s.get("next_post_at") or 0), tz) if s.get("autopost_enabled") else "To'xtatilgan"

        text = (
            f"🎬 <b>@{_esc(s.get('ig_username') or 'incsuz')} — Reels Avto-Panel</b>\n\n"
            f"🔌 <b>Instagram:</b> {conn_str}\n"
            f"🤖 <b>Avto-post:</b> {'✅ Yoqilgan' if s.get('autopost_enabled') else '⏸ To‘xtatilgan'}\n"
            f"⏰ <b>Jadval:</b> {_esc(sched_desc)}\n"
            f"⏭ <b>Keyingi post:</b> {_esc(next_str)} ({_esc(tz)})\n"
            f"📋 <b>Navbat:</b> {pending_n} ta kutilmoqda"
            + (f" ({failed_n} ta xato)" if failed_n else "")
            + "\n"
            f"✨ <b>Sifat:</b> {_esc(_hdr_label(str(s.get('hdr_mode'))))}\n"
            f"#️⃣ <b>Izoh rejimi:</b> {_esc(_mode_label(str(s.get('caption_mode'))))}\n"
            f"💬 <b>Avto-javob:</b> {'✅ Yoqilgan' if s.get('autoreply_enabled') else '⏸ O‘chirilgan'}\n"
            f"📊 <b>Bugun / Jami:</b> {stats.get('today_posted', 0)}/{s.get('daily_limit', 24)} | Jami: {stats.get('total_posted', 0)}\n\n"
            "📥 <i>Video fayl, TikTok yoki Instagram havolasini to'g'ridan-to'g'ri chatga yuboring!</i>"
        )

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(f"📋 Navbat ({len(queue)})", callback_data="m:queue:0"),
            types.InlineKeyboardButton("🚀 Navbatdagini joylash", callback_data="q:postnext"),
        )
        kb.add(
            types.InlineKeyboardButton("⏰ Jadval va Vaqt", callback_data="m:sched"),
            types.InlineKeyboardButton("#️⃣ Hashtag va Izoh", callback_data="m:tags"),
        )
        kb.add(
            types.InlineKeyboardButton("🎬 HDR va Sifat", callback_data="m:hdr"),
            types.InlineKeyboardButton("💬 Avto-Javob", callback_data="m:reply"),
        )
        kb.add(
            types.InlineKeyboardButton("📊 Statistika va Tarix", callback_data="m:stats"),
            types.InlineKeyboardButton("⚙️ Tizim va Ulanish", callback_data="m:sys"),
        )
        kb.add(
            types.InlineKeyboardButton("🔄 Yangilash", callback_data="m:home"),
            types.InlineKeyboardButton("❓ Qo'llanma", callback_data="m:help"),
        )
        return text, kb

    def render_queue(page: int = 0) -> tuple[str, types.InlineKeyboardMarkup]:
        queue = db.get_queue()
        total = len(queue)
        max_page = max(0, (total - 1) // PAGE_SIZE)
        page = max(0, min(page, max_page))
        chunk = queue[page * PAGE_SIZE : (page + 1) * PAGE_SIZE]

        if not queue:
            text = (
                "📋 <b>Video Navbati Bo'sh</b>\n\n"
                "Navbatga qo'shish uchun menga:\n"
                "• Telegram video fayl yuboring (yoki uzating)\n"
                "• TikTok / Instagram Reels havola tashlang"
            )
        else:
            lines = [f"📋 <b>Video Navbati</b> ({total} ta, sahifa {page + 1}/{max_page + 1})\n"]
            for idx, item in enumerate(chunk, start=page * PAGE_SIZE + 1):
                st_icon = "⏳" if item["status"] == "pending" else ("🔄" if item["status"] == "publishing" else "⚠️")
                badge = _source_badge(item["source_type"])
                lines.append(
                    f"{idx}. {st_icon} <b>{_esc(item['title'][:45])}</b> [{badge}]\n"
                    f"   <i>Izoh: {_esc(_mode_label(item['caption_mode']))}</i>"
                )
            text = "\n".join(lines)

        kb = types.InlineKeyboardMarkup(row_width=2)
        for item in chunk:
            kb.add(
                types.InlineKeyboardButton(
                    f"🎬 {item['title'][:28]} ({item['status']})",
                    callback_data=f"q:v:{item['id']}",
                )
            )
        nav = []
        if page > 0:
            nav.append(types.InlineKeyboardButton("⬅️ Oldingi", callback_data=f"m:queue:{page - 1}"))
        if page < max_page:
            nav.append(types.InlineKeyboardButton("Keyingi ➡️", callback_data=f"m:queue:{page + 1}"))
        if nav:
            kb.row(*nav)
        if queue:
            kb.add(
                types.InlineKeyboardButton("🚀 Birinchisini joylash", callback_data="q:postnext"),
                types.InlineKeyboardButton("🗑 Hammasini tozalash", callback_data="q:clr"),
            )
        kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
        return text, kb

    def render_queue_item(qid: str) -> tuple[str, types.InlineKeyboardMarkup]:
        item = db.get_queue_item(qid)
        if not item:
            return render_queue(0)
        tz = str(db.get_settings().get("timezone") or DEFAULT_TIMEZONE)
        err_line = f"\n⚠️ <b>Oxirgi xato:</b> <code>{_esc(item['last_error'])}</code>" if item.get("last_error") else ""
        cap_preview = _esc(item.get("custom_caption") or "—")
        tag_preview = _esc(item.get("custom_hashtags") or "—")

        text = (
            f"🎬 <b>Navbatdagi Video</b>\n\n"
            f"📌 <b>Nomi:</b> {_esc(item['title'])}\n"
            f"📡 <b>Manba:</b> {_source_badge(item['source_type'])}\n"
            f"🔖 <b>Holat:</b> {_esc(item['status'])} (urinishlar: {item['attempts']})\n"
            f"🕒 <b>Qo'shilgan:</b> {_fmt_ts(item['created_at'], tz)}\n"
            f"#️⃣ <b>Izoh rejimi:</b> {_esc(_mode_label(item['caption_mode']))}\n"
            f"✍️ <b>Qo'lda izoh:</b> {cap_preview}\n"
            f"🏷 <b>Maxsus #tag:</b> {tag_preview}\n"
            f"✨ <b>HDR rejimi:</b> {_esc(_hdr_label(item['hdr_mode']))}"
            f"{err_line}"
        )

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🚀 Hozir joylash", callback_data=f"q:p:{qid}"),
            types.InlineKeyboardButton("⬆️ 1-o'ringa chiqarish", callback_data=f"q:top:{qid}"),
        )
        kb.add(
            types.InlineKeyboardButton("🔄 Izoh rejimini almashtirish", callback_data=f"q:mode:{qid}"),
            types.InlineKeyboardButton("✨ HDR almashtirish", callback_data=f"q:hdr:{qid}"),
        )
        kb.add(
            types.InlineKeyboardButton("✏️ Izoh yozish", callback_data=f"q:ec:{qid}"),
            types.InlineKeyboardButton("🏷 Hashtag qo'shish", callback_data=f"q:et:{qid}"),
        )
        kb.add(
            types.InlineKeyboardButton("⏭ Tashlab ketish (O'chirish)", callback_data=f"q:del:{qid}"),
            types.InlineKeyboardButton("🔙 Navbatga", callback_data="m:queue:0"),
        )
        return text, kb

    def render_schedule() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        tz = str(s.get("timezone") or DEFAULT_TIMEZONE)
        mode = str(s.get("schedule_mode") or "interval")
        text = (
            "⏰ <b>Jadval va Vaqt Sozlamalari</b>\n\n"
            f"• <b>Avto-post:</b> {'✅ Yoqilgan' if s.get('autopost_enabled') else '⏸ To‘xtatilgan'}\n"
            f"• <b>Rejim:</b> {'⏱ Oraliq (Interval)' if mode == 'interval' else '🕒 Aniq soatlar'}\n"
            f"• <b>Oraliq:</b> {s.get('interval_minutes')} daqiqa\n"
            f"• <b>Aniq soatlar:</b> {', '.join(s.get('fixed_times') or [])}\n"
            f"• <b>Faol soatlar:</b> {int(s.get('active_start_hour', 0)):02d}:00 — {int(s.get('active_end_hour', 24)):02d}:00 ({_esc(tz)})\n"
            f"• <b>Kunlik limit:</b> {s.get('daily_limit')} ta/kun\n"
            f"• <b>Keyingi reja:</b> {_fmt_ts(int(s.get('next_post_at') or 0), tz)}"
        )

        kb = types.InlineKeyboardMarkup(row_width=3)
        kb.add(
            types.InlineKeyboardButton(
                "⏸ To'xtatish" if s.get("autopost_enabled") else "▶️ Yoqish",
                callback_data="s:tog",
            ),
            types.InlineKeyboardButton(
                "🔄 Aniq soatlarga" if mode == "interval" else "🔄 Oraliqqa o'tish",
                callback_data="s:mode",
            ),
        )
        kb.add(
            types.InlineKeyboardButton("15 daq", callback_data="s:int:15"),
            types.InlineKeyboardButton("30 daq", callback_data="s:int:30"),
            types.InlineKeyboardButton("1 soat", callback_data="s:int:60"),
        )
        kb.add(
            types.InlineKeyboardButton("2 soat", callback_data="s:int:120"),
            types.InlineKeyboardButton("3 soat", callback_data="s:int:180"),
            types.InlineKeyboardButton("6 soat", callback_data="s:int:360"),
        )
        kb.add(
            types.InlineKeyboardButton("✏️ Boshqa daqiqa", callback_data="s:intask"),
            types.InlineKeyboardButton("🕒 Aniq soatlar kiritish", callback_data="s:ftask"),
        )
        kb.add(
            types.InlineKeyboardButton("🌙 24/7", callback_data="s:ah:0:24"),
            types.InlineKeyboardButton("☀️ 07–23", callback_data="s:ah:7:23"),
            types.InlineKeyboardButton("🌤 09–22", callback_data="s:ah:9:22"),
        )
        kb.add(
            types.InlineKeyboardButton("✏️ Faol soat", callback_data="s:ahask"),
            types.InlineKeyboardButton("Limit: 24", callback_data="s:lim:24"),
            types.InlineKeyboardButton("Limit: 50", callback_data="s:lim:50"),
        )
        kb.add(
            types.InlineKeyboardButton("🔄 Vaqtni hozirdan hisoblash", callback_data="s:recalc"),
            types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"),
        )
        return text, kb

    def render_tags() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        packs = db.get_hashtag_packs()
        hooks = db.get_hooks()
        total_tags = sum(len(v) for v in packs.values())
        total_hooks = sum(len(v) for v in hooks.values())

        text = (
            "#️⃣ <b>Hashtag va Izoh Sozlamalari</b>\n\n"
            f"• <b>Umumiy rejim:</b> {_esc(_mode_label(str(s.get('caption_mode'))))}\n"
            f"• <b>Mavzu (Niche):</b> {_esc(_niche_label(str(s.get('active_niche'))))}\n"
            f"• <b>Hashtaglar soni:</b> {s.get('hashtag_count')} ta (har postda almashadi)\n"
            f"• <b>AI Sarlavha:</b> {'✅ Yoqilgan' if s.get('ai_captions_enabled') else '⏸ O‘chirilgan'}\n"
            f"• <b>Bazadagi jami:</b> {total_tags} ta hashtag | {total_hooks} ta hook sarlavha"
        )

        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🤖 Avto Rek", callback_data="t:cm:auto"),
            types.InlineKeyboardButton("✍️ Izoh + Rek", callback_data="t:cm:manual_plus_auto"),
            types.InlineKeyboardButton("📝 Faqat izoh", callback_data="t:cm:manual_only"),
            types.InlineKeyboardButton("🚫 Bo'sh (Tashlab ketish)", callback_data="t:cm:empty"),
        )
        kb.add(
            types.InlineKeyboardButton("🎭 Aralash", callback_data="t:nc:mixed"),
            types.InlineKeyboardButton("❤️ Romantik", callback_data="t:nc:romantic"),
            types.InlineKeyboardButton("🔥 Viral", callback_data="t:nc:viral"),
            types.InlineKeyboardButton("💡 Motivatsiya", callback_data="t:nc:motivation"),
        )
        kb.add(
            types.InlineKeyboardButton("5 ta #", callback_data="t:cnt:5"),
            types.InlineKeyboardButton("8 ta #", callback_data="t:cnt:8"),
            types.InlineKeyboardButton("12 ta #", callback_data="t:cnt:12"),
            types.InlineKeyboardButton("15 ta #", callback_data="t:cnt:15"),
        )
        kb.add(
            types.InlineKeyboardButton("⭐ Maxsus # tahrirlash", callback_data="t:pack:custom"),
            types.InlineKeyboardButton("🔥 Rek # to'plami", callback_data="t:pack:uzbek_rek"),
        )
        kb.add(
            types.InlineKeyboardButton("💬 Sarlavha (Hook)lar", callback_data="t:hooks"),
            types.InlineKeyboardButton(
                f"🧠 AI Sarlavha: {'ON' if s.get('ai_captions_enabled') else 'OFF'}",
                callback_data="t:ai",
            ),
        )
        kb.add(
            types.InlineKeyboardButton("🎲 Namuna ko'rish", callback_data="t:prev"),
            types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"),
        )
        return text, kb

    def render_hdr() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        text = (
            "🎬 <b>HDR va Video Sifati</b>\n\n"
            f"• <b>Sifat rejimi:</b> {_esc(_hdr_label(str(s.get('hdr_mode'))))}\n"
            f"• <b>9:16 Blur Ramka:</b> {'✅ Yoqilgan' if s.get('smart_vertical_frame') else '⏸ O‘chirilgan'}\n"
            f"• <b>Kadr tezligi:</b> {s.get('target_fps')} FPS\n\n"
            "<i>HDR Boost — rang, kontrast va tiniqlikni kuchaytirib 1080x1920 MP4 (AAC 192kbps) holatda tayyorlaydi.</i>"
        )
        kb = types.InlineKeyboardMarkup(row_width=1)
        kb.add(
            types.InlineKeyboardButton("✨ HDR Boost (1080p Vivid)", callback_data="h:mode:hdr_boost"),
            types.InlineKeyboardButton("🎬 HDR Cinema (Kinematografik)", callback_data="h:mode:hdr_cinema"),
            types.InlineKeyboardButton("⚡ Original (Tezkor / Qayta kodlamasdan)", callback_data="h:mode:original"),
        )
        kb.row(
            types.InlineKeyboardButton(
                f"🖼 9:16 Blur: {'ON' if s.get('smart_vertical_frame') else 'OFF'}",
                callback_data="h:svf",
            ),
            types.InlineKeyboardButton(f"🎞 {s.get('target_fps')} FPS", callback_data="h:fps"),
        )
        kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
        return text, kb

    def render_reply() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        rules = db.get_autoreply_rules()
        kw_count = len(rules.get("keywords") or {})
        tz = str(s.get("timezone") or DEFAULT_TIMEZONE)
        text = (
            "💬 <b>Kommentariyalarga Avto-Javob</b>\n\n"
            f"• <b>Holat:</b> {'✅ Yoqilgan' if s.get('autoreply_enabled') else '⏸ O‘chirilgan'}\n"
            f"• <b>Tekshiruv oralig'i:</b> har {s.get('autoreply_interval_min')} daqiqada\n"
            f"• <b>Uslub:</b> {'🧠 AI + Shablon' if s.get('autoreply_mode') == 'ai_or_template' else '📝 Faqat shablon'}\n"
            f"• <b>Kalit so'z qoidalari:</b> {kw_count} ta\n"
            f"• <b>Oxirgi tekshiruv:</b> {_fmt_ts(int(s.get('autoreply_last_check_at') or 0), tz)}\n\n"
            "<i>Eslatma: Zapier ulanishida Direct (DM) xabarlar ruxsati yo'q — avto-javob kommentariyalar uchun ishlaydi.</i>"
        )
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton(
                "⏸ O'chirish" if s.get("autoreply_enabled") else "▶️ Yoqish",
                callback_data="r:tog",
            ),
            types.InlineKeyboardButton("🔄 Hozir tekshirish", callback_data="r:now"),
        )
        kb.add(
            types.InlineKeyboardButton("5 daq", callback_data="r:int:5"),
            types.InlineKeyboardButton("10 daq", callback_data="r:int:10"),
            types.InlineKeyboardButton("30 daq", callback_data="r:int:30"),
            types.InlineKeyboardButton("60 daq", callback_data="r:int:60"),
        )
        kb.add(
            types.InlineKeyboardButton("🧠 AI/Shablon rejimi", callback_data="r:mode"),
            types.InlineKeyboardButton("📝 Kalit so'z qoidalari", callback_data="r:rules"),
        )
        kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
        return text, kb

    def render_stats() -> tuple[str, types.InlineKeyboardMarkup]:
        stats = db.get_stats()
        cache = db.get_ig_cache()
        prof = cache.get("profile") if isinstance(cache.get("profile"), dict) else {}
        tz = str(db.get_settings().get("timezone") or DEFAULT_TIMEZONE)

        prof_lines = ""
        if prof:
            prof_lines = (
                f"\n📸 <b>Instagram (@{_esc(prof.get('username') or 'incsuz')}):</b>\n"
                f"• Obunachilar: <b>{prof.get('followers_count', '—')}</b>\n"
                f"• Postlar: <b>{prof.get('media_count', '—')}</b>\n"
                f"• Yangilangan: {_fmt_ts(int(cache.get('updated_at') or 0), tz)}\n"
            )

        hist = db.get_history(5)
        hist_lines = "\n📜 <b>Oxirgi 5 ta amal:</b>\n"
        if not hist:
            hist_lines += "• Hali post joylanmagan.\n"
        else:
            for h in hist:
                icon = "✅" if h.get("ok") else "❌"
                extra = h.get("permalink") or h.get("error") or ""
                hist_lines += (
                    f"{icon} {_fmt_ts(int(h.get('created_at') or 0), tz)} — "
                    f"<b>{_esc(h.get('title', '')[:30])}</b>"
                    + (f"\n   <i>{_esc(extra[:80])}</i>" if extra else "")
                    + "\n"
                )

        text = (
            "📊 <b>Statistika va Tarix</b>\n\n"
            f"• Bugun joylangan: <b>{stats.get('today_posted', 0)}</b>\n"
            f"• Jami joylangan: <b>{stats.get('total_posted', 0)}</b>\n"
            f"• Xatoliklar: <b>{stats.get('total_failed', 0)}</b>\n"
            f"• Avto-javoblar: <b>{stats.get('total_replies', 0)}</b>\n"
            f"• Render temp xotira: <b>{registry.disk_usage_mb()} MB</b> (videolar saqlanmaydi)"
            f"{prof_lines}{hist_lines}"
        )
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🔄 Instagramdan yangilash", callback_data="st:ref"),
            types.InlineKeyboardButton("📜 To'liq tarix (15)", callback_data="st:hist"),
        )
        kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
        return text, kb

    def render_sys() -> tuple[str, types.InlineKeyboardMarkup]:
        s = db.get_settings()
        text = (
            "⚙️ <b>Tizim va Ulanishlar</b>\n\n"
            f"• <b>Firebase RTDB:</b> {'✅ Ulangan' if db.is_connected else '⚠️ Xotira rejimi'}\n"
            f"• <b>Public URL:</b> {_esc(s.get('public_base_url') or 'Avto-aniqlanadi')}\n"
            f"• <b>Zapier Webhook:</b> {_mask_secret(str(s.get('zapier_webhook_url') or ''))}\n"
            f"• <b>Meta IG Token:</b> {_mask_secret(str(s.get('ig_access_token') or ''))}\n"
            f"• <b>OpenRouter AI Key:</b> {_mask_secret(str(s.get('openrouter_api_key') or ''))}\n"
            f"• <b>Tez navbat (Fast Queue):</b> {'✅ Yoqilgan' if s.get('fast_queue_mode') else '⏸ O‘chirilgan'}\n"
            f"• <b>Post xabarnomasi:</b> {'✅' if s.get('notify_on_post', True) else '⏸'}\n"
            f"• <b>Javob xabarnomasi:</b> {'✅' if s.get('notify_on_reply', True) else '⏸'}"
        )
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🔗 Zapier Webhook", callback_data="y:set:zapier_webhook_url"),
            types.InlineKeyboardButton("🔑 Meta IG Token", callback_data="y:set:ig_access_token"),
        )
        kb.add(
            types.InlineKeyboardButton("🧠 AI API Key", callback_data="y:set:openrouter_api_key"),
            types.InlineKeyboardButton("🌐 Public URL", callback_data="y:set:public_base_url"),
        )
        kb.add(
            types.InlineKeyboardButton("🔌 Ulanishni test qilish", callback_data="y:test"),
            types.InlineKeyboardButton(
                f"⚡ Tez navbat: {'ON' if s.get('fast_queue_mode') else 'OFF'}",
                callback_data="y:fq",
            ),
        )
        kb.add(
            types.InlineKeyboardButton("🔔 Post xabari", callback_data="y:np"),
            types.InlineKeyboardButton("🔔 Javob xabari", callback_data="y:nr"),
        )
        kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
        return text, kb

    # ------------------------------------------------------------------
    # Async job runners
    # ------------------------------------------------------------------

    def _run_publish_async(chat_id: int, qid: str | None = None, notice_msg_id: int | None = None) -> None:
        last_progress = {"text": ""}

        def _progress(stage_text: str) -> None:
            if not notice_msg_id or stage_text == last_progress["text"]:
                return
            last_progress["text"] = stage_text
            try:
                bot.edit_message_text(
                    f"⏳ <b>{_esc(stage_text)}</b>",
                    chat_id=chat_id,
                    message_id=notice_msg_id,
                    parse_mode="HTML",
                )
            except Exception:
                pass

        def _worker() -> None:
            try:
                res = (
                    engine.publish_item(qid, manual=True, progress_cb=_progress)
                    if qid
                    else engine.publish_next(manual=True, progress_cb=_progress)
                )
                if res.get("ok"):
                    if res.get("pending"):
                        msg = (
                            f"⏳ <b>Video Zapier'ga uzatildi:</b>\n🎬 {_esc(res.get('title'))}\n"
                            f"<i>{_esc(res.get('note'))}</i>"
                        )
                    else:
                        msg = f"✅ <b>Reels muvaffaqiyatli joylandi!</b>\n🎬 {_esc(res.get('title'))}"
                        if res.get("permalink"):
                            msg += f"\n🔗 {res['permalink']}"
                        if res.get("caption"):
                            msg += f"\n\n<i>{_esc(str(res['caption'])[:250])}</i>"
                else:
                    msg = f"❌ <b>Joylashda xatolik:</b>\n{_esc(res.get('error'))}"
            except Exception as exc:
                log.exception("Publish worker kutilmagan xato:")
                msg = f"❌ <b>Kutilmagan xatolik:</b>\n{_esc(exc)}"

            if notice_msg_id:
                try:
                    bot.edit_message_text(msg, chat_id=chat_id, message_id=notice_msg_id, parse_mode="HTML")
                    return
                except Exception:
                    pass
            try:
                bot.send_message(chat_id, msg, parse_mode="HTML")
            except Exception as e:
                log.warning("Natija xabarini yuborishda xato: %s", e)

        threading.Thread(target=_worker, daemon=True).start()

    # ------------------------------------------------------------------
    # Commands
    # ------------------------------------------------------------------

    @bot.message_handler(commands=["start", "admin", "panel"])
    def cmd_start(message: types.Message) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            bot.reply_to(
                message,
                "⛔ Bu bot faqat <b>@incsuz</b> sahifasi administratori uchun mo'ljallangan.",
                parse_mode="HTML",
            )
            return
        db.set_admin_state(message.from_user.id, None)
        text, kb = render_home()
        bot.send_message(message.chat.id, "🎛 <b>Admin panel ochildi</b>", parse_mode="HTML", reply_markup=_reply_kb_main())
        bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)

    @bot.message_handler(commands=["cancel"])
    def cmd_cancel(message: types.Message) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            return
        db.set_admin_state(message.from_user.id, None)
        text, kb = render_home()
        bot.send_message(message.chat.id, "❌ Amal bekor qilindi.", reply_markup=_reply_kb_main())
        bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)

    @bot.message_handler(commands=["help"])
    def cmd_help(message: types.Message) -> None:
        if not is_admin(message.from_user.id if message.from_user else None):
            return
        bot.send_message(
            message.chat.id,
            "📖 <b>Tezkor qo'llanma (@incsuz)</b>\n\n"
            "1️⃣ <b>Video qo'shish:</b> Chatga video fayl yuboring (yoki uzating) yoxud TikTok/Instagram havola tashlang.\n"
            "2️⃣ <b>Sifat:</b> Har bir video HDR Boost rejimida 1080x1920 formatga keltirilib joylanadi va darhol /tmp dan o'chiriladi.\n"
            "3️⃣ <b>Saqlash:</b> Barcha navbat, jadval va sozlamalar Firebase'da saqlanadi (Render restartda o'chmaydi).\n"
            "4️⃣ <b>UptimeRobot:</b> Render web servis manzilingizning <code>/health</code> yo'lini har 5 daqiqada ping qiling.",
            parse_mode="HTML",
        )

    # ------------------------------------------------------------------
    # Video / Document / Link / Text Input Handlers
    # ------------------------------------------------------------------

    def _offer_intake_options(chat_id: int, uid: int, draft: dict[str, Any]) -> None:
        settings = db.get_settings()
        if settings.get("fast_queue_mode"):
            item = db.add_queue_item(**draft)
            bot.send_message(
                chat_id,
                f"⚡ <b>Navbatga qo'shildi (#{len(db.get_queue())}):</b> {_esc(item['title'])}",
                parse_mode="HTML",
            )
            return

        did = db.save_pending_draft(draft)
        kb = types.InlineKeyboardMarkup(row_width=2)
        kb.add(
            types.InlineKeyboardButton("🚀 Hozir joylash", callback_data=f"d:post:{did}"),
            types.InlineKeyboardButton("📥 Navbatga (Avto #rek)", callback_data=f"d:qauto:{did}"),
        )
        kb.add(
            types.InlineKeyboardButton("✏️ Izoh bilan qo'shish", callback_data=f"d:qedit:{did}"),
            types.InlineKeyboardButton("🚫 Izohsiz (Tashlab ketish)", callback_data=f"d:qempty:{did}"),
        )
        kb.add(types.InlineKeyboardButton("❌ Bekor qilish", callback_data=f"d:cancel:{did}"))

        extra = f"\n✍️ <b>Izoh:</b> {_esc(draft.get('custom_caption'))}" if draft.get("custom_caption") else ""
        bot.send_message(
            chat_id,
            f"🎬 <b>Video qabul qilindi!</b>\n"
            f"📌 <b>Nomi:</b> {_esc(draft['title'])}\n"
            f"📡 <b>Manba:</b> {_source_badge(draft['source_type'])}{extra}\n\n"
            "Nima qilaylik?",
            parse_mode="HTML",
            reply_markup=kb,
        )

    @bot.message_handler(content_types=["video", "document"])
    def handle_video_media(message: types.Message) -> None:
        uid = message.from_user.id if message.from_user else 0
        if not is_admin(uid):
            return

        file_id = ""
        file_size = 0
        title = "Telegram Video"

        if message.video:
            file_id = message.video.file_id
            file_size = int(message.video.file_size or 0)
            title = message.video.file_name or (message.caption or "Telegram Video")[:50]
        elif message.document:
            mime = str(message.document.mime_type or "")
            fname = str(message.document.file_name or "")
            if not (mime.startswith("video/") or fname.lower().endswith((".mp4", ".mov", ".mkv", ".webm"))):
                bot.reply_to(message, "⚠️ Faqat video fayl (MP4/MOV) yoki TikTok/Instagram havola yuboring.")
                return
            file_id = message.document.file_id
            file_size = int(message.document.file_size or 0)
            title = fname or "Video Fayl"

        if file_size > MAX_VIDEO_MB_TELEGRAM * 1024 * 1024:
            bot.reply_to(
                message,
                f"⚠️ Bu fayl {round(file_size / (1024 * 1024), 1)} MB. "
                f"Telegram bot orqali to'g'ridan-to'g'ri {MAX_VIDEO_MB_TELEGRAM} MB gacha yuklash mumkin — "
                "kattaroq videolar uchun TikTok/Instagram yoki ochiq link yuboring.",
            )
            return

        cap = (message.caption or "").strip()
        draft = {
            "source_type": "telegram_file",
            "source_ref": file_id,
            "title": title[:80],
            "caption_mode": "manual_plus_auto" if cap else "inherit",
            "custom_caption": cap,
            "custom_hashtags": "",
            "niche": "inherit",
            "hdr_mode": "inherit",
        }
        _offer_intake_options(message.chat.id, uid, draft)

    @bot.message_handler(content_types=["text"])
    def handle_text(message: types.Message) -> None:
        uid = message.from_user.id if message.from_user else 0
        if not is_admin(uid):
            return
        raw = (message.text or "").strip()
        if not raw:
            return

        # Reply keyboard shortcuts
        if raw == "🎛 Boshqaruv paneli":
            db.set_admin_state(uid, None)
            text, kb = render_home()
            bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
            return
        if raw == "📋 Navbat":
            db.set_admin_state(uid, None)
            text, kb = render_queue(0)
            bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
            return
        if raw == "🚀 Navbatdagini joylash":
            msg = bot.send_message(message.chat.id, "⏳ <b>Navbatdagi video HDR qilib tayyorlanmoqda...</b>", parse_mode="HTML")
            _run_publish_async(message.chat.id, qid=None, notice_msg_id=msg.message_id)
            return
        if raw == "📊 Statistika":
            text, kb = render_stats()
            bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb, disable_web_page_preview=True)
            return

        # Check multi-step admin state
        st = db.get_admin_state(uid)
        if st and st.get("action") != "pending_intake":
            action = str(st.get("action") or "")
            if action == "draft_caption":
                draft = dict(st.get("draft") or {})
                draft["custom_caption"] = raw
                draft["caption_mode"] = "manual_plus_auto"
                item = db.add_queue_item(**draft)
                db.set_admin_state(uid, None)
                text, kb = render_queue_item(item["id"])
                bot.send_message(message.chat.id, f"✅ Izoh bilan navbatga qo'shildi!\n\n{text}", parse_mode="HTML", reply_markup=kb)
                return

            if action == "edit_item_caption":
                qid = str(st.get("qid") or "")
                db.update_queue_item(qid, custom_caption=raw, caption_mode="manual_plus_auto")
                db.set_admin_state(uid, None)
                text, kb = render_queue_item(qid)
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

            if action == "edit_item_tags":
                qid = str(st.get("qid") or "")
                db.update_queue_item(qid, custom_hashtags=raw)
                db.set_admin_state(uid, None)
                text, kb = render_queue_item(qid)
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

            if action == "set_interval_custom":
                digits = "".join(ch for ch in raw if ch.isdigit())
                mins = int(digits) if digits else 0
                if mins < 5 or mins > 10080:
                    bot.reply_to(message, "⚠️ 5 dan 10080 daqiqagacha son kiriting (masalan: 45 yoki 90):")
                    return
                db.update_settings(schedule_mode="interval", interval_minutes=mins)
                db.recalculate_next_post()
                db.set_admin_state(uid, None)
                text, kb = render_schedule()
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

            if action == "set_fixed_times":
                times = []
                for part in raw.replace(";", ",").split(","):
                    p = part.strip()
                    if ":" in p and len(p) <= 5:
                        hh, mm = p.split(":", 1)
                        if hh.isdigit() and mm.isdigit() and 0 <= int(hh) <= 23 and 0 <= int(mm) <= 59:
                            times.append(f"{int(hh):02d}:{int(mm):02d}")
                if not times:
                    bot.reply_to(message, "⚠️ To'g'ri formatda yozing, masalan: <code>09:00, 13:00, 18:00, 21:00</code>", parse_mode="HTML")
                    return
                db.update_settings(schedule_mode="fixed_times", fixed_times=sorted(set(times)))
                db.recalculate_next_post()
                db.set_admin_state(uid, None)
                text, kb = render_schedule()
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

            if action == "set_active_hours":
                parts = raw.replace(" ", "").split("-")
                if len(parts) != 2 or not all(p.isdigit() for p in parts):
                    bot.reply_to(message, "⚠️ Format: <code>8-23</code> yoki <code>0-24</code>", parse_mode="HTML")
                    return
                sh, eh = int(parts[0]), int(parts[1])
                if not (0 <= sh <= 23 and 1 <= eh <= 24 and sh < eh):
                    bot.reply_to(message, "⚠️ Boshlanish 0..23, tugash 1..24 va boshlanish < tugash bo'lsin.")
                    return
                db.update_settings(active_start_hour=sh, active_end_hour=eh)
                db.recalculate_next_post()
                db.set_admin_state(uid, None)
                text, kb = render_schedule()
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

            if action == "edit_pack":
                pack_name = str(st.get("pack") or "custom")
                tags = raw.replace(",", " ").split()
                saved = db.set_hashtag_pack(pack_name, tags)
                db.set_admin_state(uid, None)
                text, kb = render_tags()
                bot.send_message(
                    message.chat.id,
                    f"✅ <b>{_esc(pack_name)}</b> to'plamiga {len(saved)} ta hashtag saqlandi!\n\n{text}",
                    parse_mode="HTML",
                    reply_markup=kb,
                )
                return

            if action == "add_hook":
                cat = str(st.get("cat") or "romantic")
                db.add_hook(cat, raw)
                db.set_admin_state(uid, None)
                text, kb = render_tags()
                bot.send_message(message.chat.id, f"✅ Yangi hook qo'shildi!\n\n{text}", parse_mode="HTML", reply_markup=kb)
                return

            if action == "add_reply_rule":
                if raw.startswith("-") and len(raw) > 1:
                    kw = raw[1:].strip()
                    deleted = db.delete_keyword_reply(kw)
                    db.set_admin_state(uid, None)
                    text, kb = render_reply()
                    prefix = f"🗑 <code>{_esc(kw)}</code> o'chirildi!" if deleted else f"⚠️ <code>{_esc(kw)}</code> topilmadi."
                    bot.send_message(message.chat.id, f"{prefix}\n\n{text}", parse_mode="HTML", reply_markup=kb)
                    return
                if "=" not in raw:
                    bot.reply_to(message, "⚠️ Format: <code>kalit=javob matni</code> (yoki o'chirish uchun <code>-kalit</code>)", parse_mode="HTML")
                    return
                kw, ans = raw.split("=", 1)
                db.set_keyword_reply(kw, ans)
                db.set_admin_state(uid, None)
                text, kb = render_reply()
                bot.send_message(message.chat.id, f"✅ Qoida saqlandi!\n\n{text}", parse_mode="HTML", reply_markup=kb)
                return

            if action == "set_sys_key":
                key = str(st.get("key") or "")
                val = "" if raw.lower() in {"clear", "tozala", "none", "-"} else raw
                if key in {"zapier_webhook_url", "ig_access_token", "openrouter_api_key", "public_base_url"}:
                    if key == "public_base_url":
                        val = val.rstrip("/")
                    db.update_settings(**{key: val})
                db.set_admin_state(uid, None)
                text, kb = render_sys()
                bot.send_message(message.chat.id, text, parse_mode="HTML", reply_markup=kb)
                return

        # Video URL bor-yo'qligini tekshiramiz (TikTok / Instagram / Direct URL)
        url, rest_caption = extract_video_url(raw)
        if url:
            src_type = classify_url(url)
            title = f"{src_type.replace('_url', '').title()} Video"
            draft = {
                "source_type": src_type,
                "source_ref": url,
                "title": title,
                "caption_mode": "manual_plus_auto" if rest_caption else "inherit",
                "custom_caption": rest_caption,
                "custom_hashtags": "",
                "niche": "inherit",
                "hdr_mode": "inherit",
            }
            _offer_intake_options(message.chat.id, uid, draft)
            return

        bot.reply_to(
            message,
            "🎥 Video fayl yoki TikTok/Instagram havola yuboring, yoki /start orqali boshqaruv panelini oching.",
        )

    # ------------------------------------------------------------------
    # Callback Query Router
    # ------------------------------------------------------------------

    @bot.callback_query_handler(func=lambda call: True)
    def handle_callback(call: types.CallbackQuery) -> None:
        uid = call.from_user.id if call.from_user else 0
        if not is_admin(uid):
            bot.answer_callback_query(call.id, "⛔ Ruxsat yo'q", show_alert=True)
            return

        data = str(call.data or "")
        chat_id = call.message.chat.id
        msg_id = call.message.message_id
        parts = data.split(":")

        try:
            bot.answer_callback_query(call.id)
        except Exception:
            pass

        # --- Navigation ---
        if data == "m:home":
            db.set_admin_state(uid, None)
            text, kb = render_home()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if parts[0] == "m" and parts[1] == "queue":
            page = int(parts[2]) if len(parts) > 2 else 0
            text, kb = render_queue(page)
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:sched":
            text, kb = render_schedule()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:tags":
            text, kb = render_tags()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:hdr":
            text, kb = render_hdr()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:reply":
            text, kb = render_reply()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:stats":
            text, kb = render_stats()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:sys":
            text, kb = render_sys()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        if data == "m:help":
            kb = types.InlineKeyboardMarkup()
            kb.add(types.InlineKeyboardButton("🔙 Bosh menyu", callback_data="m:home"))
            _safe_edit(
                chat_id,
                msg_id,
                "📖 <b>Qo'llanma (@incsuz)</b>\n\n"
                "• <b>Video qo'shish:</b> Chatga video fayl yoki TikTok/Instagram havola tashlang.\n"
                "• <b>Sifat:</b> HDR Boost rejimi har bir videoni 1080x1920 yuqori kontrast/rang bilan Reels'ga tayyorlaydi.\n"
                "• <b>Render xotirasi:</b> Videolar faqat joylanayotgan payt /tmp da ishlanadi va darhol o'chiriladi; navbat va sozlamalar Firebase'da saqlanadi.\n"
                "• <b>UptimeRobot:</b> Servisning <code>/health</code> manzilini 5 daqiqalik monitor qilib qo'ying.",
                kb,
            )
            return

        # --- Draft intake actions ---
        if parts[0] == "d":
            did = parts[2] if len(parts) > 2 else ""
            if parts[1] == "cancel":
                if did:
                    db.pop_pending_draft(did)
                db.set_admin_state(uid, None)
                _safe_edit(chat_id, msg_id, "❌ Bekor qilindi.", types.InlineKeyboardMarkup())
                return

            draft = db.get_pending_draft(did) if did else None
            if not draft:
                st = db.get_admin_state(uid) or {}
                draft = dict(st.get("draft") or {}) if st.get("draft") else None
            if not draft:
                _safe_edit(chat_id, msg_id, "⚠️ Bu video muddati tugagan — iltimos qayta yuboring.", types.InlineKeyboardMarkup())
                return
            draft.pop("saved_at", None)

            if parts[1] == "qauto":
                if did:
                    db.pop_pending_draft(did)
                item = db.add_queue_item(**draft)
                db.set_admin_state(uid, None)
                text, kb = render_queue_item(item["id"])
                _safe_edit(chat_id, msg_id, f"✅ Navbatga qo'shildi!\n\n{text}", kb)
                return
            if parts[1] == "qempty":
                if did:
                    db.pop_pending_draft(did)
                draft["caption_mode"] = "empty"
                item = db.add_queue_item(**draft)
                db.set_admin_state(uid, None)
                text, kb = render_queue_item(item["id"])
                _safe_edit(chat_id, msg_id, f"✅ Izohsiz navbatga qo'shildi!\n\n{text}", kb)
                return
            if parts[1] == "qedit":
                if did:
                    db.pop_pending_draft(did)
                db.set_admin_state(uid, {"action": "draft_caption", "draft": draft})
                _safe_edit(
                    chat_id,
                    msg_id,
                    "✏️ Video uchun izoh (matn) yuboring (bekor qilish uchun /cancel):",
                    types.InlineKeyboardMarkup(),
                )
                return
            if parts[1] == "post":
                if did:
                    db.pop_pending_draft(did)
                item = db.add_queue_item(**draft, priority=9999)
                db.set_admin_state(uid, None)
                _safe_edit(
                    chat_id,
                    msg_id,
                    f"⏳ <b>1/3: Tayyorlanmoqda...</b>\n🎬 {_esc(item['title'])}",
                    types.InlineKeyboardMarkup(),
                )
                _run_publish_async(chat_id, qid=item["id"], notice_msg_id=msg_id)
                return

        # --- Queue item actions ---
        if parts[0] == "q":
            act = parts[1]
            if act == "postnext":
                nxt = db.next_pending_item()
                if not nxt:
                    bot.send_message(chat_id, "⚠️ Navbat bo'sh — avval video yoki havola yuboring.")
                    return
                m = bot.send_message(
                    chat_id,
                    f"⏳ <b>Navbatdagi video HDR qilib joylanmoqda...</b>\n🎬 {_esc(nxt['title'])}",
                    parse_mode="HTML",
                )
                _run_publish_async(chat_id, qid=nxt["id"], notice_msg_id=m.message_id)
                return
            if act == "clr":
                kb = types.InlineKeyboardMarkup()
                kb.add(
                    types.InlineKeyboardButton("✅ Ha, hammasini o'chirish", callback_data="q:clrok"),
                    types.InlineKeyboardButton("❌ Yo'q", callback_data="m:queue:0"),
                )
                _safe_edit(chat_id, msg_id, "⚠️ Navbatdagi barcha videolarni o'chirishni tasdiqlaysizmi?", kb)
                return
            if act == "clrok":
                n = db.clear_queue()
                text, kb = render_queue(0)
                _safe_edit(chat_id, msg_id, f"🗑 {n} ta video navbatdan tozalandi.\n\n{text}", kb)
                return

            qid = parts[2] if len(parts) > 2 else ""
            if act == "v":
                text, kb = render_queue_item(qid)
                _safe_edit(chat_id, msg_id, text, kb)
                return
            if act == "p":
                _safe_edit(
                    chat_id,
                    msg_id,
                    "⏳ <b>Video HDR sifatda tayyorlanmoqda va Instagram'ga yuklanmoqda...</b>",
                    types.InlineKeyboardMarkup(),
                )
                _run_publish_async(chat_id, qid=qid, notice_msg_id=msg_id)
                return
            if act == "top":
                db.move_queue_item_top(qid)
                text, kb = render_queue_item(qid)
                _safe_edit(chat_id, msg_id, text, kb)
                return
            if act == "mode":
                item = db.get_queue_item(qid)
                if item:
                    order = ["inherit", "auto", "manual_plus_auto", "manual_only", "empty"]
                    cur = item["caption_mode"]
                    nxt_m = order[(order.index(cur) + 1) % len(order)] if cur in order else "auto"
                    db.update_queue_item(qid, caption_mode=nxt_m)
                text, kb = render_queue_item(qid)
                _safe_edit(chat_id, msg_id, text, kb)
                return
            if act == "hdr":
                item = db.get_queue_item(qid)
                if item:
                    order = ["inherit", "hdr_boost", "hdr_cinema", "original"]
                    cur = item["hdr_mode"]
                    nxt_h = order[(order.index(cur) + 1) % len(order)] if cur in order else "hdr_boost"
                    db.update_queue_item(qid, hdr_mode=nxt_h)
                text, kb = render_queue_item(qid)
                _safe_edit(chat_id, msg_id, text, kb)
                return
            if act == "ec":
                db.set_admin_state(uid, {"action": "edit_item_caption", "qid": qid})
                _safe_edit(chat_id, msg_id, "✏️ Yangi izoh matnini yuboring (/cancel — bekor qilish):", types.InlineKeyboardMarkup())
                return
            if act == "et":
                db.set_admin_state(uid, {"action": "edit_item_tags", "qid": qid})
                _safe_edit(chat_id, msg_id, "🏷 Maxsus hashtaglarni yuboring, masalan: <code>#sevgi #rek #incsuz</code>:", types.InlineKeyboardMarkup())
                return
            if act == "del":
                db.delete_queue_item(qid)
                text, kb = render_queue(0)
                _safe_edit(chat_id, msg_id, text, kb)
                return

        # --- Schedule ---
        if parts[0] == "s":
            act = parts[1]
            s = db.get_settings()
            if act == "tog":
                new_val = not bool(s.get("autopost_enabled"))
                db.update_settings(autopost_enabled=new_val)
                if new_val:
                    db.recalculate_next_post()
            elif act == "mode":
                new_mode = "fixed_times" if s.get("schedule_mode") == "interval" else "interval"
                db.update_settings(schedule_mode=new_mode)
                db.recalculate_next_post()
            elif act == "int":
                db.update_settings(schedule_mode="interval", interval_minutes=int(parts[2]))
                db.recalculate_next_post()
            elif act == "ah":
                db.update_settings(active_start_hour=int(parts[2]), active_end_hour=int(parts[3]))
                db.recalculate_next_post()
            elif act == "lim":
                db.update_settings(daily_limit=int(parts[2]))
            elif act == "recalc":
                db.recalculate_next_post(from_ts=int(time.time()))
            elif act == "intask":
                db.set_admin_state(uid, {"action": "set_interval_custom"})
                _safe_edit(chat_id, msg_id, "⏱ Intervalni daqiqada kiriting (masalan: <code>60</code> yoki <code>45</code>):", types.InlineKeyboardMarkup())
                return
            elif act == "ftask":
                db.set_admin_state(uid, {"action": "set_fixed_times"})
                _safe_edit(chat_id, msg_id, "🕒 Kunlik soatlarni vergul bilan yozing:\n<code>09:00, 12:00, 15:00, 18:00, 21:00</code>", types.InlineKeyboardMarkup())
                return
            elif act == "ahask":
                db.set_admin_state(uid, {"action": "set_active_hours"})
                _safe_edit(chat_id, msg_id, "🌙 Faol soatlar oralig'ini yozing (masalan: <code>8-23</code> yoki <code>0-24</code>):", types.InlineKeyboardMarkup())
                return
            text, kb = render_schedule()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        # --- Tags & Hooks ---
        if parts[0] == "t":
            act = parts[1]
            s = db.get_settings()
            if act == "cm":
                db.update_settings(caption_mode=parts[2])
            elif act == "nc":
                db.update_settings(active_niche=parts[2])
            elif act == "cnt":
                db.update_settings(hashtag_count=int(parts[2]))
            elif act == "ai":
                db.update_settings(ai_captions_enabled=not bool(s.get("ai_captions_enabled")))
            elif act == "prev":
                cap, tags = build_post_caption(db, item={"title": "Romantik va trend video"})
                kb = types.InlineKeyboardMarkup()
                kb.add(
                    types.InlineKeyboardButton("🎲 Yana generatsiya", callback_data="t:prev"),
                    types.InlineKeyboardButton("🔙 Orqaga", callback_data="m:tags"),
                )
                _safe_edit(
                    chat_id,
                    msg_id,
                    f"🎲 <b>Namuna Izoh + Hashtaglar ({len(tags)} ta):</b>\n\n<pre>{_esc(cap or '(Bo‘sh — izohsiz)')}</pre>",
                    kb,
                )
                return
            elif act == "pack":
                pname = parts[2]
                cur = " ".join(db.get_hashtag_packs().get(pname) or [])
                db.set_admin_state(uid, {"action": "edit_pack", "pack": pname})
                _safe_edit(
                    chat_id,
                    msg_id,
                    f"🏷 <b>{_esc(pname)}</b> to'plamidagi hozirgi hashtaglar:\n<code>{_esc(cur or '(bo‘sh)')}</code>\n\n"
                    "Yangi hashtaglarni probel bilan yuboring (eski ro'yxat o'rniga saqlanadi, /cancel — bekor):",
                    types.InlineKeyboardMarkup(),
                )
                return
            elif act == "hooks":
                hooks = db.get_hooks()
                lines = ["💬 <b>Mavjud sarlavha (Hook)lar:</b>\n"]
                for cat, lst in hooks.items():
                    lines.append(f"<b>{cat}:</b> " + " | ".join(_esc(x) for x in lst[:4]))
                db.set_admin_state(uid, {"action": "add_hook", "cat": "romantic"})
                _safe_edit(
                    chat_id,
                    msg_id,
                    "\n".join(lines) + "\n\n✏️ Yangi sarlavha (hook) qo'shish uchun matn yuboring (yoki /cancel):",
                    types.InlineKeyboardMarkup(),
                )
                return
            text, kb = render_tags()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        # --- HDR ---
        if parts[0] == "h":
            act = parts[1]
            s = db.get_settings()
            if act == "mode":
                db.update_settings(hdr_mode=parts[2])
            elif act == "svf":
                db.update_settings(smart_vertical_frame=not bool(s.get("smart_vertical_frame", True)))
            elif act == "fps":
                db.update_settings(target_fps=60 if int(s.get("target_fps") or 30) == 30 else 30)
            text, kb = render_hdr()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        # --- Auto-Reply ---
        if parts[0] == "r":
            act = parts[1]
            s = db.get_settings()
            if act == "tog":
                db.update_settings(autoreply_enabled=not bool(s.get("autoreply_enabled")))
            elif act == "int":
                db.update_settings(autoreply_interval_min=int(parts[2]))
            elif act == "mode":
                nxt = "template_only" if s.get("autoreply_mode") == "ai_or_template" else "ai_or_template"
                db.update_settings(autoreply_mode=nxt)
            elif act == "rules":
                kws = (db.get_autoreply_rules().get("keywords") or {})
                lines = ["📝 <b>Kalit so'z qoidalari:</b>\n"]
                for k, v in kws.items():
                    lines.append(f"• <code>{_esc(k)}</code> → {_esc(v)}")
                db.set_admin_state(uid, {"action": "add_reply_rule"})
                _safe_edit(
                    chat_id,
                    msg_id,
                    "\n".join(lines) + "\n\n✏️ Qo'shish/yangilash uchun <code>kalit=javob matni</code> yuboring (/cancel):",
                    types.InlineKeyboardMarkup(),
                )
                return
            elif act == "now":
                m = bot.send_message(chat_id, "🔄 <b>Kommentariyalar tekshirilmoqda...</b>", parse_mode="HTML")

                def _chk() -> None:
                    res = engine.check_and_reply_comments()
                    if res.get("ok"):
                        msg = (
                            "⏳ Zapier orqali kommentariya tekshiruvi yuborildi."
                            if res.get("pending")
                            else f"✅ Tekshirildi: <b>{res.get('replied', 0)}</b> ta yangi kommentariyaga javob berildi."
                        )
                    else:
                        msg = f"⚠️ Xato: {_esc(res.get('error'))}"
                    bot.edit_message_text(msg, chat_id=chat_id, message_id=m.message_id, parse_mode="HTML")

                threading.Thread(target=_chk, daemon=True).start()
                return
            text, kb = render_reply()
            _safe_edit(chat_id, msg_id, text, kb)
            return

        # --- Stats ---
        if parts[0] == "st":
            if parts[1] == "ref":
                m = bot.send_message(chat_id, "🔄 <b>@incsuz statistikasi yangilanmoqda...</b>", parse_mode="HTML")

                def _ref() -> None:
                    try:
                        res = ig.fetch_account_stats()
                        if res.get("pending"):
                            txt = "⏳ Zapier'ga statistika so'rovi yuborildi — callback kelgach yangilanadi."
                        else:
                            p = res.get("profile") or {}
                            txt = (
                                f"✅ <b>@{_esc(p.get('username') or 'incsuz')}</b>\n"
                                f"👥 Obunachilar: <b>{p.get('followers_count', '—')}</b>\n"
                                f"🎬 Postlar: <b>{p.get('media_count', '—')}</b>"
                            )
                    except Exception as e:
                        txt = f"❌ Xato: {_esc(e)}"
                    bot.edit_message_text(txt, chat_id=chat_id, message_id=m.message_id, parse_mode="HTML")

                threading.Thread(target=_ref, daemon=True).start()
                return
            if parts[1] == "hist":
                hist = db.get_history(15)
                tz = str(db.get_settings().get("timezone") or DEFAULT_TIMEZONE)
                lines = ["📜 <b>Oxirgi 15 ta post tarixi:</b>\n"]
                for h in hist:
                    icon = "✅" if h.get("ok") else "❌"
                    extra = h.get("permalink") or h.get("error") or ""
                    lines.append(
                        f"{icon} {_fmt_ts(int(h.get('created_at') or 0), tz)} — <b>{_esc(h.get('title'))}</b>\n"
                        + (f"   {_esc(extra[:100])}\n" if extra else "")
                    )
                kb = types.InlineKeyboardMarkup()
                kb.add(types.InlineKeyboardButton("🔙 Statistikaga", callback_data="m:stats"))
                _safe_edit(chat_id, msg_id, "\n".join(lines), kb)
                return

        # --- System ---
        if parts[0] == "y":
            act = parts[1]
            s = db.get_settings()
            if act == "fq":
                db.update_settings(fast_queue_mode=not bool(s.get("fast_queue_mode")))
            elif act == "np":
                db.update_settings(notify_on_post=not bool(s.get("notify_on_post", True)))
            elif act == "nr":
                db.update_settings(notify_on_reply=not bool(s.get("notify_on_reply", True)))
            elif act == "set":
                key = parts[2]
                db.set_admin_state(uid, {"action": "set_sys_key", "key": key})
                _safe_edit(
                    chat_id,
                    msg_id,
                    f"🔑 <b>{_esc(key)}</b> uchun yangi qiymatni yuboring\n"
                    "(o'chirish uchun <code>tozala</code>, bekor qilish uchun /cancel):",
                    types.InlineKeyboardMarkup(),
                )
                return
            elif act == "test":
                m = bot.send_message(chat_id, "🔌 <b>Instagram ulanishi tekshirilmoqda...</b>", parse_mode="HTML")

                def _tst() -> None:
                    try:
                        res = ig.fetch_account_stats()
                        if res.get("pending"):
                            txt = "⏳ Zapier webhook'ga test yuborildi (javob callback orqali keladi)."
                        else:
                            p = res.get("profile") or {}
                            txt = f"✅ Ulanish a'lo! Profil: <b>@{_esc(p.get('username') or 'incsuz')}</b> ({p.get('followers_count', 0)} obunachi)"
                    except Exception as e:
                        txt = f"❌ Ulanish xatosi: {_esc(e)}"
                    bot.edit_message_text(txt, chat_id=chat_id, message_id=m.message_id, parse_mode="HTML")

                threading.Thread(target=_tst, daemon=True).start()
                return
            text, kb = render_sys()
            _safe_edit(chat_id, msg_id, text, kb)
