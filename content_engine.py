# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Reels sarlavhalari (hooks), trend hashtaglar mikseri va avto-javob generatori."""
from __future__ import annotations

import logging
import random
from typing import Any

import requests

from firebase_db import FirebaseDB

log = logging.getLogger("incsuz_reels.content")

MAX_CAPTION_LEN = 2150


def pick_rotating_hashtags(
    db: FirebaseDB,
    niche: str = "mixed",
    count: int = 8,
    extra_hashtags: str = "",
) -> list[str]:
    """Har postda takrorlanmasligi uchun trend o'zbek va Reels hashtaglarini aralashtiradi."""
    packs = db.get_hashtag_packs()
    stats = db.get_stats()
    last_used = {str(h).lower() for h in (stats.get("last_hashtags") or [])}

    selected: list[str] = []
    seen: set[str] = set()

    # Avval foydalanuvchi video uchun maxsus qo'shgan hashtaglarni olamiz
    for raw in (extra_hashtags or "").replace(",", " ").split():
        tag = raw.strip()
        if not tag:
            continue
        if not tag.startswith("#"):
            tag = f"#{tag}"
        low = tag.lower()
        if low not in seen:
            seen.add(low)
            selected.append(tag)

    pool: list[str] = []
    if niche == "custom" and packs.get("custom"):
        pool.extend(packs["custom"])
    elif niche in {"romantic", "viral", "motivation"}:
        pool.extend(packs.get(niche) or [])
        pool.extend(packs.get("uzbek_rek") or [])
        pool.extend(packs.get("viral") or [])
    else:
        for key in ("romantic", "uzbek_rek", "viral", "motivation", "custom"):
            pool.extend(packs.get(key) or [])

    # Avvalgi postda ishlatilmaganlarni ustun qo'yamiz
    fresh = [t for t in pool if t.lower() not in last_used and t.lower() not in seen]
    reusable = [t for t in pool if t.lower() in last_used and t.lower() not in seen]
    random.shuffle(fresh)
    random.shuffle(reusable)

    for candidate in fresh + reusable:
        if len(selected) >= max(1, count):
            break
        low = candidate.lower()
        if low not in seen:
            seen.add(low)
            selected.append(candidate)

    return selected[: max(1, count)]


def _generate_ai_hook(
    api_key: str,
    title: str,
    niche: str,
    custom_hint: str = "",
) -> str | None:
    if not api_key:
        return None
    niche_desc = {
        "romantic": "romantik, yurakka tegadigan, sevgi va his-tuyg'u haqida",
        "viral": "diqqatni birinchi soniyadan ushlab qoladigan, qiziqarli va izoh yozdiradigan",
        "motivation": "hayotiy, motivatsion va fikrlashga undaydigan",
        "mixed": "romantik, qiziqarli va diqqatni tortadigan",
    }.get(niche, "diqqatni tortadigan")

    prompt = (
        f"Instagram Reels uchun {niche_desc} 1-2 qisqa qator o'zbekcha sarlavha (hook) yoz. "
        f"Video mavzusi/sarlavhasi: '{title}'. "
        f"{f'Qoshimcha izoh: {custom_hint}. ' if custom_hint else ''}"
        "Hashtag qo'shma, faqat tabiiy, samimiy, 1-2 ta mos emoji bilan qisqa matn yoz."
    )
    try:
        resp = requests.post(
            "https://openrouter.ai/api/v1/chat/completions",
            headers={
                "Authorization": f"Bearer {api_key}",
                "Content-Type": "application/json",
            },
            json={
                "model": "google/gemini-2.0-flash-001",
                "messages": [{"role": "user", "content": prompt}],
                "max_tokens": 120,
                "temperature": 0.9,
            },
            timeout=15,
        )
        if resp.status_code == 200:
            content = resp.json()["choices"][0]["message"]["content"].strip()
            if content:
                return content.strip('"').strip("'")
    except Exception as e:
        log.warning("AI sarlavha yaratishda xato (shablonga o'tiladi): %s", e)
    return None


def pick_hook(db: FirebaseDB, niche: str, title: str = "", custom_hint: str = "") -> str:
    settings = db.get_settings()
    if settings.get("ai_captions_enabled") and settings.get("openrouter_api_key"):
        ai_text = _generate_ai_hook(
            str(settings["openrouter_api_key"]),
            title=title,
            niche=niche,
            custom_hint=custom_hint,
        )
        if ai_text:
            return ai_text

    hooks = db.get_hooks()
    if niche in hooks and hooks[niche]:
        return random.choice(hooks[niche])
    all_hooks = [h for lst in hooks.values() for h in lst]
    return random.choice(all_hooks) if all_hooks else "Oxirigacha ko'ring ✨"


def build_post_caption(
    db: FirebaseDB,
    item: dict[str, Any] | None = None,
) -> tuple[str, list[str]]:
    """Sozlamalar va video parametrlariga ko'ra tayyor izoh + hashtaglar qaytaradi."""
    settings = db.get_settings()
    item = item or {}

    mode = str(item.get("caption_mode") or "inherit")
    if mode == "inherit":
        mode = str(settings.get("caption_mode") or "auto")

    if mode == "empty":
        return "", []

    niche = str(item.get("niche") or "inherit")
    if niche == "inherit":
        niche = str(settings.get("active_niche") or "mixed")

    custom_caption = str(item.get("custom_caption") or "").strip()
    custom_hashtags = str(item.get("custom_hashtags") or "").strip()
    hashtag_count = max(1, min(30, int(settings.get("hashtag_count") or 8)))

    if mode == "manual_only":
        parts = [p for p in (custom_caption, custom_hashtags) if p]
        final = "\n\n".join(parts)[:MAX_CAPTION_LEN]
        return final, []

    tags = pick_rotating_hashtags(
        db,
        niche=niche,
        count=hashtag_count,
        extra_hashtags=custom_hashtags,
    )
    tags_line = " ".join(tags)

    if mode == "manual_plus_auto" and custom_caption:
        body = custom_caption
    else:
        body = pick_hook(db, niche=niche, title=str(item.get("title") or ""), custom_hint=custom_caption)

    final = f"{body}\n\n{tags_line}".strip()
    if len(final) > MAX_CAPTION_LEN:
        final = final[:MAX_CAPTION_LEN].rstrip()
    return final, tags


def generate_comment_reply(
    db: FirebaseDB,
    comment_text: str,
    commenter_username: str = "",
    post_caption: str = "",
) -> str:
    """Kommentariyaga mos kalit so'z, AI yoki tabiiy o'zbekcha shablon javob tuzadi."""
    text_low = (comment_text or "").strip().lower()
    rules = db.get_autoreply_rules()
    keywords: dict[str, str] = rules.get("keywords") or {}

    for kw, reply in keywords.items():
        if kw and kw in text_low:
            return reply

    settings = db.get_settings()
    if settings.get("autoreply_mode") == "ai_or_template" and settings.get("openrouter_api_key"):
        try:
            resp = requests.post(
                "https://openrouter.ai/api/v1/chat/completions",
                headers={
                    "Authorization": f"Bearer {settings['openrouter_api_key']}",
                    "Content-Type": "application/json",
                },
                json={
                    "model": "google/gemini-2.0-flash-001",
                    "messages": [
                        {
                            "role": "system",
                            "content": (
                                "Sen @incsuz Instagram sahifasining samimiy yordamchisisan. "
                                "Kommentariyaga 1 ta qisqa, do'stona o'zbekcha javob yoz (1-2 gap, emoji bilan). "
                                "Hech qanday yolg'on ma'lumot yoki va'da berma."
                            ),
                        },
                        {
                            "role": "user",
                            "content": (
                                f"Foydalanuvchi (@{commenter_username}): {comment_text}\n"
                                f"Post izohi: {post_caption[:200]}"
                            ),
                        },
                    ],
                    "max_tokens": 90,
                    "temperature": 0.7,
                },
                timeout=12,
            )
            if resp.status_code == 200:
                ai_reply = resp.json()["choices"][0]["message"]["content"].strip()
                if ai_reply:
                    return ai_reply[:400]
        except Exception as e:
            log.warning("AI avto-javob xatosi (shablonga o'tiladi): %s", e)

    defaults = rules.get("defaults") or ["Rahmat! 🤍✨"]
    return random.choice(defaults)
