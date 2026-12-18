# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
"""Video yuklash (Telegram / TikTok / Instagram / URL) va Render Free (512MB RAM)
uchun optimallashtirilgan FFmpeg HDR sifat qayta ishlash moduli.
"""
from __future__ import annotations

import json
import logging
import re
import secrets
import shutil
import subprocess
import threading
import time
from pathlib import Path
from typing import Any, Callable
from urllib.parse import urlparse, urlunparse

import requests

from config import MAX_VIDEO_MB_LINK, MAX_VIDEO_MB_TELEGRAM, TEMP_FILE_TTL_SEC, TEMP_MEDIA_DIR

log = logging.getLogger("incsuz_reels.video")

URL_RE = re.compile(r"https?://[^\s<>\"']+", re.IGNORECASE)


class VideoError(RuntimeError):
    """Foydalanuvchiga tushunarli video yuklash/qayta ishlash xatosi."""


def extract_video_url(text: str) -> tuple[str | None, str]:
    """Matndan birinchi video havolasini va qolgan izoh matnini ajratadi."""
    if not text:
        return None, ""
    m = URL_RE.search(text)
    if not m:
        return None, text.strip()
    url = m.group(0).rstrip(".,);!?")
    rest = (text[: m.start()] + " " + text[m.end() :]).strip()
    rest = re.sub(r"\s{2,}", " ", rest)
    return url, rest


def classify_url(url: str) -> str:
    host = (urlparse(url).netloc or "").lower()
    if "tiktok.com" in host:
        return "tiktok_url"
    if "instagram.com" in host or "instagr.am" in host:
        return "instagram_url"
    return "direct_url"


def _get_ffmpeg_exe() -> str | None:
    exe = shutil.which("ffmpeg")
    if exe:
        return exe
    try:
        import imageio_ffmpeg  # type: ignore

        return imageio_ffmpeg.get_ffmpeg_exe()
    except Exception:
        return None


def _get_ffprobe_exe() -> str | None:
    exe = shutil.which("ffprobe")
    if exe:
        return exe
    ff = _get_ffmpeg_exe()
    if ff:
        cand = Path(ff).with_name("ffprobe")
        if cand.is_file():
            return str(cand)
    return None


def _has_curl_cffi() -> bool:
    try:
        import curl_cffi  # noqa: F401

        return True
    except Exception:
        return False


class TempMediaRegistry:
    """Vaqtinchalik /tmp video fayllarni token orqali Flaskdan uzatish va tozalash."""

    def __init__(self, base_dir: Path = TEMP_MEDIA_DIR, ttl_sec: int = TEMP_FILE_TTL_SEC) -> None:
        self.base_dir = Path(base_dir)
        self.ttl_sec = ttl_sec
        self._lock = threading.RLock()
        self._files: dict[str, dict[str, Any]] = {}
        self.base_dir.mkdir(parents=True, exist_ok=True)
        self.purge_all_orphans()

    def register(self, file_path: Path) -> str:
        token = secrets.token_urlsafe(18)
        now = time.time()
        with self._lock:
            self._files[token] = {
                "path": Path(file_path),
                "created_at": now,
                "expires_at": now + self.ttl_sec,
            }
        return token

    def resolve(self, token: str) -> Path | None:
        clean = (token or "").removesuffix(".mp4").strip()
        with self._lock:
            rec = self._files.get(clean)
            if not rec:
                return None
            if time.time() > float(rec["expires_at"]):
                self.release(clean)
                return None
            path = Path(rec["path"])
            return path if path.is_file() else None

    def release(self, token: str) -> None:
        clean = (token or "").removesuffix(".mp4").strip()
        with self._lock:
            rec = self._files.pop(clean, None)
        if rec:
            _safe_unlink(Path(rec["path"]))

    def cleanup_expired(self) -> int:
        now = time.time()
        with self._lock:
            expired = [tok for tok, rec in self._files.items() if now > float(rec["expires_at"])]
        for tok in expired:
            self.release(tok)
        return len(expired)

    def purge_all_orphans(self) -> int:
        removed = 0
        if not self.base_dir.exists():
            return 0
        now = time.time()
        with self._lock:
            tracked = {str(Path(r["path"]).resolve()) for r in self._files.values()}
        for f in self.base_dir.iterdir():
            if f.is_file():
                try:
                    resolved = str(f.resolve())
                    if resolved not in tracked and (now - f.stat().st_mtime) > 120:
                        f.unlink()
                        removed += 1
                except Exception:
                    pass
        return removed

    def disk_usage_mb(self) -> float:
        total = 0
        if self.base_dir.exists():
            for f in self.base_dir.iterdir():
                if f.is_file():
                    try:
                        total += f.stat().st_size
                    except Exception:
                        pass
        return round(total / (1024 * 1024), 2)


def _safe_unlink(path: Path | None) -> None:
    if path and path.exists():
        try:
            path.unlink()
        except Exception as e:
            log.debug("Faylni o'chirishda xato (%s): %s", path, e)


def _probe_video(path: Path) -> dict[str, Any]:
    ffprobe = _get_ffprobe_exe()
    if ffprobe:
        try:
            proc = subprocess.run(
                [
                    ffprobe,
                    "-v",
                    "quiet",
                    "-print_format",
                    "json",
                    "-show_streams",
                    "-show_format",
                    str(path),
                ],
                capture_output=True,
                text=True,
                timeout=20,
                check=False,
            )
            data = json.loads(proc.stdout or "{}")
            streams = data.get("streams") or []
            vstream = next((s for s in streams if s.get("codec_type") == "video"), {})
            astream = next((s for s in streams if s.get("codec_type") == "audio"), None)
            fmt = data.get("format") or {}
            return {
                "width": int(vstream.get("width") or 0),
                "height": int(vstream.get("height") or 0),
                "duration": float(fmt.get("duration") or vstream.get("duration") or 0.0),
                "has_audio": astream is not None,
                "vcodec": str(vstream.get("codec_name") or ""),
            }
        except Exception as e:
            log.warning("ffprobe tekshiruv xatosi: %s", e)

    # ffprobe bo'lmasa (masalan imageio-ffmpeg da faqat ffmpeg bo'lsa) ffmpeg -i dan o'qiymiz
    ffmpeg = _get_ffmpeg_exe()
    if not ffmpeg:
        return {"width": 0, "height": 0, "duration": 0.0, "has_audio": True, "vcodec": ""}
    try:
        proc = subprocess.run(
            [ffmpeg, "-i", str(path)],
            capture_output=True,
            text=True,
            timeout=15,
            check=False,
        )
        stderr = proc.stderr or ""
        w, h = 0, 0
        m_dim = re.search(r"Video:.*?,\s*(\d{2,5})x(\d{2,5})", stderr)
        if m_dim:
            w, h = int(m_dim.group(1)), int(m_dim.group(2))
        has_audio = "Audio:" in stderr
        vcodec = "h264" if "Video: h264" in stderr else ""
        return {"width": w, "height": h, "duration": 0.0, "has_audio": has_audio, "vcodec": vcodec}
    except Exception:
        return {"width": 0, "height": 0, "duration": 0.0, "has_audio": True, "vcodec": ""}


def _stream_download(url: str, dest_path: Path, headers: dict[str, str] | None = None) -> Path:
    hdrs = {"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"}
    if headers:
        hdrs.update(headers)
    with requests.get(url, stream=True, timeout=(15, 60), headers=hdrs) as r:
        r.raise_for_status()
        limit = MAX_VIDEO_MB_LINK * 1024 * 1024
        written = 0
        with open(dest_path, "wb") as f:
            for chunk in r.iter_content(chunk_size=1024 * 256):
                if not chunk:
                    continue
                written += len(chunk)
                if written > limit:
                    raise VideoError(f"Video hajmi {MAX_VIDEO_MB_LINK} MB dan oshib ketdi.")
                f.write(chunk)
    if not dest_path.is_file() or dest_path.stat().st_size < 1024:
        raise VideoError("Yuklangan fayl bo'sh yoki video emas.")
    return dest_path


def download_telegram_video(bot_token: str, file_id: str, dest_path: Path) -> Path:
    """Telegram Bot API orqali videoni vaqtinchalik faylga yuklaydi (20 MB gacha)."""
    api_base = f"https://api.telegram.org/bot{bot_token}"
    resp = requests.get(f"{api_base}/getFile", params={"file_id": file_id}, timeout=20)
    data = resp.json()
    if not data.get("ok"):
        desc = str(data.get("description") or "Noma'lum xato")
        if "too big" in desc.lower():
            raise VideoError(
                f"Video hajmi {MAX_VIDEO_MB_TELEGRAM} MB dan katta — Telegram bot API bundan kattasini "
                "to'g'ridan-to'g'ri yuklay olmaydi. Kattaroq video uchun ochiq MP4/TikTok havola yuboring."
            )
        raise VideoError(f"Telegram faylini olishda xato: {desc}")

    file_path = data["result"]["file_path"]
    file_size = int(data["result"].get("file_size") or 0)
    if file_size > MAX_VIDEO_MB_TELEGRAM * 1024 * 1024:
        raise VideoError(f"Telegram video hajmi {MAX_VIDEO_MB_TELEGRAM} MB limitidan katta.")

    dl_url = f"https://api.telegram.org/file/bot{bot_token}/{file_path}"
    return _stream_download(dl_url, dest_path)


def _resolve_redirect_url(url: str) -> str:
    """Instagram /share/ va qisqa TikTok havolalarini to'liq manzilga ochadi."""
    try:
        r = requests.get(
            url,
            allow_redirects=True,
            timeout=15,
            stream=True,
            headers={"User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 Chrome/131.0.0.0 Safari/537.36"},
        )
        final_url = str(r.url or url)
        r.close()
        parsed = urlparse(final_url)
        if "instagram.com" in parsed.netloc.lower() and any(p in parsed.path for p in ("/reel/", "/p/", "/tv/")):
            # Tracking parametrlarini tozalaymiz (?gwpx=..., ?igsh=...)
            return urlunparse((parsed.scheme, parsed.netloc, parsed.path, "", "", ""))
        return final_url
    except Exception:
        return url


def _download_tiktok_via_tikwm(url: str, dest_path: Path) -> Path:
    """TikTok 10231/IP blokida TikWM ochiq HD API orqali suvsiz (no-watermark) yuklash."""
    resp = requests.get(
        "https://www.tikwm.com/api/",
        params={"url": url, "hd": 1},
        timeout=20,
        headers={"User-Agent": "Mozilla/5.0"},
    )
    resp.raise_for_status()
    payload = resp.json()
    if payload.get("code") != 0 or not isinstance(payload.get("data"), dict):
        raise VideoError(f"TikWM API rad etdi: {payload.get('msg') or 'noma’lum xato'}")

    data = payload["data"]
    dl = str(data.get("hdplay") or data.get("play") or data.get("wmplay") or "").strip()
    if not dl:
        raise VideoError("TikWM javobida video havolasi topilmadi.")
    if dl.startswith("/"):
        dl = f"https://www.tikwm.com{dl}"
    return _stream_download(dl, dest_path)


def _run_ytdlp(url: str, dest_path: Path, impersonate: bool = False) -> Path | None:
    out_tpl = str(dest_path.with_suffix("")) + ".%(ext)s"
    cmd = [
        "yt-dlp",
        "--no-playlist",
        "--no-warnings",
        "--max-filesize",
        f"{MAX_VIDEO_MB_LINK}M",
        "--socket-timeout",
        "20",
        "--retries",
        "2",
        "-f",
        "bv*[ext=mp4]+ba[ext=m4a]/b[ext=mp4]/b",
        "--merge-output-format",
        "mp4",
        "-o",
        out_tpl,
    ]
    ffmpeg = _get_ffmpeg_exe()
    if ffmpeg:
        cmd.extend(["--ffmpeg-location", ffmpeg])
    if impersonate:
        cmd.extend(["--impersonate", "chrome"])
    cookies_file = Path("cookies.txt")
    if cookies_file.is_file():
        cmd.extend(["--cookies", str(cookies_file)])
    cmd.append(url)

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=90, check=False)
    if proc.returncode == 0:
        candidates = sorted(dest_path.parent.glob(f"{dest_path.stem}.*"))
        for c in candidates:
            if c.is_file() and c.suffix.lower() in {".mp4", ".mkv", ".mov", ".webm"}:
                if c != dest_path:
                    c.replace(dest_path)
                return dest_path
    err = (proc.stderr or proc.stdout or "").strip()
    raise VideoError(err[:260] or "yt-dlp video topa olmadi")


def download_from_url(url: str, dest_path: Path) -> Path:
    """TikTok, Instagram yoki to'g'ridan-to'g'ri video URL dan yuklab oladi."""
    kind = classify_url(url)
    if kind == "direct_url" and any(url.lower().split("?")[0].endswith(ext) for ext in (".mp4", ".mov", ".m4v")):
        return _stream_download(url, dest_path)

    resolved_url = _resolve_redirect_url(url)
    kind = classify_url(resolved_url)

    last_err = ""
    # 1. curl_cffi bo'lsa --impersonate chrome bilan urinib ko'ramiz
    if _has_curl_cffi():
        try:
            res = _run_ytdlp(resolved_url, dest_path, impersonate=True)
            if res:
                return res
        except Exception as e:
            last_err = str(e)
            log.info("yt-dlp (--impersonate) xatosi: %s", last_err[:150])

    # 2. Standart yt-dlp
    try:
        res = _run_ytdlp(resolved_url, dest_path, impersonate=False)
        if res:
            return res
    except Exception as e:
        last_err = str(e)
        log.info("yt-dlp standart xatosi: %s", last_err[:150])

    # 3. TikTok bo'lsa — TikWM HD API zaxira yo'li (10231 bloklarini aylanib o'tmay, rasmiy ochiq API orqali)
    if kind == "tiktok_url":
        try:
            log.info("TikTok uchun TikWM zaxira yuklovchiga o'tilmoqda...")
            return _download_tiktok_via_tikwm(resolved_url, dest_path)
        except Exception as e2:
            last_err = f"{last_err} | TikWM: {e2}"

    low = last_err.lower()
    if "login required" in low or "rate-limit" in low or "cookies" in low or "empty media" in low:
        raise VideoError(
            "Instagram/TikTok server IP manzilini chekladi yoki login so'radi. "
            "Videoni telefoningizga saqlab, Telegramga to'g'ridan-to'g'ri fayl sifatida yuboring."
        )
    if "captcha" in low or "challenge" in low:
        raise VideoError("Sayt bot tekshiruvini (CAPTCHA) so'radi — videoni fayl sifatida yuboring.")
    raise VideoError(f"Havoladan videoni yuklab bo'lmadi: {last_err[:220]}")


def process_video_hdr(
    raw_path: Path,
    out_path: Path,
    hdr_mode: str = "hdr_boost",
    smart_vertical_frame: bool = True,
    target_fps: int = 30,
) -> Path:
    """Videoni Render Free (512MB RAM) ga moslab HDR 1080p MP4 formatga o'tkazadi."""
    ffmpeg = _get_ffmpeg_exe()
    if not ffmpeg:
        log.warning("ffmpeg topilmadi — video asl holicha uzatiladi.")
        shutil.copy2(raw_path, out_path)
        return out_path

    info = _probe_video(raw_path)
    w = int(info.get("width") or 0)
    h = int(info.get("height") or 0)
    has_audio = bool(info.get("has_audio"))
    fps = 60 if int(target_fps) >= 50 else 30

    if hdr_mode == "original":
        if info.get("vcodec") == "h264" and raw_path.suffix.lower() == ".mp4":
            cmd = [ffmpeg, "-y", "-i", str(raw_path), "-c", "copy", "-movflags", "+faststart", str(out_path)]
            res = subprocess.run(cmd, capture_output=True, text=True, timeout=60, check=False)
            if res.returncode == 0 and out_path.is_file():
                return out_path
        shutil.copy2(raw_path, out_path)
        return out_path

    is_near_vertical = (w > 0 and h > 0 and (h / max(1, w)) >= 1.45)

    grade = (
        "eq=contrast=1.10:brightness=0.02:saturation=1.22:gamma=1.03,unsharp=5:5:0.7:3:3:0.3"
        if hdr_mode == "hdr_boost"
        else "eq=contrast=1.07:brightness=0.01:saturation=1.14:gamma=0.98,unsharp=3:3:0.5:3:3:0.3"
    )

    # Low-RAM Blur: fonni 270x480 ga kichraytirib blur qilib keyin 1080x1920 ga ko'taramiz (16x kam RAM!)
    if smart_vertical_frame and not is_near_vertical and w > 0 and h > 0:
        vf = (
            f"split[bg][fg];"
            f"[bg]scale=270:480:force_original_aspect_ratio=increase,crop=270:480,boxblur=8:2,"
            f"scale=1080:1920:flags=bilinear[b];"
            f"[fg]scale=1080:1920:force_original_aspect_ratio=decrease,{grade}[f];"
            f"[b][f]overlay=(W-w)/2:(H-h)/2,fps={fps},format=yuv420p,setsar=1"
        )
    else:
        vf = (
            f"scale=1080:1920:force_original_aspect_ratio=decrease,"
            f"pad=1080:1920:(ow-iw)/2:(oh-ih)/2:black,"
            f"{grade},fps={fps},format=yuv420p,setsar=1"
        )

    cmd = [
        ffmpeg,
        "-y",
        "-i",
        str(raw_path),
        "-vf",
        vf,
        "-c:v",
        "libx264",
        "-profile:v",
        "high",
        "-level",
        "4.1",
        "-crf",
        "19" if hdr_mode == "hdr_boost" else "18",
        "-maxrate",
        "6M",
        "-bufsize",
        "8M",
        "-preset",
        "veryfast",
        "-threads",
        "1",
        "-rc-lookahead",
        "10",
    ]

    if has_audio:
        cmd.extend(["-c:a", "aac", "-b:a", "192k", "-ar", "48000"])
    else:
        cmd.append("-an")

    cmd.extend(["-movflags", "+faststart", str(out_path)])

    proc = subprocess.run(cmd, capture_output=True, text=True, timeout=150, check=False)
    if proc.returncode != 0 or not out_path.is_file():
        err = (proc.stderr or "")[-250:]
        log.warning("FFmpeg HDR xato (code=%s), original MP4 ga qaytilmoqda: %s", proc.returncode, err)
        if raw_path.suffix.lower() == ".mp4" and raw_path.is_file():
            shutil.copy2(raw_path, out_path)
            return out_path
        raise VideoError(f"FFmpeg HDR qayta ishlashda xato: {err}")
    return out_path


def prepare_media_for_publish(
    bot_token: str,
    item: dict[str, Any],
    settings: dict[str, Any],
    registry: TempMediaRegistry,
    progress_cb: Callable[[str], None] | None = None,
) -> tuple[str, Path]:
    """Video manbasini yuklaydi, HDR formatlaydi va TempMediaRegistry tokeni qaytaradi."""
    registry.cleanup_expired()
    job_tag = f"{item.get('id', 'vid')}_{secrets.token_hex(3)}"
    raw_path = registry.base_dir / f"{job_tag}_raw.mp4"
    out_path = registry.base_dir / f"{job_tag}_hdr.mp4"

    try:
        src_type = str(item.get("source_type") or "direct_url")
        src_ref = str(item.get("source_ref") or "").strip()
        if not src_ref:
            raise VideoError("Video manbasi bo'sh!")

        if progress_cb:
            progress_cb("⬇️ 1/3: Video yuklab olinmoqda...")

        if src_type == "telegram_file":
            download_telegram_video(bot_token, src_ref, raw_path)
        else:
            download_from_url(src_ref, raw_path)

        hdr_mode = str(item.get("hdr_mode") or "inherit")
        if hdr_mode == "inherit":
            hdr_mode = str(settings.get("hdr_mode") or "hdr_boost")

        if progress_cb:
            label = "✨ 2/3: HDR sifatga keltirilmoqda..." if hdr_mode != "original" else "⚡ 2/3: Video tayyorlanmoqda..."
            progress_cb(label)

        process_video_hdr(
            raw_path=raw_path,
            out_path=out_path,
            hdr_mode=hdr_mode,
            smart_vertical_frame=bool(settings.get("smart_vertical_frame", True)),
            target_fps=int(settings.get("target_fps") or 30),
        )
        token = registry.register(out_path)
        return token, out_path
    except Exception:
        _safe_unlink(out_path)
        raise
    finally:
        _safe_unlink(raw_path)
