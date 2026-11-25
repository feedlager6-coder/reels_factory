import datetime
import io
import os
import time
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

from modules.config import PROJECT_ROOT, cleanup_volume_storage
from modules.collector import is_account_configured, pick_next_account
from modules.bot_control import (
    get_bot,
    close_bot,
    get_main_reply_keyboard,
    get_settings_view,
    sync_and_get_accounts,
)
from modules.studio_ui import app


class TestAuditFixes(unittest.TestCase):
    def test_pick_next_account_skips_unconfigured(self):
        cfg = {
            "accounts": {
                "acc1": {
                    "credentials": {
                        "ig_user_id": "123456789",
                        "access_token": "EAAB1234567890",
                    }
                },
                "acc2": {
                    "credentials": {
                        "ig_user_id": "",
                        "access_token": "",
                    }
                },
                "acc3_paused": {
                    "credentials": {
                        "ig_user_id": "987654321",
                        "access_token": "EAAB9876543210",
                    }
                },
            }
        }
        self.assertTrue(is_account_configured("acc1", cfg))
        self.assertFalse(is_account_configured("acc2", cfg))
        self.assertTrue(is_account_configured("acc3_paused", cfg))

        # Mock database get_account_state so acc3_paused is paused
        with patch("modules.collector.get_account_state") as mock_state:
            def state_side_effect(acc):
                if acc == "acc3_paused":
                    return {"is_paused": 1}
                return {"is_paused": 0}

            mock_state.side_effect = state_side_effect

            # Calling pick_next_account multiple times must strictly pick acc1
            for _ in range(5):
                picked = pick_next_account(cfg)
                self.assertEqual(picked, "acc1")

    def test_basic_auth_middleware_blocks_user_agent_spoofing(self):
        os.environ["STUDIO_USER"] = "testadmin"
        os.environ["STUDIO_PASSWORD"] = "secret123"

        client = TestClient(app, raise_server_exceptions=False)

        # 1. Attacker tries to bypass auth by sending User-Agent: Meta or Railway
        resp_meta = client.get("/api/config", headers={"User-Agent": "Meta"})
        self.assertEqual(resp_meta.status_code, 401)

        resp_railway = client.get("/api/config", headers={"User-Agent": "Railway"})
        self.assertEqual(resp_railway.status_code, 401)

        resp_fb = client.get("/api/config", headers={"User-Agent": "facebookexternalhit/1.1"})
        self.assertEqual(resp_fb.status_code, 401)

        # 2. Open endpoints (/health, /ping) must NOT require auth
        resp_health = client.get("/health")
        self.assertEqual(resp_health.status_code, 200)

        resp_ping = client.get("/ping")
        self.assertEqual(resp_ping.status_code, 200)

        # 3. OPTIONS and HEAD requests must pass through without auth (not 401)
        resp_options = client.options("/api/config", headers={"Origin": "http://localhost", "Access-Control-Request-Method": "GET"})
        self.assertNotEqual(resp_options.status_code, 401)

        resp_head = client.head("/health")
        self.assertEqual(resp_head.status_code, 200)

        # 4. Valid credentials succeed
        import base64
        valid_auth = base64.b64encode(b"testadmin:secret123").decode("ascii")
        resp_auth = client.get("/api/config", headers={"Authorization": f"Basic {valid_auth}"})
        self.assertEqual(resp_auth.status_code, 200)

    def test_cleanup_volume_storage_preserves_test_reels(self):
        rendered_dir = PROJECT_ROOT / "data" / "rendered"
        rendered_dir.mkdir(parents=True, exist_ok=True)

        reels = [
            rendered_dir / "test_reel_1.mp4",
            rendered_dir / "test_reel_2.mp4",
            rendered_dir / "test_reel_3.mp4",
        ]
        old_time = time.time() - 1500
        for r in reels:
            r.write_bytes(b"x" * 1024)
            os.utime(r, (old_time, old_time))

        try:
            with patch("modules.database.get_db_connection") as mock_conn:
                mock_db = MagicMock()
                mock_db.execute.return_value.fetchall.return_value = []
                mock_conn.return_value.__enter__.return_value = mock_db

                cleanup_volume_storage()

                # All 3 latest test_reel files must be preserved!
                for r in reels:
                    self.assertTrue(r.exists(), f"Test reel {r.name} was deleted by cleanup!")
        finally:
            for r in reels:
                r.unlink(missing_ok=True)

    def test_bot_control_singleton_and_helpers(self):
        # 1. Reply keyboard structure (2x2)
        kb = get_main_reply_keyboard()
        self.assertEqual(len(kb.keyboard), 2)
        self.assertEqual(len(kb.keyboard[0]), 2)
        self.assertEqual(len(kb.keyboard[1]), 2)
        self.assertEqual(kb.keyboard[0][0].text, "📊 Статус")
        self.assertEqual(kb.keyboard[0][1].text, "🎬 На проверке")
        self.assertEqual(kb.keyboard[1][0].text, "📅 Очередь")
        self.assertEqual(kb.keyboard[1][1].text, "⚙️ Управление")

        # 2. Settings view generates cleanly
        text, ikb = get_settings_view()
        self.assertIn("Панель управления Reels Factory", text)
        callback_datas = [b.callback_data for row in ikb.inline_keyboard for b in row]
        self.assertIn("toggle_autopilot_quick", callback_datas)
        self.assertIn("menu_channels", callback_datas)
        self.assertIn("refresh_status", callback_datas)

        # 3. get_bot singleton
        with patch.dict(os.environ, {"BOT_TOKEN": "123456:ABC-DEF1234ghIkl-zyx57W2v1u123ew11"}):
            import modules.bot_control as bc
            bc._bot_instance = None
            bot1 = bc.get_bot()
            bot2 = bc.get_bot()
            self.assertIsNotNone(bot1)
            self.assertIs(bot1, bot2)
            bc._bot_instance = None

    def test_seen_sources_persists_across_clear_history(self):
        import gc
        import tempfile
        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            from modules.database import init_db, get_db_connection, add_video, clear_history, exists_source_key
            init_db(temp_db)

            # Verify journal mode is delete
            with get_db_connection(temp_db) as conn:
                mode = conn.execute("PRAGMA journal_mode;").fetchone()[0]
                self.assertEqual(mode.lower(), "delete")

            # Add a video with a unique source_key
            vid_id = add_video("test_source_unique_123", raw_path="test.mp4", db_path=temp_db)
            self.assertIsNotNone(vid_id)
            self.assertTrue(exists_source_key("test_source_unique_123", db_path=temp_db))

            # Mark as REJECTED so clear_history can remove it from videos table
            with get_db_connection(temp_db) as conn:
                conn.execute("UPDATE videos SET status = 'REJECTED' WHERE id = ?", (vid_id,))
                conn.commit()

            # Clear history
            res = clear_history(db_path=temp_db)
            self.assertEqual(res.get("REJECTED", 0), 1)

            # Video row is gone from videos
            with get_db_connection(temp_db) as conn:
                row = conn.execute("SELECT * FROM videos WHERE id = ?", (vid_id,)).fetchone()
                self.assertIsNone(row)

            # BUT exists_source_key MUST still return True because of seen_sources!
            self.assertTrue(exists_source_key("test_source_unique_123", db_path=temp_db))
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    def test_renderer_bitrate_and_crf_settings(self):
        from modules.renderer import render_reel
        with patch("subprocess.run") as mock_run, \
             patch("modules.renderer.get_duration", return_value=10.0), \
             patch("modules.renderer.has_audio_stream", return_value=True), \
             patch("modules.renderer.measure_audio_loudness", return_value={"mean_volume": -20.0, "max_volume": -1.0}), \
             patch("pathlib.Path.exists", return_value=True):

            mock_proc = MagicMock()
            mock_proc.returncode = 0
            mock_proc.stdout = ""
            mock_proc.stderr = ""
            mock_run.return_value = mock_proc

            dummy_circle = Path("dummy_circle.mp4")
            dummy_bg = Path("dummy_bg.mp4")
            dummy_banner = Path("dummy_banner.mov")
            dummy_out = Path("dummy_out.mp4")

            render_reel(
                circle_path=dummy_circle,
                bg_path=dummy_bg,
                banner_alpha_path=dummy_banner,
                output_path=dummy_out,
            )

            self.assertTrue(mock_run.called)
            cmd = mock_run.call_args[0][0]
            cmd_str = " ".join(str(c) for c in cmd)

            self.assertIn("-crf 25", cmd_str)
            self.assertIn("-maxrate 4000k", cmd_str)
            self.assertIn("-bufsize 8000k", cmd_str)
            self.assertIn("-preset ultrafast", cmd_str)
            self.assertIn("-threads 1", cmd_str)

    def test_volume_breakdown_and_disk_view(self):
        from modules.config import get_volume_breakdown
        from modules.bot_control import get_disk_view

        vb = get_volume_breakdown()
        for key in ["used_mb", "free_mb", "total_mb", "used_pct", "rendered_mb", "raw_mb", "uploads_mb", "db_mb", "other_mb"]:
            self.assertIn(key, vb)

        text, kb = get_disk_view()
        self.assertIn("Состояние диска Volume", text)
        callback_datas = [b.callback_data for row in kb.inline_keyboard for b in row]
        self.assertIn("clean_disk_garbage", callback_datas)
        self.assertIn("clean_disk_all_queue", callback_datas)
        self.assertIn("open_settings", callback_datas)

    def test_channel_collection_enabled_default_false(self):
        from modules.config import load_config
        cfg = load_config()
        self.assertFalse(cfg.get("telegram", {}).get("channel_collection_enabled", True))

    def test_init_db_migrates_existing_source_keys(self):
        import gc
        import sqlite3
        import tempfile
        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            # Simulate legacy database with videos table and NO seen_sources table
            conn = sqlite3.connect(str(temp_db))
            conn.execute("""
                CREATE TABLE videos (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_key TEXT UNIQUE,
                    status TEXT NOT NULL,
                    created_at TEXT NOT NULL
                )
            """)
            conn.execute("INSERT INTO videos (source_key, status, created_at) VALUES ('legacy_src_99', 'POSTED', '2026-01-01T00:00:00Z')")
            conn.commit()
            conn.close()

            # Now call init_db
            from modules.database import init_db, exists_source_key
            init_db(temp_db)

            # Check that seen_sources now contains 'legacy_src_99'
            self.assertTrue(exists_source_key("legacy_src_99", db_path=temp_db))
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    def test_reschedule_overdue_videos(self):
        import gc
        import tempfile
        from datetime import datetime, timezone, timedelta
        from modules.database import init_db, add_video, update_video
        from modules.publisher import reschedule_overdue_videos, MSK_TZ

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            init_db(temp_db)
            cfg = {
                "accounts": {
                    "test_acc": {
                        "active_hours": "09:00-23:00",
                        "posts_per_day": 3,
                        "jitter_minutes": 5,
                    }
                }
            }

            now_utc = datetime.now(timezone.utc)
            v1 = add_video("src_overdue_1", raw_path="test1.mp4", account_name="test_acc", db_path=temp_db)
            v2 = add_video("src_overdue_2", raw_path="test2.mp4", account_name="test_acc", db_path=temp_db)
            v3 = add_video("src_overdue_3", raw_path="test3.mp4", account_name="test_acc", db_path=temp_db)

            update_video(v1, status="APPROVED", scheduled_at=(now_utc - timedelta(hours=2)).isoformat(), db_path=temp_db)
            update_video(v2, status="APPROVED", scheduled_at=(now_utc - timedelta(hours=1)).isoformat(), db_path=temp_db)
            update_video(v3, status="APPROVED", scheduled_at=(now_utc - timedelta(minutes=30)).isoformat(), db_path=temp_db)

            rescheduled = reschedule_overdue_videos("test_acc", cfg, min_overdue_minutes=10, db_path=temp_db)
            self.assertEqual(len(rescheduled), 3)

            for item in rescheduled:
                sched_dt = datetime.fromisoformat(item["scheduled_at"].replace("Z", "+00:00"))
                self.assertGreater(sched_dt, now_utc)

                dt_msk = sched_dt.astimezone(MSK_TZ)
                self.assertGreaterEqual(dt_msk.hour, 9)
                self.assertLess(dt_msk.hour, 23)
        finally:
            gc.collect()
            temp_db.unlink(missing_ok=True)

    def test_pause_resume_menu_and_db_state(self):
        import gc
        import tempfile
        from modules.database import init_db, init_account, set_account_paused, get_account_state

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            init_db(temp_db)
            init_account("brand_new_acc", db_path=temp_db)

            state = get_account_state("brand_new_acc", db_path=temp_db)
            self.assertFalse(bool(state.get("is_paused")))

            set_account_paused("brand_new_acc", True, reason="Manual pause", db_path=temp_db)
            state_paused = get_account_state("brand_new_acc", db_path=temp_db)
            self.assertTrue(bool(state_paused.get("is_paused")))
            self.assertEqual(state_paused.get("pause_reason"), "Manual pause")

            set_account_paused("brand_new_acc", False, db_path=temp_db)
            state_resumed = get_account_state("brand_new_acc", db_path=temp_db)
            self.assertFalse(bool(state_resumed.get("is_paused")))
            self.assertEqual(state_resumed.get("pause_reason", ""), "")
        finally:
            gc.collect()
            temp_db.unlink(missing_ok=True)

    def test_studio_get_index_headers_and_inputs(self):
        import base64
        valid_auth = base64.b64encode(b"testadmin:secret123").decode("ascii")
        client = TestClient(app, raise_server_exceptions=False)
        resp = client.get("/", headers={"Authorization": f"Basic {valid_auth}"})
        self.assertEqual(resp.status_code, 200)

        # 1. Cache-Control headers
        self.assertIn("no-store", resp.headers.get("cache-control", "").lower())
        self.assertIn("no-cache", resp.headers.get("cache-control", "").lower())

        # 2. Contains musicUploadInput, previewCircleInput, bgUploadInput, coverFileInput
        html_text = resp.text
        self.assertIn('id="musicUploadInput"', html_text)
        self.assertIn('id="previewCircleInput"', html_text)
        self.assertIn('id="bgUploadInput"', html_text)
        self.assertIn('id="coverFileInput"', html_text)
        self.assertIn('overflow-y: visible !important;', html_text)

    def test_preview_circle_api(self):
        import base64
        import io
        valid_auth = base64.b64encode(b"testadmin:secret123").decode("ascii")
        client = TestClient(app, raise_server_exceptions=False)
        fake_video = io.BytesIO(b"fake video content for test")
        resp_upload = client.post(
            "/api/assets/preview-circle/upload",
            files={"file": ("test.txt", fake_video, "text/plain")},
            headers={"Authorization": f"Basic {valid_auth}"},
        )
        self.assertEqual(resp_upload.status_code, 400)

        resp_del = client.delete("/api/assets/preview-circle", headers={"Authorization": f"Basic {valid_auth}"})
        self.assertEqual(resp_del.status_code, 200)

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_due_video")
    @patch("modules.publisher.get_now_msk")
    def test_run_publisher_cycle_overdue_and_reschedule(self, mock_msk, mock_publish, mock_alert):
        import asyncio
        import gc
        import tempfile
        from datetime import datetime, timedelta, timezone
        from modules.database import add_video, get_video_by_id, init_account, init_db, update_account_state, update_video
        from modules.publisher import run_publisher_cycle

        # Set simulated time inside active hours (14:00 MSK)
        mock_now_msk = datetime.now(timezone(timedelta(hours=3))).replace(hour=14, minute=0, second=0, microsecond=0)
        mock_msk.return_value = mock_now_msk
        mock_now_utc = mock_now_msk.astimezone(timezone.utc)
        base_past_utc = min(datetime.now(timezone.utc), mock_now_utc)

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)

        try:
            init_db(temp_db)
            init_account("acc1", db_path=temp_db)
            update_account_state("acc1", is_paused=0, last_post_at=None, db_path=temp_db)

            cfg = {
                "accounts": {
                    "acc1": {
                        "posts_per_day": 3,
                        "active_hours": "09:00-23:00",
                        "ig_user_id": "123",
                        "access_token": "token",
                    }
                }
            }

            t1 = (base_past_utc - timedelta(hours=3)).isoformat()
            t2 = (base_past_utc - timedelta(hours=2)).isoformat()
            t3 = (base_past_utc - timedelta(hours=1)).isoformat()

            v1 = add_video(source_key="due_test_1", raw_path="test1.mp4", account_name="acc1", db_path=temp_db)
            v2 = add_video(source_key="due_test_2", raw_path="test2.mp4", account_name="acc1", db_path=temp_db)
            v3 = add_video(source_key="due_test_3", raw_path="test3.mp4", account_name="acc1", db_path=temp_db)

            update_video(v1, status="APPROVED", scheduled_at=t1, db_path=temp_db)
            update_video(v2, status="APPROVED", scheduled_at=t2, db_path=temp_db)
            update_video(v3, status="APPROVED", scheduled_at=t3, db_path=temp_db)

            async def fake_publish(vid, c, db_path=None):
                update_video(vid["id"], status="POSTED", db_path=temp_db)
                return True

            mock_publish.side_effect = fake_publish

            # Run publisher cycle
            res = asyncio.run(run_publisher_cycle(db_path=temp_db, cfg=cfg))

            self.assertEqual(res["status"], "ok")
            # Earliest video (v1) was published
            self.assertEqual(len(res["published"]), 1)
            self.assertEqual(res["published"][0]["video_id"], v1)
            self.assertEqual(get_video_by_id(v1, db_path=temp_db)["status"], "POSTED")

            # Remaining 2 videos (v2, v3) were rescheduled into the future relative to simulated time
            self.assertEqual(len(res["rescheduled"]), 2)
            v2_after = get_video_by_id(v2, db_path=temp_db)
            v3_after = get_video_by_id(v3, db_path=temp_db)
            self.assertEqual(v2_after["status"], "APPROVED")
            self.assertEqual(v3_after["status"], "APPROVED")
            self.assertGreater(datetime.fromisoformat(v2_after["scheduled_at"]), mock_now_utc)
            self.assertGreater(datetime.fromisoformat(v3_after["scheduled_at"]), mock_now_utc)
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_due_video")
    @patch("modules.publisher.get_now_msk")
    def test_run_publisher_cycle_anti_burst(self, mock_msk, mock_publish, mock_alert):
        import asyncio
        import gc
        import tempfile
        from datetime import datetime, timedelta, timezone
        from modules.database import add_video, get_video_by_id, init_account, init_db, update_account_state, update_video
        from modules.publisher import run_publisher_cycle

        mock_msk.return_value = datetime(2026, 11, 24, 14, 0, 0, tzinfo=timezone(timedelta(hours=3)))

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)

        try:
            init_db(temp_db)
            init_account("acc1", db_path=temp_db)
            now_utc = datetime.now(timezone.utc)
            recent_post = (now_utc - timedelta(minutes=5)).isoformat()
            update_account_state("acc1", is_paused=0, last_post_at=recent_post, db_path=temp_db)

            cfg = {
                "accounts": {
                    "acc1": {
                        "posts_per_day": 3,
                        "active_hours": "09:00-23:00",
                        "ig_user_id": "123",
                        "access_token": "token",
                    }
                }
            }

            v1 = add_video(source_key="burst_test_1", raw_path="test1.mp4", account_name="acc1", db_path=temp_db)
            t_due = (now_utc - timedelta(minutes=30)).isoformat()
            update_video(v1, status="APPROVED", scheduled_at=t_due, db_path=temp_db)

            res = asyncio.run(run_publisher_cycle(db_path=temp_db, cfg=cfg))

            self.assertEqual(res["status"], "ok")
            self.assertEqual(len(res["published"]), 0)
            self.assertTrue(any(s.get("reason") == "anti_burst" for s in res["skipped"]))
            mock_publish.assert_not_called()

            v1_after = get_video_by_id(v1, db_path=temp_db)
            self.assertEqual(v1_after["status"], "APPROVED")
            self.assertEqual(v1_after["scheduled_at"], t_due)
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_due_video")
    @patch("modules.publisher.get_now_msk")
    def test_run_publisher_cycle_paused_account(self, mock_msk, mock_publish, mock_alert):
        import asyncio
        import gc
        import tempfile
        from datetime import datetime, timedelta, timezone
        from modules.database import add_video, get_video_by_id, init_account, init_db, update_account_state, update_video
        from modules.publisher import run_publisher_cycle

        mock_msk.return_value = datetime(2026, 11, 24, 14, 0, 0, tzinfo=timezone(timedelta(hours=3)))

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)

        try:
            init_db(temp_db)
            init_account("acc1", db_path=temp_db)
            update_account_state("acc1", is_paused=1, pause_reason="Manual test pause", db_path=temp_db)

            cfg = {
                "accounts": {
                    "acc1": {
                        "posts_per_day": 3,
                        "active_hours": "09:00-23:00",
                        "ig_user_id": "123",
                        "access_token": "token",
                    }
                }
            }

            now_utc = datetime.now(timezone.utc)
            v1 = add_video(source_key="paused_test_1", raw_path="test1.mp4", account_name="acc1", db_path=temp_db)
            t_due = (now_utc - timedelta(minutes=30)).isoformat()
            update_video(v1, status="APPROVED", scheduled_at=t_due, db_path=temp_db)

            res = asyncio.run(run_publisher_cycle(db_path=temp_db, cfg=cfg))

            self.assertEqual(res["status"], "ok")
            self.assertEqual(len(res["published"]), 0)
            self.assertTrue(any(s.get("reason") == "paused" for s in res["skipped"]))
            mock_publish.assert_not_called()

            v1_after = get_video_by_id(v1, db_path=temp_db)
            self.assertEqual(v1_after["status"], "APPROVED")
            self.assertEqual(v1_after["scheduled_at"], t_due)
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass


    def test_cleanup_volume_storage_accepts_force_and_preserves_mov_backgrounds(self):
        bg_dir = PROJECT_ROOT / "data" / "uploads" / "backgrounds" / "acc_test_mov"
        bg_dir.mkdir(parents=True, exist_ok=True)
        user_mov = bg_dir / "iphone_bg.mov"
        user_mov.write_bytes(b"mov data" * 200)
        old_time = time.time() - 3600
        os.utime(user_mov, (old_time, old_time))

        try:
            with patch("modules.database.get_db_connection") as mock_conn:
                mock_db = MagicMock()
                mock_db.execute.return_value.fetchall.return_value = []
                mock_conn.return_value.__enter__.return_value = mock_db

                cleanup_volume_storage(force=True)
                self.assertTrue(user_mov.exists(), "User-uploaded .mov background was deleted by cleanup_volume_storage!")
        finally:
            user_mov.unlink(missing_ok=True)
            try:
                bg_dir.rmdir()
            except Exception:
                pass

    def test_get_available_music_includes_m4a(self):
        from modules.config import get_available_music
        m_dir = PROJECT_ROOT / "data" / "uploads" / "music"
        m_dir.mkdir(parents=True, exist_ok=True)
        m4a_file = m_dir / "iphone_track_test.m4a"
        m4a_file.write_bytes(b"m4a dummy bytes")
        try:
            tracks = get_available_music()
            self.assertIn("iphone_track_test.m4a", [p.name for p in tracks])
        finally:
            m4a_file.unlink(missing_ok=True)

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("requests.post")
    def test_publish_due_video_transient_error_keeps_approved_and_file(self, mock_post, mock_alert):
        import asyncio
        import gc
        import tempfile
        import requests
        from modules.database import add_video, get_account_state, get_video_by_id, init_account, init_db, update_video
        from modules.publisher import publish_due_video

        mock_post.side_effect = requests.exceptions.ReadTimeout("Simulated Meta 30s timeout")

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        rendered_file = PROJECT_ROOT / "data" / "rendered" / "test_transient_timeout.mp4"
        rendered_file.parent.mkdir(parents=True, exist_ok=True)
        rendered_file.write_bytes(b"rendered reel bytes")

        try:
            init_db(temp_db)
            init_account("acc_net", db_path=temp_db)
            vid_id = add_video(source_key="transient_test_1", raw_path="raw.mp4", account_name="acc_net", db_path=temp_db)
            update_video(vid_id, status="APPROVED", rendered_path=str(rendered_file), db_path=temp_db)

            cfg = {"accounts": {"acc_net": {"ig_user_id": "123", "access_token": "EAA_TEST"}}}
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://test.up.railway.app", "R2_BUCKET_NAME": ""}):
                ok = asyncio.run(publish_due_video(get_video_by_id(vid_id, db_path=temp_db), cfg, db_path=temp_db))

            self.assertFalse(ok)
            self.assertTrue(rendered_file.exists(), "Rendered file must NOT be deleted on network timeout!")
            v_after = get_video_by_id(vid_id, db_path=temp_db)
            self.assertEqual(v_after["status"], "APPROVED")
            acc_state = get_account_state("acc_net", db_path=temp_db)
            self.assertEqual(acc_state["is_paused"], 0)
        finally:
            rendered_file.unlink(missing_ok=True)
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    def test_update_account_state_creates_missing_row(self):
        import gc
        import tempfile
        from modules.database import get_account_state, init_db, set_account_paused

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            init_db(temp_db)
            set_account_paused("brand_new_auto_acc", True, reason="First error", db_path=temp_db)
            st = get_account_state("brand_new_auto_acc", db_path=temp_db)
            self.assertIsNotNone(st)
            self.assertEqual(st["is_paused"], 1)
            self.assertEqual(st["pause_reason"], "First error")
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    def test_get_daily_summary_text_uses_msk_and_volume_breakdown(self):
        from modules.bot_control import get_daily_summary_text
        summary = get_daily_summary_text()
        self.assertIn("МСК", summary)
        self.assertIn("Диск Volume:", summary)

    def test_path_traversal_blocked_on_media_endpoints(self):
        import base64
        valid_auth = base64.b64encode(b"testadmin:secret123").decode("ascii")
        client = TestClient(app, raise_server_exceptions=False)
        r = client.get("/api/preview/music/..%2F..%2Fconfig.yaml", headers={"Authorization": f"Basic {valid_auth}"})
        self.assertIn(r.status_code, (400, 404))

    def test_mobile_file_inputs_avoid_ios_bugs(self):
        from modules.studio_ui import HTML_TEMPLATE
        import re

        # Ensure none of the file inputs use style="display: none" or accept="audio/*"
        music_input_match = re.search(r'<input[^>]*id="musicUploadInput"[^>]*>', HTML_TEMPLATE)
        self.assertIsNotNone(music_input_match)
        music_tag = music_input_match.group(0)
        self.assertNotIn("audio/*", music_tag)
        self.assertNotIn("display: none", music_tag)
        self.assertIn(".m4a", music_tag)
        self.assertIn("audio/x-m4a", music_tag)

        # Fallback unrestricted picker exists for Voice Memos / MP4 / MOV audio extraction
        any_music_match = re.search(r'<input[^>]*id="musicAnyFileInput"[^>]*>', HTML_TEMPLATE)
        self.assertIsNotNone(any_music_match)
        self.assertNotIn("accept=", any_music_match.group(0))

        for input_id in ("bgUploadInput", "previewCircleInput", "coverFileInput"):
            m = re.search(rf'<input[^>]*id="{input_id}"[^>]*>', HTML_TEMPLATE)
            self.assertIsNotNone(m, f"Missing {input_id}")
            self.assertNotIn("display: none", m.group(0))

    def test_music_upload_handles_extensionless_m4a_and_video_audio_extraction(self):
        import asyncio
        import subprocess
        from fastapi import HTTPException, UploadFile
        from starlette.datastructures import Headers
        from modules.studio_ui import api_upload_music
        from modules.config import PROJECT_ROOT, get_ffmpeg_bin

        ffmpeg_bin = get_ffmpeg_bin()
        music_dir = PROJECT_ROOT / "data" / "uploads" / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        sample_mp4 = PROJECT_ROOT / "data" / "studio_cache" / "test_extract_audio_src.mp4"
        sample_mp4.parent.mkdir(parents=True, exist_ok=True)
        created_tracks = []
        try:
            # Generate 1s silent MP4 with AAC audio stream
            subprocess.run(
                [
                    ffmpeg_bin, "-y", "-f", "lavfi", "-i", "color=c=black:s=64x64:d=1",
                    "-f", "lavfi", "-i", "anullsrc=r=44100:cl=stereo", "-t", "1",
                    "-c:v", "libx264", "-c:a", "aac", str(sample_mp4),
                ],
                capture_output=True,
                check=True,
                timeout=20,
            )

            # 1. Empty upload must return HTTP 400 cleanly
            empty_upload = UploadFile(filename="empty.mp3", file=io.BytesIO(b""))
            with self.assertRaises(HTTPException) as cm:
                asyncio.run(api_upload_music(empty_upload))
            self.assertEqual(cm.exception.status_code, 400)

            # 2. Video MP4 upload should auto-extract clean .mp3 audio track
            mp4_bytes = sample_mp4.read_bytes()
            vid_upload = UploadFile(
                filename="iPhone_Clip_2026",
                file=io.BytesIO(mp4_bytes),
                headers=Headers({"content-type": "video/mp4"}),
            )
            res_mp4 = asyncio.run(api_upload_music(vid_upload))
            self.assertEqual(res_mp4["status"], "ok")
            self.assertTrue(res_mp4["converted"])
            self.assertTrue(res_mp4["filename"].endswith(".mp3"))
            created_tracks.append(music_dir / res_mp4["filename"])
            self.assertTrue(created_tracks[-1].exists())

            # 3. Native .mp3 extensionless upload using content-type audio/mpeg
            mp3_bytes = created_tracks[-1].read_bytes()
            extless_audio = UploadFile(
                filename="VoiceMemoNoExt",
                file=io.BytesIO(mp3_bytes),
                headers=Headers({"content-type": "audio/mpeg"}),
            )
            res_mp3 = asyncio.run(api_upload_music(extless_audio))
            self.assertEqual(res_mp3["status"], "ok")
            self.assertFalse(res_mp3["converted"])
            self.assertTrue(res_mp3["filename"].endswith(".mp3"))
            created_tracks.append(music_dir / res_mp3["filename"])
            self.assertTrue(created_tracks[-1].exists())
        finally:
            sample_mp4.unlink(missing_ok=True)
            for p in created_tracks:
                p.unlink(missing_ok=True)


    def test_api_upload_music_collision_unhide_and_ogg_conversion(self):
        cfg_file = PROJECT_ROOT / "data" / "config.yaml"
        cfg_backup = cfg_file.read_bytes() if cfg_file.exists() else None
        music_dir = PROJECT_ROOT / "data" / "uploads" / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        created_files = []

        def fake_convert(src_path, dst_mp3):
            Path(dst_mp3).write_bytes(b"CONVERTED_MP3")
            return True

        client = TestClient(app, raise_server_exceptions=False)
        try:
            with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}), patch(
                "modules.studio_ui._probe_audio_stream", return_value=True
            ), patch("modules.studio_ui._convert_to_mp3_sync", side_effect=fake_convert):
                # 1. First upload
                r1 = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("unit_track.mp3", b"ID3dummy1", "audio/mpeg")},
                )
                self.assertEqual(r1.status_code, 200)
                d1 = r1.json()
                self.assertEqual(d1["filename"], "unit_track.mp3")
                self.assertFalse(d1["converted"])
                created_files.append(music_dir / d1["filename"])

                # 2. Duplicate name upload must NOT overwrite original
                r2 = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("unit_track.mp3", b"ID3dummy2", "audio/mpeg")},
                )
                self.assertEqual(r2.status_code, 200)
                d2 = r2.json()
                self.assertNotEqual(d2["filename"], "unit_track.mp3")
                self.assertTrue(d2["filename"].startswith("unit_track_"))
                self.assertTrue(d2["filename"].endswith(".mp3"))
                created_files.append(music_dir / d2["filename"])
                self.assertEqual((music_dir / "unit_track.mp3").read_bytes(), b"ID3dummy1")
                self.assertEqual((music_dir / d2["filename"]).read_bytes(), b"ID3dummy2")

                # 3. Delete then re-upload same filename must unhide it in /api/assets/music
                r_del = client.delete("/api/assets/music/unit_track.mp3")
                self.assertEqual(r_del.status_code, 200)
                tracks_after_del = [t["name"] for t in client.get("/api/assets/music").json()["tracks"]]
                self.assertNotIn("unit_track.mp3", tracks_after_del)

                r3 = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("unit_track.mp3", b"ID3dummy3", "audio/mpeg")},
                )
                self.assertEqual(r3.status_code, 200)
                self.assertEqual(r3.json()["filename"], "unit_track.mp3")
                tracks_after_reupload = [t["name"] for t in client.get("/api/assets/music").json()["tracks"]]
                self.assertIn("unit_track.mp3", tracks_after_reupload)

                # 4. .ogg upload converts to .mp3 for iOS Safari <audio> compatibility
                r_ogg = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("voice_note.ogg", b"OggSdummy", "audio/ogg")},
                )
                self.assertEqual(r_ogg.status_code, 200)
                d_ogg = r_ogg.json()
                self.assertTrue(d_ogg["converted"])
                self.assertTrue(d_ogg["filename"].endswith(".mp3"))
                ogg_out = music_dir / d_ogg["filename"]
                created_files.append(ogg_out)
                self.assertEqual(ogg_out.read_bytes(), b"CONVERTED_MP3")

                # 5. Extensionless empty MIME and Android audio/3gpp both fall back to .bin -> .mp3
                r_noext = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("VoiceRecord", b"RAW_AUDIO", "")},
                )
                self.assertEqual(r_noext.status_code, 200)
                d_noext = r_noext.json()
                self.assertTrue(d_noext["converted"])
                self.assertTrue(d_noext["filename"].endswith(".mp3"))
                created_files.append(music_dir / d_noext["filename"])

                r_3gpp = client.post(
                    "/api/assets/music/upload",
                    files={"file": ("android_memo", b"3GP_AUDIO", "audio/3gpp")},
                )
                self.assertEqual(r_3gpp.status_code, 200)
                d_3gpp = r_3gpp.json()
                self.assertTrue(d_3gpp["converted"])
                self.assertTrue(d_3gpp["filename"].endswith(".mp3"))
                created_files.append(music_dir / d_3gpp["filename"])
        finally:
            for p in created_files:
                try:
                    p.unlink(missing_ok=True)
                except Exception:
                    pass
            if cfg_backup is not None:
                cfg_file.write_bytes(cfg_backup)
            elif cfg_file.exists():
                cfg_file.unlink(missing_ok=True)

    def test_api_upload_preview_circle_corrupt_preserves_existing_file(self):
        uploads_dir = PROJECT_ROOT / "data" / "uploads"
        uploads_dir.mkdir(parents=True, exist_ok=True)
        target = uploads_dir / "preview_circle.mp4"
        orig_backup = target.read_bytes() if target.exists() else None
        target.write_bytes(b"ORIGINAL_VALID_CIRCLE_BYTES")

        client = TestClient(app, raise_server_exceptions=False)
        try:
            with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}):
                resp = client.post(
                    "/api/assets/preview-circle/upload",
                    files={"file": ("bad.mp4", b"corrupt video bytes" * 1000, "video/mp4")},
                )
            self.assertEqual(resp.status_code, 400)
            self.assertEqual(target.read_bytes(), b"ORIGINAL_VALID_CIRCLE_BYTES")
        finally:
            if orig_backup is not None:
                target.write_bytes(orig_backup)
            else:
                target.unlink(missing_ok=True)

    def test_bot_handle_uploaded_music_rejects_corrupt_and_ignores_non_audio_document(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from modules.bot_control import _is_music_message, handle_uploaded_music

        non_audio_msg = SimpleNamespace(
            audio=None,
            document=SimpleNamespace(mime_type="video/mp4", file_name="clip.mp4"),
        )
        self.assertFalse(_is_music_message(non_audio_msg))

        pdf_msg = SimpleNamespace(
            audio=None,
            document=SimpleNamespace(mime_type="application/pdf", file_name="manual.pdf"),
        )
        self.assertFalse(_is_music_message(pdf_msg))

        audio_doc_msg = SimpleNamespace(
            audio=None,
            document=SimpleNamespace(mime_type="audio/mpeg", file_name="track.mp3"),
        )
        self.assertTrue(_is_music_message(audio_doc_msg))

        music_dir = PROJECT_ROOT / "data" / "uploads" / "music"
        music_dir.mkdir(parents=True, exist_ok=True)
        unique_id = "unit_corrupt_tg_991"

        async def fake_download(_media_obj, destination):
            Path(destination).write_bytes(b"CORRUPT_NOT_AN_AUDIO_FILE")

        corrupt_msg = SimpleNamespace(
            from_user=SimpleNamespace(id=12345),
            audio=SimpleNamespace(
                file_name="unit_corrupt_991.mp3",
                mime_type="audio/mpeg",
                file_unique_id=unique_id,
            ),
            document=None,
            bot=SimpleNamespace(download=AsyncMock(side_effect=fake_download)),
            reply=AsyncMock(),
        )

        try:
            with patch("modules.bot_control.is_admin", return_value=True):
                asyncio.run(handle_uploaded_music(corrupt_msg))

            corrupt_msg.reply.assert_awaited_once()
            reply_text = corrupt_msg.reply.call_args[0][0]
            self.assertIn("не содержит корректной аудиодорожки", reply_text)
            self.assertFalse((music_dir / "unit_corrupt_991.mp3").exists())
            self.assertFalse(list(music_dir.glob(f"*{unique_id}*")))
        finally:
            (music_dir / "unit_corrupt_991.mp3").unlink(missing_ok=True)
            for p in music_dir.glob(f"*{unique_id}*"):
                p.unlink(missing_ok=True)

    def test_autopilot_auto_enables_channel_collection_and_preserves_manual_off(self):
        import asyncio
        from main import run_collector_iteration

        cfg_auto = {
            "autopilot": True,
            "telegram": {
                "autopilot": True,
                "channel_collection_enabled": False,
                "channels": ["krugodon"],
            },
        }
        with patch("main.load_config", return_value=cfg_auto), patch(
            "modules.config.save_config"
        ) as mock_save, patch(
            "main.collect_from_all_channels", return_value=(2, "ok")
        ) as mock_collect, patch("main.count_active_queue", return_value=2):
            asyncio.run(run_collector_iteration())
            self.assertTrue(cfg_auto["telegram"]["channel_collection_enabled"])
            mock_save.assert_called_once()
            mock_collect.assert_called_once()

        cfg_manual_off = {
            "autopilot": True,
            "telegram": {
                "autopilot": True,
                "channel_collection_enabled": False,
                "channel_collection_manual_off": True,
                "channels": ["krugodon"],
            },
        }
        with patch("main.load_config", return_value=cfg_manual_off), patch(
            "modules.config.save_config"
        ) as mock_save2, patch("main.collect_from_all_channels") as mock_collect2, patch(
            "main.count_active_queue", return_value=0
        ), patch("main.send_telegram_alert") as mock_alert:
            asyncio.run(run_collector_iteration())
            mock_collect2.assert_not_called()
            mock_save2.assert_not_called()
            mock_alert.assert_awaited_once()

    def test_api_autopilot_and_save_config_preserve_automation_flags(self):
        from modules.config import get_config_path, load_config

        cfg_file = get_config_path()
        cfg_backup = cfg_file.read_bytes() if cfg_file.exists() else None
        client = TestClient(app, raise_server_exceptions=False)
        try:
            with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}), patch(
                "modules.collector.collect_from_all_channels", return_value=0
            ):
                r_ap = client.post("/api/autopilot", json={"autopilot": True})
                self.assertEqual(r_ap.status_code, 200)
                d_ap = r_ap.json()
                self.assertTrue(d_ap["autopilot"])
                self.assertTrue(d_ap["channel_collection_enabled"])

                # Saving design/accounts config with stale autopilot=False must NOT clobber server flags
                cur = load_config(cfg_file)
                stale_payload = {
                    "accounts": cur.get("accounts", {}),
                    "autopilot": False,
                    "telegram": {"autopilot": False, "channel_collection_enabled": False, "channels": ["krugodon"]},
                }
                r_save = client.post("/api/config", json=stale_payload)
                self.assertEqual(r_save.status_code, 200)

                r_check = client.get("/api/autopilot")
                self.assertEqual(r_check.status_code, 200)
                self.assertTrue(r_check.json()["autopilot"])
                self.assertTrue(r_check.json()["channel_collection_enabled"])

                r_tog = client.post("/api/collector/toggle", json={"enabled": False})
                self.assertEqual(r_tog.status_code, 200)
                self.assertFalse(r_tog.json()["channel_collection_enabled"])
                self.assertTrue(load_config(cfg_file)["telegram"]["channel_collection_manual_off"])
        finally:
            if cfg_backup is not None:
                cfg_file.write_bytes(cfg_backup)
            elif cfg_file.exists():
                cfg_file.unlink(missing_ok=True)

    def test_status_view_displays_channel_collection_state_and_warning(self):
        from modules.bot_control import get_status_view

        cfg = {
            "autopilot": True,
            "telegram": {"autopilot": True, "channel_collection_enabled": False, "channels": ["krugodon"]},
            "accounts": {"acc1": {"posts_per_day": 3}},
        }
        msg, kb = get_status_view(cfg)
        self.assertIn("Автосбор каналов", msg)
        self.assertIn("ОТКЛЮЧЁН", msg)
        callbacks = [btn.callback_data for row in kb.inline_keyboard for btn in row]
        self.assertIn("toggle_channel_collect", callbacks)

    def test_cleanup_volume_storage_preserves_active_raw_mov(self):
        raw_dir = PROJECT_ROOT / "data" / "raw"
        raw_dir.mkdir(parents=True, exist_ok=True)
        active_mov = raw_dir / "unit_active_mov.mov"
        active_mov.write_bytes(b"mov raw circle data" * 200)
        old_time = time.time() - 3600
        os.utime(active_mov, (old_time, old_time))

        try:
            with patch("modules.database.get_db_connection") as mock_conn:
                mock_db = MagicMock()
                mock_db.execute.side_effect = [
                    MagicMock(fetchall=MagicMock(return_value=[])),
                    MagicMock(fetchall=MagicMock(return_value=[{"raw_path": str(active_mov)}])),
                ]
                mock_conn.return_value.__enter__.return_value = mock_db

                cleanup_volume_storage(force=True)
                self.assertTrue(active_mov.exists(), "Active NEW raw .mov file was deleted by cleanup_volume_storage!")
        finally:
            active_mov.unlink(missing_ok=True)

    def test_status_view_shows_processing_videos_and_demote_approved(self):
        import gc
        import tempfile
        from modules.database import add_video, demote_approved_to_review, get_video_by_id, init_db, update_video
        from modules.bot_control import _build_autopilot_toggle_feedback, get_status_view

        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            init_db(temp_db)
            v_proc = add_video(source_key="fwd_proc_202", raw_path="raw202.mp4", account_name="acc1", status="PROCESSING", db_path=temp_db)
            v_app1 = add_video(source_key="tg_app_1", raw_path="raw1.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
            v_app2 = add_video(source_key="tg_app_2", raw_path="raw2.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
            update_video(v_app1, scheduled_at="2026-11-26T10:00:00+00:00", db_path=temp_db)
            update_video(v_app2, scheduled_at="2026-11-26T14:00:00+00:00", db_path=temp_db)

            cfg = {
                "autopilot": False,
                "telegram": {"autopilot": False, "channel_collection_enabled": True, "channels": ["krugodon"]},
                "accounts": {"acc1": {"posts_per_day": 10}},
            }
            from modules.database import get_db_connection as real_get_conn
            with patch("modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_get_conn(temp_db)), patch(
                "modules.bot_control.get_daily_posted_count", return_value=0
            ), patch("modules.bot_control.sync_and_get_accounts", return_value=[
                {"name": "acc1", "is_paused": False, "pause_reason": "", "posts_per_day": 10, "default_caption": ""}
            ]):
                msg, _ = get_status_view(cfg)
                self.assertIn(f"#{v_proc}", msg)
                self.assertIn("Рендерятся сейчас (PROCESSING)", msg)
                self.assertIn("рендерится...", msg)

                fb_text, fb_kb = _build_autopilot_toggle_feedback(False, cfg)
                self.assertIn("Автопилот ВЫКЛЮЧЕН", fb_text)
                self.assertIn("продолжат выходить по расписанию", fb_text)
                cb_data = [b.callback_data for r in fb_kb.inline_keyboard for b in r]
                self.assertIn("demote_approved_to_review", cb_data)

            moved = demote_approved_to_review(db_path=temp_db)
            self.assertEqual(moved, 2)
            for vid in (v_app1, v_app2):
                rec = get_video_by_id(vid, db_path=temp_db)
                self.assertEqual(rec["status"], "NEEDS_REVIEW")
                self.assertIsNone(rec["scheduled_at"])
        finally:
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass

    def test_forwarded_duplicate_smart_handling_for_active_posted_and_failed(self):
        import asyncio
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from modules.bot_control import _PENDING_REFORWARD, _handle_forwarded_media

        def make_msg():
            return SimpleNamespace(
                from_user=SimpleNamespace(id=12345),
                caption=None,
                bot=SimpleNamespace(download=AsyncMock()),
                reply=AsyncMock(),
            )

        media = SimpleNamespace(file_id="fid_abc_123", file_unique_id="uniq_202", duration=18)

        # 1. PROCESSING existing -> tells status #202 instead of dead duplicate
        m1 = make_msg()
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.get_video_by_source_key",
            return_value={"id": 202, "status": "PROCESSING", "account_name": "acc1"},
        ):
            asyncio.run(_handle_forwarded_media(m1, media, is_video_note=True))
        m1.reply.assert_awaited_once()
        self.assertIn("#202", m1.reply.call_args[0][0])
        self.assertIn("рендерится прямо сейчас", m1.reply.call_args[0][0])

        # 2. APPROVED existing -> offers sendfile_, pubnow_, to_review_, reject_
        m2 = make_msg()
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.get_video_by_source_key",
            return_value={"id": 202, "status": "APPROVED", "account_name": "acc1", "scheduled_at": "2026-11-26T10:00:00+00:00"},
        ):
            asyncio.run(_handle_forwarded_media(m2, media, is_video_note=True))
        kb2 = m2.reply.call_args[1]["reply_markup"]
        cbs2 = [b.callback_data for r in kb2.inline_keyboard for b in r]
        self.assertIn("sendfile_202", cbs2)
        self.assertIn("pubnow_202", cbs2)
        self.assertIn("to_review_202", cbs2)

        # 3. POSTED existing -> offers repost_fwd_202 and caches file_id
        m3 = make_msg()
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.get_video_by_source_key",
            return_value={"id": 202, "status": "POSTED", "account_name": "acc1", "ig_media_id": "ig_99"},
        ):
            asyncio.run(_handle_forwarded_media(m3, media, is_video_note=True))
        kb3 = m3.reply.call_args[1]["reply_markup"]
        cbs3 = [b.callback_data for r in kb3.inline_keyboard for b in r]
        self.assertIn("repost_fwd_202", cbs3)
        self.assertIn(202, _PENDING_REFORWARD)
        _PENDING_REFORWARD.pop(202, None)

        # 4. FAILED existing -> allows seamless re-submission with fresh unique key
        m4 = make_msg()
        raw_dests = []

        async def fake_dl(_m, destination):
            raw_dests.append(Path(destination))
            Path(destination).write_bytes(b"mp4")

        m4.bot.download = AsyncMock(side_effect=fake_dl)
        try:
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control.get_video_by_source_key",
                return_value={"id": 202, "status": "FAILED", "account_name": "acc1"},
            ), patch("modules.collector.pick_next_account", return_value="acc1"), patch(
                "modules.bot_control.load_config", return_value={"autopilot": False}
            ), patch("modules.bot_control.add_video", return_value=203) as mock_add:
                asyncio.run(_handle_forwarded_media(m4, media, is_video_note=True))
            mock_add.assert_called_once()
            self.assertTrue(mock_add.call_args[1]["source_key"].startswith("fwd_uniq_202_"))
            self.assertIn("#203", m4.reply.call_args[0][0])
        finally:
            for d in raw_dests:
                d.unlink(missing_ok=True)

    def test_render_worker_reloads_autopilot_after_ffmpeg(self):
        import asyncio
        from main import render_worker_loop

        raw_file = PROJECT_ROOT / "data" / "raw" / "unit_mid_render_toggle.mp4"
        raw_file.parent.mkdir(parents=True, exist_ok=True)
        raw_file.write_bytes(b"raw")
        bg_file = PROJECT_ROOT / "assets" / "backgrounds" / "acc1" / "bg_unit_tmp.mp4"
        banner_file = PROJECT_ROOT / "assets" / "banner_alpha.mov"

        # Simulate cfg changing from autopilot=True (before render) to autopilot=False (after render)
        cfg_before = {"autopilot": True, "telegram": {"autopilot": True}, "accounts": {"acc1": {"posts_per_day": 3}}}
        cfg_after = {"autopilot": False, "telegram": {"autopilot": False}, "accounts": {"acc1": {"posts_per_day": 10}}}
        rendered_out = PROJECT_ROOT / "data" / "rendered" / "unit_mid_render_out.mp4"
        rendered_out.parent.mkdir(parents=True, exist_ok=True)
        rendered_out.write_bytes(b"rendered")

        vid_row = {"id": 505, "source_key": "fwd_505", "raw_path": str(raw_file), "account_name": "acc1", "caption": None}
        sleep_calls = 0

        async def stop_after_one(_secs):
            nonlocal sleep_calls
            sleep_calls += 1
            raise asyncio.CancelledError()

        try:
            with patch("main.load_config", side_effect=[cfg_before, cfg_after]), patch(
                "main.get_videos_by_status", side_effect=[[vid_row], []]
            ), patch("main.update_video") as mock_upd, patch(
                "main.get_available_backgrounds", return_value=[bg_file]
            ), patch("main.get_available_music", return_value=[]), patch(
                "modules.config.get_volume_breakdown", return_value={"free_mb": 300}
            ), patch("main.render_reel", return_value=rendered_out), patch(
                "main.get_duration", return_value=18.0
            ), patch("main.review_video", return_value={"passed": True, "status": "QA_PASSED", "caption": "Auto"}), patch(
                "main.is_bot_configured", return_value=True
            ), patch("main.get_bot", return_value=MagicMock()), patch(
                "main.get_video_by_id", return_value={**vid_row, "status": "NEEDS_REVIEW"}
            ), patch("main.send_video_for_review", return_value=asyncio.sleep(0)) as mock_send_review, patch(
                "pathlib.Path.exists", return_value=True
            ), patch("main.asyncio.sleep", side_effect=stop_after_one):
                with self.assertRaises(asyncio.CancelledError):
                    asyncio.run(render_worker_loop())

            # Must have routed to NEEDS_REVIEW and called send_video_for_review (not APPROVED!)
            statuses = [c[1].get("status") for c in mock_upd.call_args_list if "status" in c[1]]
            self.assertIn("NEEDS_REVIEW", statuses)
            self.assertNotIn("APPROVED", statuses)
            mock_send_review.assert_called_once()
        finally:
            raw_file.unlink(missing_ok=True)
            rendered_out.unlink(missing_ok=True)

    def test_collector_round_robin_takes_turns_across_channels(self):
        import modules.collector as col

        cfg = {
            "telegram": {"channels": ["ch_a", "ch_b"], "max_queue_buffer": 4, "min_duration": 6, "max_duration": 58},
            "accounts": {"acc1": {"posts_per_day": 3}},
        }
        col._channel_rr_index = 0
        calls = []

        def fake_collect(ch, _cfg, max_needed):
            calls.append((ch, max_needed))
            return 1

        with patch.object(col, "init_db"), patch.object(col, "load_config", return_value=cfg), patch(
            "modules.config.get_volume_breakdown", return_value={"used_mb": 50, "free_mb": 450}
        ), patch.object(col, "count_active_queue", return_value=0), patch.object(
            col, "collect_from_channel", side_effect=fake_collect
        ):
            total = col.collect_from_all_channels()

        self.assertEqual(total, 4)
        self.assertEqual(calls, [("ch_a", 1), ("ch_b", 1), ("ch_a", 1), ("ch_b", 1)])

        # Next tick rotates starting channel to ch_b
        calls.clear()
        with patch.object(col, "init_db"), patch.object(col, "load_config", return_value=cfg), patch(
            "modules.config.get_volume_breakdown", return_value={"used_mb": 50, "free_mb": 450}
        ), patch.object(col, "count_active_queue", return_value=2), patch.object(
            col, "collect_from_channel", side_effect=fake_collect
        ):
            total2 = col.collect_from_all_channels()

        self.assertEqual(total2, 2)
        self.assertEqual(calls, [("ch_b", 1), ("ch_a", 1)])

    def test_collector_private_channel_probe_and_telethon_fallback(self):
        import modules.collector as col

        self.assertEqual(col.normalize_channel("@krugodon"), "krugodon")
        self.assertEqual(col.normalize_channel("https://t.me/s/krugodon/123"), "krugodon")
        self.assertEqual(col.normalize_channel("https://t.me/+InviteHash99"), "+InviteHash99")
        self.assertEqual(col.normalize_channel("https://t.me/joinchat/OldHash"), "+OldHash")

        with patch.dict(os.environ, {"TELEGRAM_API_ID": "", "TELEGRAM_API_HASH": "", "TG_SESSION_STRING": ""}):
            res = col.probe_channel_access("https://t.me/+InviteHash99")
            self.assertFalse(res["accessible"])
            self.assertTrue(res["is_private"])
            self.assertEqual(col.collect_from_channel("+InviteHash99", {}, max_needed=2), 0)

        with patch.dict(
            os.environ,
            {"TELEGRAM_API_ID": "123456", "TELEGRAM_API_HASH": "hash_abc", "TG_SESSION_STRING": "sess_xyz"},
        ), patch.object(col, "get_channel_cursor", return_value={"newest_id": 0, "oldest_id": 0}), patch.object(
            col, "_collect_via_telethon", return_value=2
        ) as mock_tl:
            got = col.collect_from_channel("+InviteHash99", {}, max_needed=2)
            self.assertEqual(got, 2)
            mock_tl.assert_called_once()

    def test_channels_view_add_button_and_needs_review_video_buttons(self):
        import asyncio
        import gc
        import tempfile
        from types import SimpleNamespace
        from unittest.mock import AsyncMock
        from modules.bot_control import get_channels_view, handle_user_text, show_needs_review_list, user_waiting_channel
        from modules.database import add_video, get_db_connection as real_conn, init_db, update_video

        cfg = {"telegram": {"channels": ["krugodon"], "channel_collection_enabled": True}}
        _, ch_kb = get_channels_view(cfg)
        ch_cbs = [b.callback_data for r in ch_kb.inline_keyboard for b in r]
        self.assertIn("add_channel_prompt", ch_cbs)

        # Interactive channel add rejects private without Telethon, accepts valid public
        uid = 999888
        user_waiting_channel[uid] = True
        status_msg = SimpleNamespace(edit_text=AsyncMock())
        msg = SimpleNamespace(from_user=SimpleNamespace(id=uid), text="https://t.me/new_public_ch", reply=AsyncMock(return_value=status_msg))
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.collector.probe_channel_access", return_value={"channel": "new_public_ch", "accessible": True, "is_private": False}
        ), patch("modules.bot_control.add_telegram_channel", return_value=True) as mock_add_ch, patch(
            "modules.bot_control.load_config", return_value={"telegram": {"channels": ["krugodon", "new_public_ch"], "channel_collection_enabled": False}}
        ):
            asyncio.run(handle_user_text(msg))
        mock_add_ch.assert_called_once_with("new_public_ch")
        self.assertIn("добавлен", status_msg.edit_text.call_args[0][0])

        # show_needs_review_list includes send_all_pending_videos and sendfile_{id}
        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        temp_db = Path(tf.name)
        try:
            init_db(temp_db)
            vid_id = add_video(source_key="nr_test_1", raw_path="r.mp4", account_name="acc1", status="NEEDS_REVIEW", db_path=temp_db)
            update_video(vid_id, caption="Test rev", db_path=temp_db)
            target_msg = SimpleNamespace(answer=AsyncMock())
            with patch("modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_conn(temp_db)):
                asyncio.run(show_needs_review_list(target_msg))
            kb = target_msg.answer.call_args[1]["reply_markup"]
            cbs = [b.callback_data for r in kb.inline_keyboard for b in r]
            self.assertIn("send_all_pending_videos", cbs)
            self.assertIn(f"sendfile_{vid_id}", cbs)
            self.assertIn(f"approve_{vid_id}", cbs)
        finally:
            user_waiting_channel.pop(uid, None)
            gc.collect()
            try:
                temp_db.unlink(missing_ok=True)
            except Exception:
                pass


if __name__ == "__main__":
    unittest.main()
