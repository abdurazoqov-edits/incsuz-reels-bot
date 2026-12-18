# ============================================================================
# Muallif / Asoschi: Abdurazokov (@incsuz)
# ============================================================================
from __future__ import annotations

import json
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import config
from content_engine import build_post_caption, generate_comment_reply, pick_rotating_hashtags
from firebase_db import FirebaseDB
from instagram_client import InstagramClient, JobBroker
from scheduler_worker import ReelsAutomationEngine
from video_processor import TempMediaRegistry, classify_url, extract_video_url
from web import create_flask_app


class TestContentAndUrls(unittest.TestCase):
    def test_extract_and_classify_urls(self) -> None:
        url, rest = extract_video_url("Zo'r video https://vt.tiktok.com/ZS12345/ ko'ring!")
        self.assertEqual(url, "https://vt.tiktok.com/ZS12345/")
        self.assertEqual(rest, "Zo'r video ko'ring!")
        self.assertEqual(classify_url(url), "tiktok_url")

        ig_url, rest2 = extract_video_url("https://www.instagram.com/reel/ABC123/?igsh=1")
        self.assertEqual(classify_url(ig_url), "instagram_url")
        self.assertEqual(rest2, "")

    def test_caption_modes_and_rotating_hashtags(self) -> None:
        db = FirebaseDB(base_url="")
        db.update_settings(caption_mode="auto", active_niche="romantic", hashtag_count=6)

        cap1, tags1 = build_post_caption(db, item={"title": "Kuz oqshomi"})
        self.assertTrue(len(cap1) > 10)
        self.assertEqual(len(tags1), 6)

        # Bo'sh (tashlab ketish) rejimi
        cap_empty, tags_empty = build_post_caption(db, item={"caption_mode": "empty"})
        self.assertEqual(cap_empty, "")
        self.assertEqual(tags_empty, [])

        # Qo'lda izoh + avtomatik hashtaglar
        cap_manual, tags_manual = build_post_caption(
            db,
            item={"caption_mode": "manual_plus_auto", "custom_caption": "Mening izohim", "custom_hashtags": "#incsuz"},
        )
        self.assertTrue(cap_manual.startswith("Mening izohim"))
        self.assertIn("#incsuz", tags_manual)

        # Faqat qo'lda izoh
        cap_only, tags_only = build_post_caption(
            db,
            item={"caption_mode": "manual_only", "custom_caption": "Faqat shu matn"},
        )
        self.assertEqual(cap_only, "Faqat shu matn")
        self.assertEqual(tags_only, [])

    def test_hashtag_rotation_avoids_immediate_repeats(self) -> None:
        db = FirebaseDB(base_url="")
        first = pick_rotating_hashtags(db, niche="mixed", count=5)
        db.record_post_result(ok=True, title="t1", source_type="direct_url", used_hashtags=first)
        second = pick_rotating_hashtags(db, niche="mixed", count=5)
        self.assertEqual(len(second), 5)
        self.assertNotEqual(set(t.lower() for t in first), set(t.lower() for t in second))

    def test_comment_reply_keyword_and_default(self) -> None:
        db = FirebaseDB(base_url="")
        r1 = generate_comment_reply(db, "Assalomu alaykum zo'r ekan!", "user1")
        self.assertIn("Assalomu", r1)
        r2 = generate_comment_reply(db, "random text xyz", "user2")
        self.assertTrue(len(r2) > 5)


class TestFirebaseQueueAndSchedule(unittest.TestCase):
    def test_queue_priority_and_delete(self) -> None:
        db = FirebaseDB(base_url="")
        a = db.add_queue_item("tiktok_url", "https://tiktok.com/1", title="Video A")
        b = db.add_queue_item("telegram_file", "FILE_123", title="Video B")
        self.assertEqual([x["id"] for x in db.get_queue()], [a["id"], b["id"]])

        db.move_queue_item_top(b["id"])
        self.assertEqual([x["id"] for x in db.get_queue()], [b["id"], a["id"]])

        self.assertTrue(db.delete_queue_item(b["id"]))
        self.assertEqual([x["id"] for x in db.get_queue()], [a["id"]])

    def test_schedule_active_hours_rollover(self) -> None:
        from datetime import datetime

        db = FirebaseDB(base_url="")
        db.update_settings(
            schedule_mode="interval",
            interval_minutes=60,
            active_start_hour=8,
            active_end_hour=22,
            timezone="Asia/Tashkent",
        )
        tz = config.get_tz("Asia/Tashkent")
        ts_2230 = int(datetime(2026, 12, 18, 22, 30, 0, tzinfo=tz).timestamp())
        nxt = db.recalculate_next_post(from_ts=ts_2230)
        self.assertGreater(nxt, ts_2230)
        # Interval 60m -> 23:30 (>= 22), shuning uchun ertasi kuni 08:00 ga o'tadi
        dt = datetime.fromtimestamp(nxt, tz=tz)
        self.assertEqual(dt.hour, 8)
        self.assertEqual(dt.minute, 0)

    def test_register_handlers_and_callback_lengths(self) -> None:
        import telebot
        from bot_handlers import register_handlers

        with tempfile.TemporaryDirectory() as tmp:
            reg = TempMediaRegistry(Path(tmp), ttl_sec=60)
            db = FirebaseDB(base_url="")
            item = db.add_queue_item("telegram_file", "FILE_1", title="Test")
            broker = JobBroker()
            ig = InstagramClient(db=db, broker=broker)
            engine = ReelsAutomationEngine(db=db, registry=reg, ig=ig, bot_token="123:ABC")
            bot = telebot.TeleBot("123:ABC", threaded=False)
            register_handlers(bot=bot, db=db, registry=reg, ig=ig, engine=engine)
            self.assertTrue(len(f"q:mode:{item['id']}".encode("utf-8")) <= 64)


class TestTempMediaAndWeb(unittest.TestCase):
    def test_temp_registry_and_flask_routes(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = TempMediaRegistry(Path(tmp), ttl_sec=60)
            sample = Path(tmp) / "test_hdr.mp4"
            sample.write_bytes(b"FAKE_MP4_DATA_12345")
            tok = reg.register(sample)

            db = FirebaseDB(base_url="")
            broker = JobBroker()
            app = create_flask_app(db=db, registry=reg, broker=broker)
            client = app.test_client()

            h = client.get("/health")
            self.assertEqual(h.status_code, 200)
            self.assertEqual(h.get_json()["status"], "ok")

            m = client.get(f"/media/{tok}.mp4")
            self.assertEqual(m.status_code, 200)
            self.assertEqual(m.data, b"FAKE_MP4_DATA_12345")
            m.close()

            # Wrong secret -> 403
            bad_cb = client.post("/api/zapier-callback", json={"secret": "wrong", "job_id": "j1"})
            self.assertEqual(bad_cb.status_code, 403)

            # Valid secret resolves job and releases temp media
            broker.register("j1", meta={"media_token": tok})
            good_cb = client.post(
                "/api/zapier-callback",
                json={"secret": config.APP_SECRET, "job_id": "j1", "ok": True, "post_id": "p99"},
            )
            self.assertEqual(good_cb.status_code, 200)
            self.assertIsNone(reg.resolve(tok))
            self.assertFalse(sample.exists())
            self.assertEqual(reg.disk_usage_mb(), 0.0)


class TestPublisherAndAutoReply(unittest.TestCase):
    @patch("scheduler_worker.prepare_media_for_publish")
    def test_publish_item_success_and_cleanup(self, mock_prep: MagicMock) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = TempMediaRegistry(Path(tmp), ttl_sec=60)
            fake_out = Path(tmp) / "out.mp4"
            fake_out.write_bytes(b"MP4")
            tok = reg.register(fake_out)
            mock_prep.return_value = (tok, fake_out)

            db = FirebaseDB(base_url="")
            db.update_settings(
                public_base_url="https://example.onrender.com",
                ig_access_token="TEST_TOKEN",
            )
            item = db.add_queue_item("tiktok_url", "https://tiktok.com/@a/video/1", title="Test Reel")

            ig = MagicMock(spec=InstagramClient)
            ig.connection_mode.return_value = "meta_api"
            ig.publish_reel.return_value = {
                "ok": True,
                "post_id": "12345",
                "permalink": "https://instagram.com/reel/XYZ",
                "mode": "meta_api",
            }

            engine = ReelsAutomationEngine(db=db, registry=reg, ig=ig, bot_token="TEST")
            res = engine.publish_item(item["id"], manual=True)
            self.assertTrue(res["ok"])
            self.assertEqual(res["post_id"], "12345")
            self.assertEqual(len(db.get_queue()), 0)
            self.assertEqual(db.get_stats()["total_posted"], 1)
            self.assertFalse(fake_out.exists())

    def test_autoreply_skips_own_and_duplicates(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            reg = TempMediaRegistry(Path(tmp), ttl_sec=60)
            db = FirebaseDB(base_url="")
            db.update_settings(ig_username="incsuz", ig_access_token="TEST_TOKEN")

            ig = MagicMock(spec=InstagramClient)
            ig.connection_mode.return_value = "meta_api"
            ig.fetch_recent_comments.return_value = {
                "ok": True,
                "posts": [
                    {
                        "id": "m1",
                        "caption": "Romantik video",
                        "comments": {
                            "data": [
                                {"id": "c1", "text": "Salom!", "username": "fan_1"},
                                {"id": "c2", "text": "O'zimning komment", "username": "incsuz"},
                            ]
                        },
                    }
                ],
            }

            engine = ReelsAutomationEngine(db=db, registry=reg, ig=ig, bot_token="TEST")
            first = engine.check_and_reply_comments()
            self.assertEqual(first["replied"], 1)
            ig.reply_to_comment.assert_called_once()

            # Ikkinchi marta c1 ga qayta javob bermasligi kerak
            second = engine.check_and_reply_comments()
            self.assertEqual(second["replied"], 0)

    def test_multi_draft_isolation_and_crash_recovery(self) -> None:
        db = FirebaseDB(base_url="")
        d1 = db.save_pending_draft({"source_type": "telegram_file", "source_ref": "F1", "title": "Birinchi"})
        d2 = db.save_pending_draft({"source_type": "instagram_url", "source_ref": "https://instagram.com/reel/1", "title": "Ikkinchi"})
        self.assertNotEqual(d1, d2)
        self.assertEqual(db.get_pending_draft(d1)["title"], "Birinchi")
        self.assertEqual(db.pop_pending_draft(d2)["title"], "Ikkinchi")
        self.assertIsNone(db.get_pending_draft(d2))

        # Crash recovery: attempts >= 3 publishing -> failed; attempts < 3 publishing -> pending
        db_rec = FirebaseDB(base_url="https://mock-firebase.local")
        fake_root = {
            "settings": {},
            "queue": {
                "q_stuck": {"id": "q_stuck", "status": "publishing", "attempts": 4, "source_ref": "u1"},
                "q_retry": {"id": "q_retry", "status": "publishing", "attempts": 1, "source_ref": "u2"},
            },
        }
        with patch.object(db_rec, "_req", return_value=fake_root), patch.object(db_rec, "_safe_write", return_value=True):
            db_rec.connect()
        self.assertEqual(db_rec.get_queue_item("q_stuck")["status"], "failed")
        self.assertEqual(db_rec.get_queue_item("q_retry")["status"], "pending")

    @patch("video_processor._download_tiktok_via_tikwm")
    @patch("video_processor._run_ytdlp", side_effect=RuntimeError("status code 10231"))
    @patch("video_processor._resolve_redirect_url", side_effect=lambda u: u)
    def test_tiktok_10231_falls_back_to_tikwm(self, _res: MagicMock, _yt: MagicMock, mock_tikwm: MagicMock) -> None:
        from video_processor import download_from_url

        with tempfile.TemporaryDirectory() as tmp:
            dest = Path(tmp) / "vid.mp4"
            mock_tikwm.return_value = dest
            out = download_from_url("https://www.tiktok.com/@a/video/7720243873250823463", dest)
            self.assertEqual(out, dest)
            mock_tikwm.assert_called_once()


if __name__ == "__main__":
    unittest.main()
