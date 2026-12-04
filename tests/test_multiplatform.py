import gc
import os
import tempfile
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

from starlette.testclient import TestClient

from modules.studio_ui import app


class TestMultiplatformAndDedup(unittest.TestCase):
    def _make_temp_db(self) -> Path:
        tf = tempfile.NamedTemporaryFile(suffix=".db", delete=False)
        tf.close()
        return Path(tf.name)

    def _cleanup_db(self, db_path: Path) -> None:
        gc.collect()
        try:
            db_path.unlink(missing_ok=True)
        except Exception:
            pass

    def test_cross_source_sha256_dedup_and_normalize_channel(self):
        import modules.collector as col
        from modules.database import (
            compute_file_sha256,
            exists_content_hash,
            get_db_connection as real_conn,
            init_db,
        )

        # Public usernames case-folded, invite hashes preserve case
        self.assertEqual(col.normalize_channel("@Krugodon"), "krugodon")
        self.assertEqual(col.normalize_channel("https://t.me/s/KRUGODON/123"), "krugodon")
        self.assertEqual(col.normalize_channel("https://t.me/+AbCdEf99"), "+AbCdEf99")

        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                payload = b"identical-circle-video-payload-1234567890"
                raw1 = tmp / "tg_krugodon_1.mp4"
                raw2 = tmp / "tg_other_55.mp4"
                raw3 = tmp / "local_drop.mp4"
                raw4 = tmp / "cross_circle.mp4"
                raw5 = tmp / "cross_circle_dup.mp4"
                raw1.write_bytes(payload)
                raw2.write_bytes(payload)
                raw3.write_bytes(payload)
                cross_payload = b"fresh-crosspost-circle-payload-987654321"
                raw4.write_bytes(cross_payload)
                raw5.write_bytes(cross_payload)

                cfg = {
                    "distribution_mode": "round_robin",
                    "accounts": {
                        "acc1": {"platform": "instagram", "credentials": {"ig_user_id": "111", "access_token": "EAA1"}},
                        "vk1": {"platform": "vk"},
                    },
                }

                db_mod = __import__("modules.database", fromlist=["add_video", "exists_source_key", "mark_source_seen"])
                with patch.dict(os.environ, {"VK_VK1_ACCESS_TOKEN": "vk1.tok"}, clear=False), patch.object(
                    col, "_rr_index", 0
                ), patch.object(
                    col, "_platform_rr_indices", {}
                ), patch(
                    "modules.collector.add_video",
                    side_effect=lambda *a, **kw: db_mod.add_video(*a, db_path=temp_db, **kw),
                ), patch(
                    "modules.collector.exists_source_key",
                    side_effect=lambda sk: db_mod.exists_source_key(sk, db_path=temp_db),
                ), patch(
                    "modules.collector.mark_source_seen",
                    side_effect=lambda sk: db_mod.mark_source_seen(sk, db_path=temp_db),
                ), patch(
                    "modules.collector.exists_content_hash",
                    side_effect=lambda ch, platform=None: exists_content_hash(ch, platform=platform, db_path=temp_db),
                ):
                    # First insert from channel krugodon succeeds (creates 1 row)
                    self.assertEqual(col._queue_downloaded_raw(raw1, "tg_krugodon_1", 12, cfg, "Test", "raw1"), 1)
                    expected_hash = compute_file_sha256(raw1)
                    self.assertTrue(exists_content_hash(expected_hash, platform="all", db_path=temp_db))

                    # Second insert with SAME bytes from ANOTHER channel must be skipped & cleaned up
                    self.assertEqual(col._queue_downloaded_raw(raw2, "tg_other_55", 12, cfg, "Test", "raw2"), 0)
                    self.assertFalse(raw2.exists())

                    # Third insert from input_local with same bytes also skipped
                    self.assertEqual(col._queue_downloaded_raw(raw3, "local_drop_hash", 12, cfg, "Local", "raw3"), 0)
                    self.assertFalse(raw3.exists())

                    # Fresh circle in crosspost_platforms creates IG + VK rows
                    cfg_cross = {
                        "distribution_mode": "crosspost_platforms",
                        "accounts": cfg["accounts"],
                    }
                    self.assertEqual(col._queue_downloaded_raw(raw4, "tg_krugodon_9", 14, cfg_cross, "Test", "raw4"), 2)
                    # Duplicate drop of same circle in crosspost mode is rejected for both IG and VK
                    self.assertEqual(col._queue_downloaded_raw(raw5, "tg_other_99", 14, cfg_cross, "Test", "raw5"), 0)
                    self.assertFalse(raw5.exists())
                    with real_conn(temp_db) as conn:
                        rows = conn.execute("SELECT account_name, source_key FROM videos ORDER BY id").fetchall()
                    self.assertEqual(len(rows), 3)
                    self.assertEqual([r["account_name"] for r in rows], ["acc1", "acc1", "vk1"])
                    self.assertIn("__acc1", rows[1]["source_key"])
                    self.assertIn("__vk1", rows[2]["source_key"])
            finally:
                self._cleanup_db(temp_db)

    def test_atomic_claim_prevents_double_publish(self):
        from modules.database import add_video, claim_video_for_publishing, get_video_by_id, init_db

        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            vid_id = add_video(source_key="claim_test_1", raw_path="r.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
            self.assertTrue(claim_video_for_publishing(vid_id, db_path=temp_db))
            self.assertEqual(get_video_by_id(vid_id, db_path=temp_db)["status"], "PUBLISHING")
            # Second concurrent claim must return False
            self.assertFalse(claim_video_for_publishing(vid_id, db_path=temp_db))

            # NEEDS_REVIEW video cannot be claimed
            vid2 = add_video(source_key="claim_test_2", raw_path="r2.mp4", account_name="acc1", status="NEEDS_REVIEW", db_path=temp_db)
            self.assertFalse(claim_video_for_publishing(vid2, db_path=temp_db))
        finally:
            self._cleanup_db(temp_db)

    def test_publish_vk_video_and_clips_and_errors(self):
        from modules.publisher import PublishFatalError, PublishTransientError, publish_vk_video

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tf.write(b"00" * 64)
            vpath = Path(tf.name)

        try:
            # 1) Standard VK Video mode (video.save -> multipart upload)
            calls = []

            def fake_post_video(url, **kwargs):
                calls.append((url, kwargs))
                if "video.save" in url:
                    return SimpleNamespace(
                        status_code=200,
                        ok=True,
                        json=lambda: {"response": {"upload_url": "https://vk-up.example/u1", "video_id": 456, "owner_id": -123}},
                    )
                return SimpleNamespace(status_code=200, ok=True, content=b'{"size":128}', text='{"size":128}', json=lambda: {"size": 128})

            with patch("modules.publisher.requests.post", side_effect=fake_post_video):
                res = publish_vk_video(vpath, "Title line\nBody", access_token="vk1.tok", group_id="-123", upload_mode="video")
            self.assertEqual(res, "vk:-123_456")
            self.assertIn("video.save", calls[0][0])
            self.assertEqual(calls[0][1]["data"]["group_id"], 123)
            self.assertIn("video_file", calls[1][1]["files"])

            # 2) VK Clips mode (shortVideo.create -> upload -> encodeProgress -> edit -> publish)
            clip_calls = []

            def fake_post_clips(url, **kwargs):
                clip_calls.append(url)
                if "shortVideo.create" in url:
                    return SimpleNamespace(
                        status_code=200,
                        ok=True,
                        json=lambda: {"response": {"upload_url": "https://vk-up.example/clip1", "video_id": 789, "owner_id": -123}},
                    )
                if "shortVideo.encodeProgress" in url:
                    return SimpleNamespace(status_code=200, ok=True, json=lambda: {"response": {"status": "ready"}})
                return SimpleNamespace(status_code=200, ok=True, text="1", json=lambda: {"response": 1})

            with patch("modules.publisher.requests.post", side_effect=fake_post_clips), patch("modules.publisher.time.sleep"):
                res_clip = publish_vk_video(vpath, "Clip desc", access_token="vk1.tok", group_id="123", upload_mode="clips")
            self.assertEqual(res_clip, "vk:-123_789")
            self.assertTrue(any("shortVideo.publish" in u for u in clip_calls))

            # 3) Transient VK error (code 6 rate limit) vs Fatal VK error (code 5 auth)
            with patch(
                "modules.publisher.requests.post",
                return_value=SimpleNamespace(status_code=200, ok=True, json=lambda: {"error": {"error_code": 6, "error_msg": "Too many requests"}}),
            ):
                with self.assertRaises(PublishTransientError):
                    publish_vk_video(vpath, "T", access_token="vk1.tok")

            with patch(
                "modules.publisher.requests.post",
                return_value=SimpleNamespace(status_code=200, ok=True, json=lambda: {"error": {"error_code": 5, "error_msg": "Invalid access_token"}}),
            ):
                with self.assertRaises(PublishFatalError):
                    publish_vk_video(vpath, "T", access_token="vk1.tok")
        finally:
            vpath.unlink(missing_ok=True)

    def test_publish_youtube_short_resumable_and_thumbnail_fallback(self):
        from modules.publisher import PublishTransientError, publish_youtube_short

        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf, tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as cf:
            tf.write(b"mp4bytes" * 32)
            cf.write(b"jpgbytes" * 16)
            vpath = Path(tf.name)
            cpath = Path(cf.name)

        try:
            init_payloads = []

            def fake_post(url, **kwargs):
                if "oauth2.googleapis.com/token" in url:
                    return SimpleNamespace(status_code=200, ok=True, json=lambda: {"access_token": "ya29.test_tok"})
                if "uploadType=resumable" in url:
                    init_payloads.append(kwargs.get("json"))
                    return SimpleNamespace(status_code=200, ok=True, text="", headers={"Location": "https://upload.yt.example/session1"})
                if "thumbnails/set" in url:
                    # Unverified channel thumbnail 403 must NOT fail short upload
                    return SimpleNamespace(status_code=403, ok=False, text="Forbidden")
                raise AssertionError(f"Unexpected POST url: {url}")

            def fake_put(url, **kwargs):
                self.assertEqual(url, "https://upload.yt.example/session1")
                return SimpleNamespace(status_code=200, ok=True, content=b'{"id":"ytShort99"}', json=lambda: {"id": "ytShort99"})

            with patch("modules.publisher.requests.post", side_effect=fake_post), patch(
                "modules.publisher.requests.put", side_effect=fake_put
            ), patch("modules.publisher.prepare_meta_compliant_cover", return_value=cpath):
                res = publish_youtube_short(
                    vpath,
                    caption="Крутой момент дня #юмор",
                    client_id="cid",
                    client_secret="csec",
                    refresh_token="rtok",
                    privacy_status="unlisted",
                    category_id="23",
                    cover_path=cpath,
                    made_for_kids=True,
                    default_tags="тренды, #юмор, клипы",
                )

            self.assertEqual(res, "yt:ytShort99")
            self.assertIn("#Shorts", init_payloads[0]["snippet"]["title"])
            self.assertEqual(init_payloads[0]["snippet"]["categoryId"], "23")
            self.assertEqual(init_payloads[0]["snippet"]["tags"], ["Shorts", "юмор", "тренды", "клипы"])
            self.assertEqual(init_payloads[0]["status"]["privacyStatus"], "unlisted")
            self.assertTrue(init_payloads[0]["status"]["selfDeclaredMadeForKids"])

            # Transient 503 during resumable init raises PublishTransientError
            with patch(
                "modules.publisher.requests.post",
                side_effect=[
                    SimpleNamespace(status_code=200, ok=True, json=lambda: {"access_token": "ya29.tok"}),
                    SimpleNamespace(status_code=503, ok=False, text="Backend Error"),
                ],
            ):
                with self.assertRaises(PublishTransientError):
                    publish_youtube_short(vpath, "Hi", "cid", "csec", "rtok")
        finally:
            vpath.unlink(missing_ok=True)
            cpath.unlink(missing_ok=True)

    def test_publish_due_video_dispatches_vk_and_youtube_without_r2(self):
        import asyncio
        from unittest.mock import AsyncMock
        from modules.database import add_video, get_db_connection as real_conn, get_video_by_id, init_db
        from modules.publisher import publish_due_video

        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                vk_mp4 = tmp / "vk_out.mp4"
                yt_mp4 = tmp / "yt_out.mp4"
                vk_mp4.write_bytes(b"vkmp4")
                yt_mp4.write_bytes(b"ytmp4")

                vk_id = add_video(source_key="disp_vk", raw_path="r1.mp4", account_name="vk1", platform="vk", status="APPROVED", db_path=temp_db)
                yt_id = add_video(source_key="disp_yt", raw_path="r2.mp4", account_name="yt1", platform="youtube", status="APPROVED", db_path=temp_db)
                with real_conn(temp_db) as conn:
                    conn.execute("UPDATE videos SET rendered_path=?, caption=? WHERE id=?", (str(vk_mp4), "VK cap", vk_id))
                    conn.execute("UPDATE videos SET rendered_path=?, caption=? WHERE id=?", (str(yt_mp4), "YT cap", yt_id))
                    conn.commit()

                cfg = {
                    "accounts": {
                        "vk1": {"platform": "vk", "vk_upload_mode": "video"},
                        "yt1": {"platform": "youtube", "yt_privacy": "public"},
                    }
                }
                vk_rec = get_video_by_id(vk_id, db_path=temp_db)
                yt_rec = get_video_by_id(yt_id, db_path=temp_db)

                with patch.dict(
                    os.environ,
                    {"VK_VK1_ACCESS_TOKEN": "vk.tok", "YT_YT1_CLIENT_ID": "cid", "YT_YT1_CLIENT_SECRET": "csec", "YT_YT1_REFRESH_TOKEN": "rtok"},
                ), patch("modules.publisher.send_telegram_alert", new=AsyncMock()), patch(
                    "modules.config.get_effective_cover_path", return_value=None
                ), patch(
                    "modules.publisher.publish_vk_video", return_value="vk:-100_200"
                ) as mock_vk, patch(
                    "modules.publisher.publish_youtube_short", return_value="yt:short777"
                ) as mock_yt:
                    self.assertTrue(asyncio.run(publish_due_video(vk_rec, cfg, db_path=temp_db)))
                    self.assertTrue(asyncio.run(publish_due_video(yt_rec, cfg, db_path=temp_db)))
                    # Concurrent/duplicate call on already POSTED video must return False without uploading
                    self.assertFalse(asyncio.run(publish_due_video(vk_rec, cfg, db_path=temp_db)))
                    mock_vk.assert_called_once()
                    mock_yt.assert_called_once()

                self.assertEqual(get_video_by_id(vk_id, db_path=temp_db)["status"], "POSTED")
                self.assertEqual(get_video_by_id(vk_id, db_path=temp_db)["ig_media_id"], "vk:-100_200")
                self.assertEqual(get_video_by_id(yt_id, db_path=temp_db)["status"], "POSTED")
                self.assertEqual(get_video_by_id(yt_id, db_path=temp_db)["ig_media_id"], "yt:short777")
            finally:
                self._cleanup_db(temp_db)

    def test_vps_scaling_volume_crosspost_and_fallback_backgrounds(self):
        import shutil
        from modules.collector import pick_accounts_for_distribution
        from modules.config import get_available_backgrounds, get_volume_breakdown

        fake_usage = (100 * 1024**3, 12 * 1024**3, 88 * 1024**3)
        with patch.dict(os.environ, {"RAILWAY_ENVIRONMENT": "", "RAILWAY_VOLUME_MOUNT_PATH": "", "VOLUME_LIMIT_MB": ""}), patch.object(
            shutil, "disk_usage", return_value=fake_usage
        ):
            v = get_volume_breakdown()
            self.assertGreater(v["total_mb"], 90000.0)
            self.assertGreater(v["free_mb"], 80000.0)

        cfg = {
            "distribution_mode": "crosspost_platforms",
            "accounts": {
                "acc1": {"platform": "instagram", "posts_per_day": 5, "credentials": {"ig_user_id": "1", "access_token": "EAA1"}},
                "vk1": {"platform": "vk", "posts_per_day": 5},
                "yt1": {"platform": "youtube", "posts_per_day": 5},
            },
        }
        with patch.dict(
            os.environ,
            {"VK_VK1_ACCESS_TOKEN": "vk.tok", "YT_YT1_CLIENT_ID": "cid", "YT_YT1_CLIENT_SECRET": "csec", "YT_YT1_REFRESH_TOKEN": "rtok"},
        ):
            picked = pick_accounts_for_distribution(cfg)
            self.assertEqual(set(picked), {"acc1", "vk1", "yt1"})

        # Backgrounds fallback for brand-new vk1/yt1 profile picks existing backgrounds
        bgs = get_available_backgrounds("vk_brand_new_test", cfg)
        self.assertIsInstance(bgs, list)
        self.assertGreaterEqual(len(bgs), 1)

    def test_studio_vk_youtube_verify_and_env_endpoints(self):
        client = TestClient(app)
        with patch.dict(
            os.environ,
            {
                "STUDIO_USER": "",
                "STUDIO_PASSWORD": "",
                "VK_VK1_ACCESS_TOKEN": "vk.env.tok",
                "YT_YT1_REFRESH_TOKEN": "yt.env.rtok",
            },
        ):
            r_env = client.get("/api/env")
            self.assertEqual(r_env.status_code, 200)
            env_data = r_env.json().get("env", {})
            self.assertEqual(env_data.get("VK_VK1_ACCESS_TOKEN"), "vk.env.tok")
            self.assertEqual(env_data.get("YT_YT1_REFRESH_TOKEN"), "yt.env.rtok")

            with patch(
                "modules.studio_ui.requests.post",
                return_value=SimpleNamespace(ok=True, status_code=200, json=lambda: {"response": [{"id": 777, "first_name": "Ivan", "last_name": "Petrov"}]}),
            ):
                rvk = client.post("/api/vk/verify-token", json={"account": "vk1", "token": "vk.tok"})
                self.assertEqual(rvk.status_code, 200)
                self.assertEqual(rvk.json()["status"], "ok")

            with patch("modules.publisher.get_youtube_access_token", return_value="ya29.ok"), patch(
                "modules.studio_ui.requests.get",
                return_value=SimpleNamespace(ok=True, status_code=200, json=lambda: {"items": [{"id": "UC123", "snippet": {"title": "My Shorts"}}]}),
            ):
                ryt = client.post("/api/youtube/verify-token", json={"account": "yt1", "client_id": "cid", "client_secret": "csec", "refresh_token": "rtok"})
                self.assertEqual(ryt.status_code, 200)
                self.assertEqual(ryt.json()["status"], "ok")
                self.assertEqual(ryt.json()["channel_title"], "My Shorts")

            r_html = client.get("/")
            self.assertEqual(r_html.status_code, 200)
            self.assertIn("yt-guide-details", r_html.text)
            self.assertIn("yt_category_id", r_html.text)
            self.assertIn("yt_made_for_kids", r_html.text)
            self.assertIn("yt_default_tags", r_html.text)
            self.assertIn("openVisualEditorForAccount", r_html.text)
            self.assertIn("copySettingsFromAccount", r_html.text)

    def test_studio_background_fallback_preview_and_copy_account_settings(self):
        from fastapi.testclient import TestClient
        from modules.studio_ui import app

        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            tmp_cfg = tmp / "config.yaml"
            # Create isolated fake root with fallback background in acc1 only (none in yt1)
            acc1_bgs = tmp / "assets" / "backgrounds" / "acc1"
            acc1_bgs.mkdir(parents=True, exist_ok=True)
            bg_file = acc1_bgs / "test_bg_shared.mp4"
            bg_file.write_bytes(b"fake_mp4")
            dummy_frame = tmp / "dummy_frame.jpg"
            dummy_frame.write_bytes(b"\xff\xd8\xff\xe0" + b"0" * 128)

            cfg_data = {
                "accounts": {
                    "acc1": {
                        "name": "acc1",
                        "platform": "instagram",
                        "banner_y": 140,
                        "circle_size": 760,
                        "shape": "rounded_square",
                        "corner_radius": 95,
                        "music_volume": 0.42,
                        "uniquify_enabled": True,
                        "mirror_circle": True,
                        "posts_per_day": 5,
                        "active_hours": "10:00-22:00",
                        "jitter_minutes": 15,
                        "instagram_account_id": "1784140000",
                    },
                    "yt1": {
                        "name": "yt1",
                        "platform": "youtube",
                        "yt_privacy": "unlisted",
                        "yt_category_id": "24",
                        "banner_y": 0,
                        "circle_size": 800,
                        "posts_per_day": 3,
                    },
                }
            }
            import yaml
            tmp_cfg.write_text(yaml.safe_dump(cfg_data, allow_unicode=True), encoding="utf-8")

            client = TestClient(app)
            with patch.dict(
                os.environ,
                {"STUDIO_USER": "", "STUDIO_PASSWORD": ""},
            ), patch("modules.studio_ui.PROJECT_ROOT", tmp), patch(
                "modules.config.PROJECT_ROOT", tmp
            ), patch("modules.studio_ui.get_config_path", return_value=tmp_cfg), patch(
                "modules.config.get_config_path", return_value=tmp_cfg
            ), patch("modules.studio_ui.get_cached_frame", return_value=dummy_frame):
                # 1) Background listing and preview for yt1 resolve fallback file from acc1 without 404
                r_list = client.get("/api/assets/backgrounds/yt1")
                self.assertEqual(r_list.status_code, 200)
                bgs = r_list.json()["backgrounds"]
                self.assertEqual(len(bgs), 1)
                self.assertEqual(bgs[0]["name"], "test_bg_shared.mp4")
                self.assertTrue(bgs[0]["is_fallback"])
                self.assertEqual(bgs[0]["source_account"], "acc1")

                r_prev = client.get(bgs[0]["url"])
                self.assertEqual(r_prev.status_code, 200)
                self.assertTrue(r_prev.headers["content-type"].startswith("image/"))

                # 2) Copy design, audio, uniquifier and schedule settings from acc1 -> yt1 (with backgrounds)
                r_copy = client.post(
                    "/api/accounts/yt1/copy-from/acc1",
                    json={"copy_backgrounds": True, "copy_caption": False},
                )
                self.assertEqual(r_copy.status_code, 200)
                res = r_copy.json()
                self.assertEqual(res["status"], "ok")
                yt_cfg = res["account_config"]
                self.assertEqual(yt_cfg["banner_y"], 140)
                self.assertEqual(yt_cfg["circle_size"], 760)
                self.assertEqual(yt_cfg["shape"], "rounded_square")
                self.assertEqual(yt_cfg["corner_radius"], 95)
                self.assertEqual(yt_cfg["music_volume"], 0.42)
                self.assertTrue(yt_cfg["mirror_circle"])
                self.assertEqual(yt_cfg["posts_per_day"], 5)
                self.assertEqual(yt_cfg["active_hours"], "10:00-22:00")
                self.assertEqual(yt_cfg["jitter_minutes"], 15)
                # Platform & YouTube-specific fields must remain intact
                self.assertEqual(yt_cfg["platform"], "youtube")
                self.assertEqual(yt_cfg["yt_privacy"], "unlisted")
                self.assertEqual(yt_cfg["yt_category_id"], "24")
                self.assertNotIn("instagram_account_id", yt_cfg)
                # Copied background exists inside yt1 uploads folder
                self.assertIn("test_bg_shared.mp4", res["copied_backgrounds"])
                self.assertTrue((tmp / "data" / "uploads" / "backgrounds" / "yt1" / "test_bg_shared.mp4").exists())

    def test_bot_platform_status_and_filtered_youtube_queue(self):
        import asyncio
        from unittest.mock import AsyncMock
        from modules.bot_control import get_account_card_view, get_status_view, show_approved_queue_list
        from modules.database import add_video, get_db_connection as real_conn, init_db, update_video

        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            v_ig = add_video(source_key="q_ig_only", raw_path="r1.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
            update_video(v_ig, scheduled_at="2026-12-05T12:00:00+00:00", caption="IG video", db_path=temp_db)

            cfg = {
                "distribution_mode": "round_robin",
                "accounts": {
                    "acc1": {"platform": "instagram", "posts_per_day": 3},
                    "yt1": {"platform": "youtube", "yt_privacy": "public", "posts_per_day": 3},
                },
            }
            fake_accs = [
                {"name": "acc1", "platform": "instagram", "badge": "📸 IG", "is_paused": False, "pause_reason": "", "posts_per_day": 3, "default_caption": "", "ig_reel_mode": "regular", "uniquify_enabled": True, "mirror_circle": False},
                {"name": "yt1", "platform": "youtube", "badge": "▶️ YT", "is_paused": False, "pause_reason": "", "posts_per_day": 3, "default_caption": "", "yt_privacy": "public", "uniquify_enabled": True, "mirror_circle": False},
            ]

            with patch("modules.bot_control.load_config", return_value=cfg), patch(
                "modules.bot_control.sync_and_get_accounts", return_value=fake_accs
            ), patch(
                "modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_conn(temp_db)
            ), patch("modules.bot_control.get_daily_posted_count", return_value=0), patch(
                "modules.collector.is_account_configured", return_value=True
            ):
                # 1) Status shows per-platform breakdown and quick YouTube queue/crosspost buttons
                st_txt, st_kb = get_status_view(cfg)
                self.assertIn("По площадкам сейчас", st_txt)
                self.assertIn("📸 Instagram: 📅 в очереди <b>1</b>", st_txt)
                self.assertIn("▶️ YouTube: 📅 в очереди <b>0</b>", st_txt)
                st_cbs = [b.callback_data for row in st_kb.inline_keyboard for b in row]
                self.assertIn("queue_plat_youtube", st_cbs)
                self.assertIn("enable_crosspost_mode", st_cbs)

                # 2) Empty YouTube queue shows transparent diagnostics + crosspost CTA
                msg_empty_yt = SimpleNamespace(answer=AsyncMock())
                asyncio.run(show_approved_queue_list(msg_empty_yt, platform_filter="youtube"))
                yt_empty_txt = msg_empty_yt.answer.call_args[0][0]
                yt_empty_cbs = [b.callback_data for row in msg_empty_yt.answer.call_args[1]["reply_markup"].inline_keyboard for b in row]
                self.assertIn("0 шт.", yt_empty_txt)
                self.assertIn("enable_crosspost_mode", yt_empty_cbs)
                self.assertIn("queue_plat_all", yt_empty_cbs)

                # 3) Profile card for yt1 shows pipeline counts and queue_acc_yt1 button
                yt_card_txt, yt_card_kb = get_account_card_view("yt1", cfg)
                self.assertIn("Статус роликов профиля", yt_card_txt)
                self.assertIn("queue_acc_yt1", [b.callback_data for row in yt_card_kb.inline_keyboard for b in row])

                # 4) Once YouTube video is queued, YouTube filter shows only YouTube item and pubnow for it
                v_yt = add_video(source_key="q_yt_item", raw_path="r2.mp4", account_name="yt1", platform="youtube", status="APPROVED", db_path=temp_db)
                update_video(v_yt, scheduled_at="2026-12-05T13:00:00+00:00", caption="YT Short", db_path=temp_db)
                msg_yt = SimpleNamespace(answer=AsyncMock())
                asyncio.run(show_approved_queue_list(msg_yt, platform_filter="youtube"))
                yt_txt = msg_yt.answer.call_args[0][0]
                yt_cbs = [b.callback_data for row in msg_yt.answer.call_args[1]["reply_markup"].inline_keyboard for b in row]
                self.assertIn(f"#{v_yt}", yt_txt)
                self.assertNotIn(f"#{v_ig}", yt_txt)
                self.assertIn(f"pubnow_{v_yt}", yt_cbs)
        finally:
            self._cleanup_db(temp_db)

    def test_collector_paused_exclusion_starved_clone_and_scoped_purge(self):
        import asyncio
        from unittest.mock import AsyncMock
        import modules.collector as col
        from modules.bot_control import cb_ask_clear_queue, cb_clone_account_videos, cb_do_clear_queue, cb_trigger_collect
        from modules.database import (
            add_video,
            clone_ready_videos_to_account,
            compute_file_sha256,
            get_db_connection as real_conn,
            get_paused_account_names,
            get_queue_counts_by_account,
            get_video_by_id,
            init_db,
            purge_queue_scope,
            set_account_paused,
            update_video,
        )

        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                rendered_mp4 = tmp / "ig_ready_1.mp4"
                rendered_mp4.write_bytes(b"rendered-reel-mp4-data-12345")
                raw_hash = compute_file_sha256(rendered_mp4)

                # Simulate acc1 having 6 queued videos (collected earlier under round_robin -> hash:all)
                v_ids = []
                for idx in range(6):
                    vid = add_video(
                        source_key=f"tg_ch_{idx}",
                        raw_path="",
                        account_name="acc1",
                        caption=f"Clip {idx}",
                        status="APPROVED",
                        content_hash=f"{raw_hash}_{idx}",
                        platform="all",
                        db_path=temp_db,
                    )
                    if idx == 0:
                        update_video(vid, rendered_path=str(rendered_mp4), scheduled_at="2026-12-06T10:00:00+00:00", db_path=temp_db)
                    v_ids.append(vid)

                cfg = {
                    "distribution_mode": "crosspost_platforms",
                    "telegram": {"channels": ["ch_a"], "max_queue_buffer": 5},
                    "accounts": {
                        "acc1": {"platform": "instagram", "posts_per_day": 3},
                        "yt1": {"platform": "youtube", "yt_privacy": "public", "posts_per_day": 3},
                    },
                }

                # 1) Clone ready video from acc1 (which had platform='all' hash) -> yt1 must SUCCEED once & dedup twice
                with patch("modules.database.PROJECT_ROOT", tmp), patch("modules.config.PROJECT_ROOT", tmp):
                    res1 = clone_ready_videos_to_account("acc1", "yt1", cfg=cfg, limit=5, db_path=temp_db)
                    self.assertEqual(res1["cloned"], 1)
                    yt_id = res1["items"][0]["id"]
                    yt_row = get_video_by_id(yt_id, db_path=temp_db)
                    self.assertEqual(yt_row["account_name"], "yt1")
                    self.assertEqual(yt_row["status"], "APPROVED")
                    yt_file = Path(yt_row["rendered_path"])
                    self.assertTrue(yt_file.exists())

                    # Second clone attempt skips cleanly
                    res2 = clone_ready_videos_to_account("acc1", "yt1", cfg=cfg, limit=5, db_path=temp_db)
                    self.assertEqual(res2["cloned"], 0)
                    self.assertEqual(res2["skipped"], 6)

                    # 2) Purge ONLY acc1 queue: acc1 cleared + ig_ready_1.mp4 removed, while yt1 video + file stay intact!
                    purge_res = purge_queue_scope(account_name="acc1", cfg=cfg, db_path=temp_db)
                    self.assertEqual(purge_res["cleared"], 6)
                    self.assertFalse(rendered_mp4.exists())
                    self.assertTrue(yt_file.exists())
                    self.assertEqual(get_video_by_id(yt_id, db_path=temp_db)["status"], "APPROVED")

                # 3) Collector excludes paused account videos from blocking active accounts
                set_account_paused("acc1", True, reason="off", db_path=temp_db)
                for j in range(6):
                    add_video(source_key=f"tg_paused_{j}", raw_path="", account_name="acc1", status="APPROVED", db_path=temp_db)

                col_calls = []
                with patch.object(col, "init_db"), patch.object(col, "load_config", return_value=cfg), patch(
                    "modules.config.get_volume_breakdown", return_value={"total_mb": 500, "used_mb": 100, "free_mb": 400, "used_pct": 20}
                ), patch.object(col, "count_active_queue", side_effect=lambda: col.count_active_queue.__wrapped__() if hasattr(col.count_active_queue, "__wrapped__") else 7), patch.object(
                    col, "get_queue_counts_by_account", side_effect=lambda: get_queue_counts_by_account(db_path=temp_db)
                ), patch.object(
                    col, "get_paused_account_names", side_effect=lambda: get_paused_account_names(db_path=temp_db)
                ), patch.object(
                    col, "is_account_configured", side_effect=lambda acc, _c=None: acc == "yt1"
                ), patch.object(
                    col, "collect_from_channel", side_effect=lambda ch, _cfg, max_needed: col_calls.append((ch, max_needed)) or 1
                ):
                    got = col.collect_from_all_channels()
                self.assertGreaterEqual(got, 1)
                self.assertTrue(len(col_calls) >= 1)

                # 4) Bot trigger_collect shows helpful buttons when buffer is full
                cb_tc = SimpleNamespace(
                    from_user=SimpleNamespace(id=1),
                    data="trigger_collect",
                    answer=AsyncMock(),
                    message=SimpleNamespace(answer=AsyncMock()),
                )
                with patch("modules.bot_control._is_tg_admin", return_value=True), patch(
                    "modules.collector.collect_from_all_channels",
                    return_value=(0, "🛡️ <b>Буфер очереди полон (6 из 6)!</b>"),
                ), patch("modules.bot_control.load_config", return_value=cfg), patch(
                    "modules.bot_control.sync_and_get_accounts",
                    return_value=[{"name": "yt1", "platform": "youtube", "is_paused": False, "posts_per_day": 3}],
                ), patch("modules.bot_control._get_account_pipeline_stats", return_value={}), patch(
                    "modules.bot_control._find_clone_source_for_account", return_value=None
                ), patch("modules.collector.is_account_configured", return_value=True):
                    asyncio.run(cb_trigger_collect(cb_tc))
                tc_cbs = [b.callback_data for row in cb_tc.message.answer.call_args[1]["reply_markup"].inline_keyboard for b in row]
                self.assertIn("ask_clr_all", tc_cbs)
                self.assertIn("view_approved_queue", tc_cbs)

                # 5) Confirmation screen & clear handler work without touching wrong scope
                cb_ask = SimpleNamespace(
                    from_user=SimpleNamespace(id=1),
                    data="ask_clr_plat_youtube",
                    answer=AsyncMock(),
                    message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
                )
                with patch("modules.bot_control._is_tg_admin", return_value=True):
                    asyncio.run(cb_ask_clear_queue(cb_ask))
                ask_cbs = [b.callback_data for row in cb_ask.message.edit_text.call_args[1]["reply_markup"].inline_keyboard for b in row]
                self.assertIn("do_clr_plat_youtube", ask_cbs)
                self.assertIn("queue_plat_youtube", ask_cbs)
            finally:
                self._cleanup_db(temp_db)

    def test_audit_regressions_pause_menu_immediate_publish_and_data_stats(self):
        import asyncio
        import shutil
        from unittest.mock import AsyncMock
        from modules.bot_control import show_pause_menu
        from modules.config import get_data_dir_stats
        from modules.database import add_video, init_db, prepare_video_for_immediate_publish

        # 1) show_pause_menu runs without NameError across multi-platform accounts
        msg = SimpleNamespace(answer=AsyncMock())
        cfg = {
            "accounts": {
                "acc1": {"platform": "instagram"},
                "vk1": {"platform": "vk"},
                "yt1": {"platform": "youtube"},
            }
        }
        with patch("modules.bot_control.load_config", return_value=cfg), patch(
            "modules.bot_control.sync_and_get_accounts",
            return_value=[
                {"name": "acc1", "badge": "📸 IG", "is_paused": 0, "pause_reason": ""},
                {"name": "vk1", "badge": "💙 VK", "is_paused": 1, "pause_reason": "test"},
                {"name": "yt1", "badge": "▶️ YouTube", "is_paused": 0, "pause_reason": ""},
            ],
        ):
            asyncio.run(show_pause_menu(msg))
        text_sent = msg.answer.call_args[0][0]
        self.assertIn("💙 VK", text_sent)
        self.assertIn("▶️ YouTube", text_sent)

        # 2) prepare_video_for_immediate_publish rejects NEW/POSTED, allows NEEDS_REVIEW
        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            id_new = add_video(source_key="imm_new", raw_path="n.mp4", account_name="acc1", status="NEW", db_path=temp_db)
            id_posted = add_video(source_key="imm_post", raw_path="p.mp4", account_name="acc1", status="POSTED", db_path=temp_db)
            id_rev = add_video(source_key="imm_rev", raw_path="r.mp4", account_name="acc1", status="NEEDS_REVIEW", db_path=temp_db)
            self.assertFalse(prepare_video_for_immediate_publish(id_new, "2026-01-01T00:00:00+00:00", db_path=temp_db))
            self.assertFalse(prepare_video_for_immediate_publish(id_posted, "2026-01-01T00:00:00+00:00", db_path=temp_db))
            self.assertTrue(prepare_video_for_immediate_publish(id_rev, "2026-01-01T00:00:00+00:00", db_path=temp_db))
        finally:
            self._cleanup_db(temp_db)

        # 3) get_data_dir_stats scales cleanly on VPS disks > 1 GB
        fake_usage = (50 * 1024**3, 10 * 1024**3, 40 * 1024**3)
        with patch.dict(os.environ, {"RAILWAY_ENVIRONMENT": "", "RAILWAY_VOLUME_MOUNT_PATH": "", "VOLUME_LIMIT_MB": ""}), patch.object(
            shutil, "disk_usage", return_value=fake_usage
        ):
            st = get_data_dir_stats()
            self.assertGreater(st["limit_mb"], 40000.0)

    def test_approved_queue_menu_platforms_view_and_youtube_web_oauth(self):
        import asyncio
        from urllib.parse import parse_qs, urlparse
        from unittest.mock import AsyncMock
        from modules.bot_control import (
            get_platforms_view,
            get_settings_view,
            handle_user_text,
            show_approved_queue_list,
            user_waiting_vk_token,
        )
        from modules.database import add_video, get_db_connection as real_conn, init_db, update_video

        # 1) show_approved_queue_list renders APPROVED items without NameError ('cfg' defined)
        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            v1 = add_video(source_key="q_ig", raw_path="r1.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
            v2 = add_video(source_key="q_vk", raw_path="r2.mp4", account_name="vk1", status="APPROVED", db_path=temp_db)
            update_video(v1, scheduled_at="2026-11-27T18:00:00+00:00", caption="IG post", db_path=temp_db)
            update_video(v2, scheduled_at="2026-11-27T19:00:00+00:00", caption="VK post", db_path=temp_db)

            cfg = {
                "accounts": {
                    "acc1": {"platform": "instagram", "posts_per_day": 3},
                    "vk1": {"platform": "vk", "posts_per_day": 3, "vk_upload_mode": "clips"},
                }
            }
            msg = SimpleNamespace(answer=AsyncMock())
            with patch("modules.bot_control.load_config", return_value=cfg), patch(
                "modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_conn(temp_db)
            ):
                asyncio.run(show_approved_queue_list(msg))
            rendered = msg.answer.call_args[0][0]
            self.assertNotIn("Ошибка очереди", rendered)
            self.assertIn("📸 IG", rendered)
            self.assertIn("💙 VK", rendered)
        finally:
            self._cleanup_db(temp_db)

        # 2) Settings includes menu_platforms button; get_platforms_view lists readiness & VK URL token parsing works
        _, settings_kb = get_settings_view(cfg)
        cbs = [b.callback_data for row in settings_kb.inline_keyboard for b in row]
        self.assertIn("menu_platforms", cbs)

        with patch.dict(os.environ, {"VK_VK1_ACCESS_TOKEN": "vk1.valid_tok"}):
            with patch("modules.bot_control.sync_and_get_accounts", return_value=[
                {"name": "acc1", "platform": "instagram", "badge": "📸 IG", "is_paused": 0, "posts_per_day": 3},
                {"name": "vk1", "platform": "vk", "badge": "💙 VK", "is_paused": 0, "posts_per_day": 3},
            ]):
                plat_txt, plat_kb = get_platforms_view(cfg)
                self.assertIn("💙 VK", plat_txt)
                self.assertIn("Ключ задан", plat_txt)
                p_cbs = [b.callback_data for row in plat_kb.inline_keyboard for b in row]
                self.assertIn("add_plat_vk", p_cbs)
                self.assertIn("add_plat_youtube", p_cbs)

        # Interactive VK redirect URL token extraction
        uid = 777666
        user_waiting_vk_token[uid] = "vk1"
        status_msg = SimpleNamespace(edit_text=AsyncMock())
        msg_tok = SimpleNamespace(
            from_user=SimpleNamespace(id=uid),
            text="https://oauth.vk.com/blank.html#access_token=vk1.a.superSecretTokenValue12345&expires_in=0&user_id=99",
            reply=AsyncMock(return_value=status_msg),
        )
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "requests.post",
            return_value=SimpleNamespace(json=lambda: {"response": [{"id": 99, "first_name": "Pavel", "last_name": "D"}]}),
        ), patch("modules.bot_control._persist_bot_env_vars") as mock_save_env, patch(
            "modules.bot_control.get_platforms_view", return_value=("OK", None)
        ):
            asyncio.run(handle_user_text(msg_tok))
        mock_save_env.assert_called_once_with({"VK_VK1_ACCESS_TOKEN": "vk1.a.superSecretTokenValue12345"})
        self.assertIn("сохранён", status_msg.edit_text.call_args[0][0])

        # 3) Studio Web OAuth2 for YouTube (/api/youtube/oauth/start -> /callback -> /exchange)
        client = TestClient(app)
        with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}), patch(
            "modules.studio_ui._persist_env_updates"
        ) as mock_persist:
            r_start = client.post(
                "/api/youtube/oauth/start",
                json={"account": "yt1", "client_id": "cid123", "client_secret": "sec456", "origin": "https://app.example.com"},
            )
            self.assertEqual(r_start.status_code, 200)
            sdata = r_start.json()
            self.assertEqual(sdata["status"], "ok")
            state_val = parse_qs(urlparse(sdata["auth_url"]).query)["state"][0]

            with patch(
                "modules.studio_ui.requests.post",
                return_value=SimpleNamespace(ok=True, status_code=200, json=lambda: {"refresh_token": "1//web_rtok_xyz"}),
            ):
                r_cb = client.get(f"/api/youtube/oauth/callback?code=authcode99&state={state_val}")
            self.assertEqual(r_cb.status_code, 200)
            self.assertIn("yt1", r_cb.text)
            mock_persist.assert_any_call({
                "YT_YT1_CLIENT_ID": "cid123",
                "YT_YT1_CLIENT_SECRET": "sec456",
                "YT_YT1_REFRESH_TOKEN": "1//web_rtok_xyz",
            })

    def test_trial_reels_api_fallback_mirror_circle_and_bot_cycle(self):
        import asyncio
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock
        from modules.bot_control import cb_toggle_ig_trial_mode
        from modules.database import add_video, get_db_connection as real_conn, get_video_by_id, init_db
        from modules.publisher import InstagramPublishError, publish_due_video, publish_reel
        from modules.renderer import render_reel

        # 1) publish_reel with trial_params sends JSON body with graduation_strategy & share_to_feed=False
        req_calls = []

        def fake_post(url, **kwargs):
            req_calls.append((url, kwargs))
            if url.endswith("/media"):
                return SimpleNamespace(ok=True, status_code=200, json=lambda: {"id": "cont_tr_1"})
            return SimpleNamespace(ok=True, status_code=200, json=lambda: {"id": "media_tr_1"})

        with patch("modules.publisher.requests.post", side_effect=fake_post), patch(
            "modules.publisher.requests.get",
            return_value=SimpleNamespace(ok=True, status_code=200, json=lambda: {"status_code": "FINISHED"}),
        ), patch("modules.publisher.time.sleep"):
            mid = publish_reel(
                ig_user_id="12345",
                access_token="EAAtest",
                video_public_url="https://cdn.example/v.mp4",
                caption="SEO keywords here",
                trial_params={"graduation_strategy": "SS_PERFORMANCE"},
            )
        self.assertEqual(mid, "media_tr_1")
        media_call_kw = req_calls[0][1]
        self.assertEqual(media_call_kw["json"]["trial_params"], {"graduation_strategy": "SS_PERFORMANCE"})
        self.assertFalse(media_call_kw["json"]["share_to_feed"])

        # 2) publish_due_video falls back cleanly from Trial Reel rejection (2207075) to regular Reel
        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                vfile = tmp / "ig_trial.mp4"
                vfile.write_bytes(b"mp4")
                vid_id = add_video(source_key="tr_fb_1", raw_path="r.mp4", account_name="acc1", status="APPROVED", db_path=temp_db)
                with real_conn(temp_db) as conn:
                    conn.execute("UPDATE videos SET rendered_path=?, caption=? WHERE id=?", (str(vfile), "Cap", vid_id))
                    conn.commit()
                rec = get_video_by_id(vid_id, db_path=temp_db)
                cfg = {
                    "accounts": {
                        "acc1": {
                            "platform": "instagram",
                            "ig_reel_mode": "trial_auto",
                            "credentials": {"ig_user_id": "111", "access_token": "EAA1"},
                        }
                    }
                }

                @asynccontextmanager
                async def fake_pub_url(_p):
                    yield "https://cdn.example/ig_trial.mp4"

                with patch("modules.publisher.is_r2_configured", return_value=True), patch(
                    "modules.publisher.async_temp_public_video_url", side_effect=fake_pub_url
                ), patch("modules.config.get_effective_cover_path", return_value=None), patch(
                    "modules.publisher.send_telegram_alert", new=AsyncMock()
                ), patch(
                    "modules.publisher.publish_reel",
                    side_effect=[InstagramPublishError("Trial error subcode 2207075"), "ig_regular_ok_999"],
                ) as mock_pr:
                    ok = asyncio.run(publish_due_video(rec, cfg, db_path=temp_db))
                self.assertTrue(ok)
                self.assertEqual(mock_pr.call_count, 2)
                self.assertEqual(get_video_by_id(vid_id, db_path=temp_db)["status"], "POSTED")
                self.assertEqual(get_video_by_id(vid_id, db_path=temp_db)["ig_media_id"], "ig_regular_ok_999")
            finally:
                self._cleanup_db(temp_db)

        # 3) render_reel(mirror_circle=True) adds hflip ONLY on [1:v] and preserves low-RAM FFmpeg flags
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            c, b, ban, out, m = tmp / "c.mp4", tmp / "b.mp4", tmp / "ban.mov", tmp / "o.mp4", tmp / "m.png"
            for f in (c, b, ban):
                f.write_bytes(b"0")
            captured_cmds = []

            def fake_run(cmd, **kwargs):
                captured_cmds.append(cmd)
                return SimpleNamespace(returncode=0, stderr="")

            with patch("modules.renderer.get_duration", return_value=10.0), patch(
                "modules.renderer.has_audio_stream", return_value=True
            ), patch("modules.renderer.ensure_mask"), patch("modules.renderer.ensure_circle_shadow"), patch(
                "modules.renderer.ensure_circle_border"
            ), patch("modules.renderer.subprocess.run", side_effect=fake_run):
                render_reel(c, b, ban, output_path=out, mask_path=m, mirror_circle=True, uniquify_enabled=False)

            cmd = captured_cmds[0]
            fc = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("[1:v]setsar=1,hflip,crop=", fc)
            self.assertNotIn("[3:v]hflip", fc)
            self.assertIn("-threads", cmd)
            self.assertIn("ultrafast", cmd)
            self.assertIn("25", cmd)
            self.assertIn("4000k", cmd)

        # 4) Bot Trial mode toggle cycles regular -> trial_auto -> trial_manual -> regular
        state_cfg = {"accounts": {"acc1": {"platform": "instagram", "ig_reel_mode": "regular"}}}
        cb = SimpleNamespace(
            from_user=SimpleNamespace(id=1),
            data="ig_mode_acc1",
            answer=AsyncMock(),
            message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
        )
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.load_config", return_value=state_cfg
        ), patch("modules.bot_control.save_config"), patch(
            "modules.bot_control.get_platforms_view", return_value=("txt", None)
        ):
            asyncio.run(cb_toggle_ig_trial_mode(cb))
            self.assertEqual(state_cfg["accounts"]["acc1"]["ig_reel_mode"], "trial_auto")
            asyncio.run(cb_toggle_ig_trial_mode(cb))
            self.assertEqual(state_cfg["accounts"]["acc1"]["ig_reel_mode"], "trial_manual")
            asyncio.run(cb_toggle_ig_trial_mode(cb))
            self.assertEqual(state_cfg["accounts"]["acc1"]["ig_reel_mode"], "regular")

    def test_final_audit_fixes_reviewer_caption_limit_and_oauth_security(self):
        import main
        from modules.reviewer import review_video
        from modules.studio_ui import _YT_OAUTH_STATES

        # 1) No local shadowing of send_telegram_alert inside render_worker_loop
        self.assertNotIn("send_telegram_alert", main.render_worker_loop.__code__.co_varnames)

        # 2) _resolve_render_caption appends default footer + clamps cleanly at 2200 chars
        long_ai = "A" * 2500
        cap = main._resolve_render_caption(
            {},
            {"default_caption": "Follow @brand"},
            {},
            {"caption": long_ai, "ai_used": True},
        )
        self.assertLessEqual(len(cap), 2200)
        self.assertTrue(cap.endswith("Follow @brand"))

        # 3) review_video preserves ai_used=True from run_ai_review
        with patch("modules.reviewer.check_technical_quality", return_value=(True, "ok")), patch(
            "modules.reviewer.run_ai_review",
            return_value={"passed": True, "is_ad": False, "reason": "ok", "caption": "SEO line #test", "ai_used": True},
        ):
            res = review_video(Path("dummy.mp4"))
        self.assertTrue(res["ai_used"])
        self.assertEqual(res["caption"], "SEO line #test")

        # 4) OAuth callback enforces 900s TTL & redacts live access_token on missing refresh_token
        client = TestClient(app)
        _YT_OAUTH_STATES["expired_st"] = {
            "account": "yt1",
            "client_id": "cid",
            "client_secret": "sec",
            "redirect_uri": "https://ex/cb",
            "ts": time.time() - 1000,
        }
        r_exp = client.get("/api/youtube/oauth/callback?code=c1&state=expired_st")
        self.assertEqual(r_exp.status_code, 400)

        _YT_OAUTH_STATES["leak_st"] = {
            "account": "yt1",
            "client_id": "cid",
            "client_secret": "sec",
            "redirect_uri": "https://ex/cb",
            "ts": time.time(),
        }
        with patch(
            "modules.studio_ui.requests.post",
            return_value=SimpleNamespace(ok=True, status_code=200, json=lambda: {"access_token": "ya29.SECRET_LEAK_TOKEN"}),
        ):
            r_no_ref = client.get("/api/youtube/oauth/callback?code=c2&state=leak_st")
        self.assertEqual(r_no_ref.status_code, 400)
        self.assertNotIn("ya29.SECRET_LEAK_TOKEN", r_no_ref.text)

    def test_beginner_ux_platform_counts_account_card_guides_and_circle_uniquify(self):
        import asyncio
        from unittest.mock import AsyncMock
        from modules.bot_control import (
            cb_account_card_action,
            cb_toggle_ai_reviewer,
            get_account_card_view,
            get_growth_guide_view,
            get_guide_view,
            get_platforms_view,
            get_settings_view,
            get_status_view,
        )
        from modules.renderer import render_reel
        from modules.studio_ui import HTML_TEMPLATE

        cfg = {
            "ai_reviewer": {"enabled": False},
            "accounts": {
                "acc1": {"platform": "instagram", "ig_reel_mode": "trial_auto", "posts_per_day": 5, "uniquify_enabled": True, "mirror_circle": False},
                "vk1": {"platform": "vk", "vk_upload_mode": "clips", "posts_per_day": 3, "uniquify_enabled": True},
                "yt1": {"platform": "youtube", "yt_privacy": "public", "posts_per_day": 3, "uniquify_enabled": False},
            },
        }
        fake_accounts = [
            {"name": "acc1", "platform": "instagram", "badge": "📸 IG", "is_paused": False, "pause_reason": "", "posts_per_day": 5, "default_caption": "", "ig_reel_mode": "trial_auto", "uniquify_enabled": True, "mirror_circle": False},
            {"name": "vk1", "platform": "vk", "badge": "💙 VK", "is_paused": False, "pause_reason": "", "posts_per_day": 3, "default_caption": "", "vk_upload_mode": "clips", "uniquify_enabled": True, "mirror_circle": False},
            {"name": "yt1", "platform": "youtube", "badge": "▶️ YT", "is_paused": False, "pause_reason": "", "posts_per_day": 3, "default_caption": "", "yt_privacy": "public", "uniquify_enabled": False, "mirror_circle": False},
        ]

        temp_db = self._make_temp_db()
        try:
            from modules.database import get_db_connection as real_conn, init_db
            init_db(temp_db)
            with patch("modules.bot_control.load_config", return_value=cfg), patch(
                "modules.bot_control.sync_and_get_accounts", return_value=fake_accounts
            ), patch(
                "modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_conn(temp_db)
            ), patch("modules.bot_control.get_daily_posted_count", return_value=0), patch(
                "modules.collector.is_account_configured", return_value=True
            ):
                st_txt, st_kb = get_status_view(cfg)
                self.assertIn("📸 IG: <b>1</b> · 💙 VK: <b>1</b> · ▶️ YT: <b>1</b>", st_txt)
                self.assertIn("open_guide", [b.callback_data for row in st_kb.inline_keyboard for b in row])

                pl_txt, pl_kb = get_platforms_view(cfg)
                self.assertIn("📸 Instagram: <b>1</b> · 💙 VK: <b>1</b> · ▶️ YouTube: <b>1</b>", pl_txt)
                pl_cbs = [b.callback_data for row in pl_kb.inline_keyboard for b in row]
                self.assertIn("acc_card_acc1", pl_cbs)
                self.assertIn("open_growth_guide", pl_cbs)

                set_txt, set_kb = get_settings_view(cfg)
                self.assertIn("Панель управления Reels Factory", set_txt)
                set_cbs = [b.callback_data for row in set_kb.inline_keyboard for b in row]
                self.assertIn("toggle_ai_reviewer", set_cbs)
                self.assertIn("open_guide", set_cbs)

                card_txt, card_kb = get_account_card_view("acc1", cfg)
                self.assertIn("acc1", card_txt)
                self.assertIn("SS_PERFORMANCE", card_txt)
                card_cbs = [b.callback_data for row in card_kb.inline_keyboard for b in row]
                self.assertIn("card_uniq_acc1", card_cbs)
                self.assertIn("card_mirror_acc1", card_cbs)
                self.assertIn("card_ig_mode_acc1", card_cbs)
        finally:
            self._cleanup_db(temp_db)

        # Guides render cleanly
        g_txt, g_kb = get_guide_view()
        self.assertIn("Автопилот", g_txt)
        self.assertIsNotNone(g_kb)
        gg_txt, _ = get_growth_guide_view()
        self.assertIn("Trial Reels", gg_txt)
        self.assertIn("хештег", gg_txt.lower())

        # Card actions mutate account settings safely
        cb_make = lambda data: SimpleNamespace(
            from_user=SimpleNamespace(id=1),
            data=data,
            answer=AsyncMock(),
            message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
        )
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.load_config", return_value=cfg
        ), patch("modules.bot_control.save_config"), patch(
            "modules.bot_control.get_account_card_view", return_value=("ok", None)
        ), patch("modules.bot_control.get_settings_view", return_value=("ok", None)):
            asyncio.run(cb_account_card_action(cb_make("card_mirror_acc1")))
            self.assertTrue(cfg["accounts"]["acc1"]["mirror_circle"])
            asyncio.run(cb_account_card_action(cb_make("card_uniq_acc1")))
            self.assertFalse(cfg["accounts"]["acc1"]["uniquify_enabled"])
            asyncio.run(cb_account_card_action(cb_make("card_vk_mode_vk1")))
            self.assertEqual(cfg["accounts"]["vk1"]["vk_upload_mode"], "video")
            asyncio.run(cb_account_card_action(cb_make("card_yt_priv_yt1")))
            self.assertEqual(cfg["accounts"]["yt1"]["yt_privacy"], "unlisted")
            asyncio.run(cb_toggle_ai_reviewer(cb_make("toggle_ai_reviewer")))
            self.assertTrue(cfg["ai_reviewer"]["enabled"])

        # Renderer uniquify_enabled=True applies circle zoom crop & color eq while keeping low-RAM flags
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            c, b, ban, out, m = tmp / "c.mp4", tmp / "b.mp4", tmp / "ban.mov", tmp / "o.mp4", tmp / "m.png"
            for f in (c, b, ban):
                f.write_bytes(b"0")
            captured = []
            with patch("modules.renderer.get_duration", return_value=10.0), patch(
                "modules.renderer.has_audio_stream", return_value=True
            ), patch("modules.renderer.ensure_mask"), patch("modules.renderer.ensure_circle_shadow"), patch(
                "modules.renderer.ensure_circle_border"
            ), patch(
                "modules.renderer.subprocess.run",
                side_effect=lambda cmd, **kw: (captured.append(cmd), SimpleNamespace(returncode=0, stderr=""))[1],
            ):
                render_reel(c, b, ban, output_path=out, mask_path=m, uniquify_enabled=True)
            cmd = captured[0]
            fc = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("[1:v]setsar=1,crop='min(iw,ih)*0.", fc)
            self.assertIn("[c_vid]", fc)
            self.assertIn("-map_metadata", cmd)
            self.assertIn("-threads", cmd)
            self.assertIn("ultrafast", cmd)

        # Studio UI contains platform summary container
        self.assertIn('id="platformCountsSummary"', HTML_TEMPLATE)

    def test_post_audit_resilience_guards(self):
        import asyncio
        from unittest.mock import AsyncMock
        from modules.bot_control import _fit_tg_html_escaped, cb_account_card_action, cb_reject, sync_and_get_accounts
        from modules.config import load_config, save_config
        from modules.database import add_video, get_db_connection as real_conn, get_video_by_id, init_account, init_db

        # 1) _fit_tg_html_escaped stays within escaped length and keeps entities intact
        escaped = _fit_tg_html_escaped("<script>&" * 50, 25)
        self.assertLessEqual(len(escaped), 25)
        self.assertFalse(escaped.endswith("&"))

        # 2) sync_and_get_accounts handles null YAML values and does NOT purge live DB rows on explicit partial cfg
        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            init_account("keep_me", db_path=temp_db)
            rows = sync_and_get_accounts(
                {"accounts": {"acc_null": {"posts_per_day": None, "default_caption": None}}},
                db_path=temp_db,
            )
            self.assertEqual(rows[0]["posts_per_day"], 3)
            self.assertEqual(rows[0]["default_caption"], "")
            # Calling with partial cfg and db_path=None must NOT wipe state.db (patched default)
            with patch("modules.bot_control.get_db_connection", side_effect=lambda *a, **kw: real_conn(temp_db)), patch(
                "modules.bot_control.init_db"
            ):
                init_account("other_live_acc", db_path=temp_db)
                sync_and_get_accounts({"accounts": {"only_one": {}}})
                with real_conn(temp_db) as conn:
                    names = {r["account_name"] for r in conn.execute("SELECT account_name FROM accounts_state").fetchall()}
                self.assertIn("other_live_acc", names)
        finally:
            self._cleanup_db(temp_db)

        # 3) Empty dict account {} is accepted by card action
        empty_cfg = {"accounts": {"empty_acc": {}}}
        cb_empty = SimpleNamespace(
            from_user=SimpleNamespace(id=1),
            data="card_uniq_empty_acc",
            answer=AsyncMock(),
            message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
        )
        with patch("modules.bot_control.is_admin", return_value=True), patch(
            "modules.bot_control.load_config", return_value=empty_cfg
        ), patch("modules.bot_control.save_config"), patch(
            "modules.bot_control.get_account_card_view", return_value=("ok", None)
        ):
            asyncio.run(cb_account_card_action(cb_empty))
        self.assertFalse(empty_cfg["accounts"]["empty_acc"]["uniquify_enabled"])

        # 4) cb_reject blocks deleting POSTED video
        temp_db2 = self._make_temp_db()
        try:
            init_db(temp_db2)
            vid = add_video("posted_guard_1", raw_path="r.mp4", status="POSTED", db_path=temp_db2)
            cb_rej = SimpleNamespace(
                from_user=SimpleNamespace(id=1),
                data=f"reject_{vid}",
                answer=AsyncMock(),
                message=None,
            )
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control.get_video_by_id", side_effect=lambda i: get_video_by_id(i, db_path=temp_db2)
            ), patch("modules.bot_control.update_video") as mock_upd:
                asyncio.run(cb_reject(cb_rej))
            mock_upd.assert_not_called()
        finally:
            self._cleanup_db(temp_db2)

        # 5) Atomic save_config roundtrip
        with tempfile.TemporaryDirectory() as td:
            cpath = Path(td) / "config.yaml"
            save_config({"accounts": {"a1": {"posts_per_day": 4}}}, cpath)
            loaded = load_config(cpath)
            self.assertEqual(loaded["accounts"]["a1"]["posts_per_day"], 4)

    def test_wave1_to_3_db_crosspost_and_runtime_recovery(self):
        from datetime import datetime, timedelta, timezone
        from modules.database import (
            add_video,
            exists_content_hash,
            get_daily_scheduled_count,
            get_stats,
            get_video_by_id,
            init_db,
            mark_source_seen,
            recover_stuck_videos,
        )

        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            h_sha = "deadbeef" * 8
            add_video(
                source_key="cross_1__ig1",
                account_name="ig1",
                raw_path="raw_ig.mp4",
                content_hash=h_sha,
                platform="instagram",
                db_path=temp_db,
            )
            mark_source_seen(f"hash:instagram:{h_sha}", db_path=temp_db)

            # Per-platform IG hash must NOT block VK in crosspost mode, while 'all' still sees it
            self.assertTrue(exists_content_hash(h_sha, platform="instagram", db_path=temp_db))
            self.assertFalse(exists_content_hash(h_sha, platform="vk", db_path=temp_db))
            self.assertTrue(exists_content_hash(h_sha, platform="all", db_path=temp_db))

            # Stale runtime recovery (stale_minutes=20)
            old_ts = (datetime.now(timezone.utc) - timedelta(minutes=35)).isoformat()
            fresh_ts = (datetime.now(timezone.utc) - timedelta(minutes=2)).isoformat()
            from modules.database import update_video
            with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf_s:
                tf_s.write(b"123")
                raw_s_path = tf_s.name
            try:
                v_stale = add_video("stale_1", raw_path=raw_s_path, account_name="ig1", status="PROCESSING", db_path=temp_db)
                v_fresh = add_video("fresh_1", raw_path=raw_s_path, account_name="ig1", status="PROCESSING", db_path=temp_db)
                v_pub = add_video(
                    "pub_1",
                    raw_path=raw_s_path,
                    account_name="ig1",
                    status="PUBLISHING",
                    db_path=temp_db,
                )
                update_video(v_pub, scheduled_at=datetime.now(timezone.utc).isoformat(), db_path=temp_db)
                with self._connect_raw(temp_db) as conn:
                    conn.execute("UPDATE videos SET updated_at = ? WHERE id = ?", (old_ts, v_stale))
                    conn.execute("UPDATE videos SET updated_at = ? WHERE id = ?", (fresh_ts, v_fresh))
                    conn.execute("UPDATE videos SET updated_at = ? WHERE id = ?", (fresh_ts, v_pub))
                    conn.commit()

                st = get_stats(db_path=temp_db)
                self.assertIn("PUBLISHING", st)
                self.assertIn("REJECTED", st)
                self.assertGreaterEqual(get_daily_scheduled_count("ig1", db_path=temp_db), 1)

                rec_res = recover_stuck_videos(db_path=temp_db, stale_minutes=20)
                self.assertEqual(rec_res["recovered_processing"], 1)
                self.assertEqual(get_video_by_id(v_stale, db_path=temp_db)["status"], "NEW")
                self.assertEqual(get_video_by_id(v_fresh, db_path=temp_db)["status"], "PROCESSING")
            finally:
                Path(raw_s_path).unlink(missing_ok=True)
        finally:
            self._cleanup_db(temp_db)

    def _connect_raw(self, db_path: Path):
        from modules.database import get_db_connection
        return get_db_connection(db_path)

    def test_wave2_renderer_odd_circle_and_reviewer_edge_cases(self):
        from modules.renderer import render_reel
        from modules.reviewer import _coerce_bool, check_technical_quality

        # Reviewer boolean & silence edge cases
        self.assertFalse(_coerce_bool("false", True))
        self.assertFalse(_coerce_bool("0", True))
        self.assertTrue(_coerce_bool("yes", False))

        # Check -inf dB audio volume triggers silence failure
        with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
            tf.write(b"0" * 50000)
            vid_p = Path(tf.name)
        try:
            def _fake_sub(*args, **kwargs):
                cmd = args[0]
                joined = " ".join(str(x) for x in cmd)
                if "volumedetect" in joined:
                    return SimpleNamespace(returncode=0, stdout="", stderr="mean_volume: -inf dB")
                return SimpleNamespace(returncode=0, stdout="", stderr="")

            with patch("modules.reviewer.get_video_dimensions", return_value=(1080, 1920)), patch(
                "modules.reviewer.get_duration", return_value=10.0
            ), patch("modules.reviewer.subprocess.run", side_effect=_fake_sub):
                ok, reason = check_technical_quality(vid_p)
            self.assertFalse(ok)
            self.assertIn("-inf dB", reason)
        finally:
            vid_p.unlink(missing_ok=True)

        # Odd circle_size=701 aligns to 700 across mask/shadow/border
        with tempfile.TemporaryDirectory() as td:
            td_p = Path(td)
            circle = td_p / "c.mp4"
            bg = td_p / "b.mp4"
            banner = td_p / "bn.mov"
            out = td_p / "out.mp4"
            mask = td_p / "m.png"
            for f in (circle, bg, banner):
                f.write_bytes(b"123")
            captured_cmds = []

            def _fake_ffmpeg(cmd, **kwargs):
                captured_cmds.append(" ".join(str(x) for x in cmd))
                out.write_bytes(b"rendered")
                return SimpleNamespace(returncode=0, stderr=b"", stdout=b"")

            with patch("modules.renderer.get_duration", return_value=10.0), patch(
                "modules.renderer.has_audio_stream", return_value=True
            ), patch("modules.renderer.ensure_mask"), patch(
                "modules.renderer.ensure_circle_shadow", return_value=None
            ), patch("modules.renderer.ensure_circle_border", return_value=None), patch(
                "modules.renderer.subprocess.run", side_effect=_fake_ffmpeg
            ):
                render_reel(
                    circle_path=circle,
                    bg_path=bg,
                    banner_alpha_path=banner,
                    music_path=None,
                    output_path=out,
                    mask_path=mask,
                    circle_size=701,
                    circle_shadow=False,
                    circle_border_px=0,
                    uniquify_enabled=False,
                )
            self.assertTrue(captured_cmds)
            self.assertIn("scale=700:700", captured_cmds[-1])
            self.assertNotIn("701:701", captured_cmds[-1])

    def test_wave2_publisher_transient_errors_and_youtube_limits(self):
        import asyncio
        from modules.database import get_account_state, init_account, init_db
        from modules.publisher import (
            PublishTransientError,
            _truncate_utf16,
            publish_due_video,
            publish_reel,
            publish_youtube_short,
        )

        # UTF-16 truncation keeps emoji intact & <= 100 UTF-16 units
        long_emoji_title = "🔥" * 70  # 140 UTF-16 code units
        trunc = _truncate_utf16(long_emoji_title, max_units=100)
        self.assertLessEqual(len(trunc.encode("utf-16-le")) // 2, 100)

        # Meta 429 transient error raises InstagramTransientError without pausing account
        meta_429 = SimpleNamespace(
            ok=False,
            status_code=429,
            text='{"error":{"message":"Rate limit","code":4,"is_transient":true}}',
            json=lambda: {"error": {"message": "Rate limit", "code": 4, "is_transient": True}},
        )
        with patch("modules.publisher.requests.post", return_value=meta_429):
            with self.assertRaises(PublishTransientError):
                publish_reel("https://v.example/a.mp4", "cap", "123", "IG_TOK")

        # YouTube 403 quotaExceeded raises PublishTransientError and publish_due_video keeps account unpaused
        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            init_account("yt_q1", db_path=temp_db)
            with tempfile.NamedTemporaryFile(suffix=".mp4", delete=False) as tf:
                tf.write(b"0" * 1024)
                vid_path = Path(tf.name)
            try:
                vid_id = self._add_dummy_approved("yt_q1", vid_path, temp_db)
                with patch(
                    "modules.publisher.publish_youtube_short",
                    side_effect=PublishTransientError("YouTube API quota exceeded"),
                ), patch.dict(
                    os.environ,
                    {
                        "YT_YT_Q1_CLIENT_ID": "cid",
                        "YT_YT_Q1_CLIENT_SECRET": "csec",
                        "YT_YT_Q1_REFRESH_TOKEN": "rtok",
                    },
                ):
                    cfg = {"accounts": {"yt_q1": {"platform": "youtube", "posts_per_day": 3}}}
                    from modules.database import get_video_by_id
                    res = asyncio.run(publish_due_video(get_video_by_id(vid_id, db_path=temp_db), cfg, db_path=temp_db))
                self.assertFalse(res)
                self.assertFalse(bool(get_account_state("yt_q1", db_path=temp_db)["is_paused"]))
                self.assertEqual(get_video_by_id(vid_id, db_path=temp_db)["status"], "APPROVED")
            finally:
                vid_path.unlink(missing_ok=True)
        finally:
            self._cleanup_db(temp_db)

    def _add_dummy_approved(self, acc: str, vid_path: Path, temp_db: Path) -> int:
        from modules.database import add_video, update_video
        vid_id = add_video(
            source_key=f"ytq_{acc}_{vid_path.name}",
            account_name=acc,
            raw_path=str(vid_path),
            status="APPROVED",
            db_path=temp_db,
        )
        update_video(vid_id, rendered_path=str(vid_path), db_path=temp_db)
        return vid_id

    def test_wave3_studio_ui_and_bot_control_guards(self):
        import asyncio
        from unittest.mock import AsyncMock
        from fastapi.testclient import TestClient
        from modules.bot_control import cb_approve, cb_rerender
        from modules.database import add_video, get_account_state, init_account, init_db, update_account_state
        from modules.studio_ui import api_verify_vk_token, app

        # 1) BasicAuthMiddleware blocks unauthenticated HEAD /api/config while allowing HEAD /health
        client = TestClient(app, raise_server_exceptions=False)
        with patch.dict(os.environ, {"STUDIO_USER": "admin", "STUDIO_PASSWORD": "secret"}):
            self.assertEqual(client.head("/health").status_code, 200)
            self.assertEqual(client.head("/api/config").status_code, 401)

        # 2) api_verify_vk_token handles list response from groups.getById
        u_resp = SimpleNamespace(json=lambda: {"response": [{"first_name": "Ivan", "last_name": "Petrov"}]})
        g_resp = SimpleNamespace(json=lambda: {"response": [{"id": 123, "name": "MyClub"}]})
        with patch("modules.studio_ui.requests.post", side_effect=[u_resp, g_resp]):
            vk_res = api_verify_vk_token({"token": "vk1.tok", "group_id": "-123"})
        self.assertEqual(vk_res["status"], "ok")
        self.assertEqual(vk_res["group_name"], "MyClub")

        # 3) cb_approve blocks NEW video and cb_rerender blocks missing raw_path & POSTED
        temp_db = self._make_temp_db()
        try:
            init_db(temp_db)
            v_new = add_video("new_blk", raw_path="missing_raw.mp4", status="NEW", db_path=temp_db)
            v_posted = add_video("post_blk", raw_path="missing_raw.mp4", status="POSTED", db_path=temp_db)

            cb1 = SimpleNamespace(
                from_user=SimpleNamespace(id=1),
                data=f"approve_{v_new}",
                answer=AsyncMock(),
                message=None,
            )
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control.get_video_by_id", side_effect=lambda i: {"id": i, "status": "NEW"}
            ), patch("modules.bot_control.update_video") as m_upd:
                asyncio.run(cb_approve(cb1))
            m_upd.assert_not_called()

            cb2 = SimpleNamespace(
                from_user=SimpleNamespace(id=1),
                data=f"rerender_{v_new}",
                answer=AsyncMock(),
                message=None,
            )
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control.get_video_by_id",
                side_effect=lambda i: {"id": i, "status": "NEEDS_REVIEW", "raw_path": "definitely_missing_xyz.mp4"},
            ), patch("modules.bot_control.update_video") as m_upd2:
                asyncio.run(cb_rerender(cb2))
            m_upd2.assert_not_called()
        finally:
            self._cleanup_db(temp_db)

    def test_audit_fixes_collector_clone_hardlink_and_bot_callbacks(self):
        import asyncio
        from unittest.mock import AsyncMock, MagicMock
        from aiogram.exceptions import TelegramBadRequest
        import modules.collector as col
        from modules.bot_control import cb_clone_account_videos, show_approved_queue_list
        from modules.config import get_volume_breakdown
        from modules.database import (
            add_video,
            clone_ready_videos_to_account,
            compute_file_sha256,
            get_db_connection as real_conn,
            get_video_by_id,
            init_db,
            purge_queue_scope,
            set_account_paused,
            update_video,
        )

        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                cfg = {
                    "distribution_mode": "round_robin",
                    "telegram": {"channels": ["ch_test"], "max_queue_buffer": 2},
                    "accounts": {
                        "ig__main": {"platform": "instagram", "posts_per_day": 3},
                        "yt__alt": {"platform": "youtube", "yt_privacy": "public", "posts_per_day": 3},
                    },
                }

                # 1) All accounts paused -> collector stops cleanly and collects 0
                set_account_paused("ig__main", True, reason="off", db_path=temp_db)
                set_account_paused("yt__alt", True, reason="off", db_path=temp_db)
                with patch.object(col, "init_db"), patch.object(col, "load_config", return_value=cfg), patch(
                    "modules.config.get_volume_breakdown",
                    return_value={"total_mb": 500, "used_mb": 50, "free_mb": 450, "used_pct": 10},
                ), patch.object(
                    col, "get_active_queue_snapshot", return_value=(0, {}, {"ig__main", "yt__alt"})
                ), patch.object(col, "collect_from_channel") as m_col_ch:
                    cnt_paused, msg_paused = col.collect_from_all_channels(return_details=True)
                self.assertEqual(cnt_paused, 0)
                self.assertIn("на паузе", msg_paused)
                m_col_ch.assert_not_called()

                # 2) Starved yt__alt while ig__main is over max_queue_buffer -> targets ONLY yt__alt
                set_account_paused("ig__main", False, db_path=temp_db)
                set_account_paused("yt__alt", False, db_path=temp_db)
                seen_overrides = []
                with patch.object(col, "init_db"), patch.object(col, "load_config", return_value=cfg), patch(
                    "modules.config.get_volume_breakdown",
                    return_value={"total_mb": 500, "used_mb": 50, "free_mb": 450, "used_pct": 10},
                ), patch.object(
                    col, "get_active_queue_snapshot", return_value=(6, {"ig__main": 6}, set())
                ), patch.object(
                    col, "is_account_configured", return_value=True
                ), patch.object(
                    col,
                    "collect_from_channel",
                    side_effect=lambda ch, _c, max_needed=1, target_accounts_override=None: seen_overrides.append(target_accounts_override) or 1,
                ):
                    cnt_starved, _ = col.collect_from_all_channels(return_details=True)
                self.assertGreaterEqual(cnt_starved, 1)
                self.assertEqual(seen_overrides[0], ["yt__alt"])

                # _queue_downloaded_raw with target_accounts_override writes ONLY to yt__alt under round_robin
                sample_raw = tmp / "sample_raw.mp4"
                sample_raw.write_bytes(b"unique-starved-raw-bytes-001")
                with patch("modules.database.get_db_connection") as _:
                    pass
                with patch.object(col, "add_video", side_effect=lambda **kw: add_video(**kw, db_path=temp_db)) as _m_av, patch.object(
                    col, "compute_file_sha256", side_effect=compute_file_sha256
                ), patch.object(
                    col, "mark_source_seen", side_effect=lambda sk: None
                ), patch.object(
                    col, "exists_content_hash", return_value=False
                ):
                    queued_rows = col._queue_downloaded_raw(
                        dest=sample_raw,
                        base_source_key="tg_ch__with_underscores_101",
                        duration=12.0,
                        cfg=cfg,
                        tag="Test",
                        label="ch #101",
                        target_accounts_override=["yt__alt"],
                    )
                self.assertEqual(queued_rows, 1)
                self.assertEqual(sample_raw.exists(), True)

                # 3) Clone with '__' inside account names via '|' callback + re-clone after scoped purge
                src_mp4 = tmp / "data" / "output" / "ig__main" / "src_clip.mp4"
                src_mp4.parent.mkdir(parents=True, exist_ok=True)
                src_mp4.write_bytes(b"A" * (128 * 1024))
                v_src = add_video(
                    source_key="tg_ch__cool_55__ig__main",
                    raw_path="",
                    account_name="ig__main",
                    caption="Test clip",
                    status="APPROVED",
                    content_hash=compute_file_sha256(src_mp4),
                    platform="instagram",
                    db_path=temp_db,
                )
                update_video(v_src, rendered_path=str(src_mp4), scheduled_at="2026-12-06T12:00:00+00:00", db_path=temp_db)

                with patch("modules.database.PROJECT_ROOT", tmp), patch("modules.config.PROJECT_ROOT", tmp):
                    cb_cl = SimpleNamespace(
                        from_user=SimpleNamespace(id=1),
                        data="clone_acc_ig__main|yt__alt",
                        answer=AsyncMock(),
                        message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
                    )
                    with patch("modules.bot_control._is_tg_admin", return_value=True), patch(
                        "modules.bot_control.load_config", return_value=cfg
                    ), patch(
                        "modules.bot_control.clone_ready_videos_to_account",
                        side_effect=lambda s, t, cfg=None, limit=10: clone_ready_videos_to_account(s, t, cfg=cfg, limit=limit, db_path=temp_db),
                    ), patch(
                        "modules.bot_control.show_approved_queue_list",
                        new=AsyncMock(),
                    ) as mock_show_q:
                        asyncio.run(cb_clone_account_videos(cb_cl))
                    cb_cl.answer.assert_awaited_once()
                    mock_show_q.assert_awaited_once_with(cb_cl, account_filter="yt__alt", edit_in_place=True, answer_callback=False)

                    # Hardlink size deduplication check in get_volume_breakdown
                    vb = get_volume_breakdown()
                    clones_found = list(src_mp4.parent.glob("*__to_yt__alt_*.mp4"))
                    self.assertEqual(len(clones_found), 1)
                    # Total data size must be ~128 KB (0.125 MB), never double-counted when hardlinked
                    self.assertLess(vb["rendered_mb"], 0.22)

                    # Purge ONLY yt__alt, then re-clone from ig__main succeeds!
                    purge_res = purge_queue_scope(account_name="yt__alt", cfg=cfg, db_path=temp_db)
                    self.assertGreaterEqual(purge_res["cleared"], 1)
                    self.assertTrue(src_mp4.exists())
                    reclone = clone_ready_videos_to_account("ig__main", "yt__alt", cfg=cfg, limit=5, db_path=temp_db)
                    self.assertEqual(reclone["cloned"], 1)

                # 4) show_approved_queue_list edit_in_place swallows "message is not modified" without duplicate answer()
                from aiogram import types as _aiogram_types
                cb_same = MagicMock(spec=_aiogram_types.CallbackQuery)
                cb_same.from_user = SimpleNamespace(id=1)
                cb_same.answer = AsyncMock()
                cb_same.message = SimpleNamespace(
                    edit_text=AsyncMock(side_effect=TelegramBadRequest(method=MagicMock(), message="Bad Request: message is not modified")),
                    answer=AsyncMock(),
                )
                with patch("modules.bot_control.load_config", return_value=cfg), patch(
                    "modules.bot_control.get_db_connection",
                    side_effect=lambda *_a, **_kw: real_conn(temp_db),
                ), patch(
                    "modules.database.get_db_connection",
                    side_effect=lambda *_a, **_kw: real_conn(temp_db),
                ):
                    asyncio.run(show_approved_queue_list(cb_same, platform_filter="youtube", edit_in_place=True, answer_callback=False))
                cb_same.message.edit_text.assert_awaited_once()
                cb_same.message.answer.assert_not_called()
                cb_same.answer.assert_not_called()
            finally:
                self._cleanup_db(temp_db)

    def test_phase0_antiban_renderer_reviewer_trial_yt_and_manual_tg_delivery(self):
        import asyncio
        from contextlib import asynccontextmanager
        from unittest.mock import AsyncMock, MagicMock
        from modules.bot_control import cb_account_card_action, cb_mark_posted, get_account_card_view
        from modules.database import add_video, get_db_connection as real_conn, get_video_by_id, init_db
        from modules.publisher import InstagramPublishError, _is_meta_transient_error, publish_due_video
        from modules.renderer import render_reel
        from modules.reviewer import generate_frame_grid_2x2, run_ai_review

        # 1) renderer: realistic creation_time, optional CRF/Main profile, hook_text PNG overlay, <=59.4s clamp
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            c, b, ban, out, m = tmp / "c.mp4", tmp / "b.mp4", tmp / "ban.mov", tmp / "o.mp4", tmp / "m.png"
            for f in (c, b, ban):
                f.write_bytes(b"0")
            cmds = []
            with patch("modules.renderer.get_duration", return_value=59.8), patch(
                "modules.renderer.has_audio_stream", return_value=True
            ), patch("modules.renderer.ensure_mask"), patch("modules.renderer.ensure_circle_shadow"), patch(
                "modules.renderer.ensure_circle_border"
            ), patch("modules.renderer.random.uniform", side_effect=[0.985, 0.0, 1.02, 1.03, 0.97, 0.0, 1.02, 1.02, 0.0, 1.0]), patch(
                "modules.renderer.subprocess.run",
                side_effect=lambda cmd, **kw: (cmds.append(cmd), SimpleNamespace(returncode=0, stderr=""))[1],
            ):
                render_reel(
                    c, b, ban, output_path=out, mask_path=m,
                    uniquify_enabled=True, crf=22, maxrate_kbps=4321, video_profile="main", hook_text="Смотри до конца!",
                )
            cmd = cmds[0]
            cmd_str = " ".join(str(x) for x in cmd)
            self.assertIn("-crf 22", cmd_str)
            self.assertIn("-maxrate 4321k", cmd_str)
            self.assertIn("-profile:v main", cmd_str)
            self.assertIn("creation_time=", cmd_str)
            self.assertIn("+bitexact", cmd_str)
            fc = cmd[cmd.index("-filter_complex") + 1]
            self.assertIn("enable='between(t,0,3.2)'", fc)
            t_arg = float(cmd[cmd.index("-t") + 1])
            self.assertLessEqual(t_arg, 59.5)

        # 2) reviewer: fail-closed on AI error & opening hook frame sampling (0.6s, 2.5s, ...)
        with tempfile.TemporaryDirectory() as tmpdir:
            grid_p = Path(tmpdir) / "g.jpg"
            vp = Path(tmpdir) / "v.mp4"
            vp.write_bytes(b"0")
            ss_ts = []

            def fake_subproc(cmd, **kw):
                ss_ts.append(float(cmd[cmd.index("-ss") + 1]))
                out_f = Path(cmd[-1])
                from PIL import Image
                Image.new("RGB", (100, 100)).save(out_f, "JPEG")
                return SimpleNamespace(returncode=0)

            with patch("modules.reviewer.get_duration", return_value=20.0), patch(
                "modules.reviewer.subprocess.run", side_effect=fake_subproc
            ):
                generate_frame_grid_2x2(vp, grid_p)
            self.assertEqual(ss_ts[:2], [0.6, 2.5])

            with patch.dict(os.environ, {"GEMINI_API_KEY": "fake_key"}), patch(
                "modules.reviewer.load_config", return_value={"ai_reviewer": {"enabled": True}}
            ), patch("modules.reviewer.generate_frame_grid_2x2", side_effect=RuntimeError("API timeout")):
                ai_err_res = run_ai_review(vp)
            self.assertFalse(ai_err_res["passed"])

        # 3) publisher: Meta Code 9 / 2207078 is transient (does NOT pause account), strict trial_fallback_to_feed=False, YT skips IG global cover
        self.assertTrue(_is_meta_transient_error({"error": {"code": 9, "error_subcode": 2207078, "message": "Limit"}}))
        temp_db = self._make_temp_db()
        with tempfile.TemporaryDirectory() as tmpdir:
            tmp = Path(tmpdir)
            try:
                init_db(temp_db)
                v_mp4 = tmp / "man.mp4"
                v_mp4.write_bytes(b"mp4-manual-data")
                vid_ig = add_video(source_key="ph0_ig", raw_path="", account_name="acc1", status="APPROVED", db_path=temp_db)
                vid_yt = add_video(source_key="ph0_yt", raw_path="", account_name="yt1", status="APPROVED", db_path=temp_db)
                vid_man = add_video(source_key="ph0_man", raw_path="", account_name="acc_man", status="APPROVED", db_path=temp_db)
                with real_conn(temp_db) as conn:
                    for vid_x in (vid_ig, vid_yt, vid_man):
                        conn.execute("UPDATE videos SET rendered_path=?, caption=? WHERE id=?", (str(v_mp4), "Заголовок ролика 🔥", vid_x))
                    conn.commit()

                cfg = {
                    "accounts": {
                        "acc1": {
                            "platform": "instagram",
                            "ig_reel_mode": "trial_auto",
                            "trial_fallback_to_feed": False,
                            "credentials": {"ig_user_id": "111", "access_token": "EAA1"},
                        },
                        "yt1": {
                            "platform": "youtube",
                            "yt_privacy": "public",
                            "credentials": {"yt_client_id": "c", "yt_client_secret": "s", "yt_refresh_token": "r"},
                        },
                        "acc_man": {
                            "platform": "instagram",
                            "delivery_mode": "manual_tg",
                            "hook_enabled": True,
                        },
                    }
                }

                @asynccontextmanager
                async def fake_pub_url(_p):
                    yield "https://cdn.example/ph0.mp4"

                # strict trial_fallback_to_feed=False must NOT fall back to regular feed on 2207075
                with patch("modules.publisher.is_r2_configured", return_value=True), patch(
                    "modules.publisher.async_temp_public_video_url", side_effect=fake_pub_url
                ), patch("modules.config.get_effective_cover_path", return_value=None), patch(
                    "modules.publisher.send_telegram_alert", new=AsyncMock()
                ), patch(
                    "modules.publisher.publish_reel",
                    side_effect=InstagramPublishError("Trial error 2207075"),
                ) as m_pr:
                    ok_tr = asyncio.run(publish_due_video(get_video_by_id(vid_ig, db_path=temp_db), cfg, db_path=temp_db))
                self.assertFalse(ok_tr)
                m_pr.assert_called_once()

                # YouTube skips global cover when video_record & yt1 have no explicit cover_path
                global_ig_cover = tmp / "ig_cover.jpg"
                global_ig_cover.write_bytes(b"jpg")
                with patch("modules.config.get_effective_cover_path", return_value=global_ig_cover), patch(
                    "modules.publisher.send_telegram_alert", new=AsyncMock()
                ), patch("modules.publisher.publish_youtube_short", return_value="yt:clean123") as m_yt:
                    ok_yt = asyncio.run(publish_due_video(get_video_by_id(vid_yt, db_path=temp_db), cfg, db_path=temp_db))
                self.assertTrue(ok_yt)
                self.assertIsNone(m_yt.call_args[1]["cover_path"])
                self.assertFalse(m_yt.call_args[1]["append_shorts_to_title"])

                # delivery_mode == "manual_tg" delivers to Telegram with MANUAL_READY & preserves file until mark_posted
                v_man_mp4 = tmp / "man_keep.mp4"
                v_man_mp4.write_bytes(b"manual-keep-mp4")
                with real_conn(temp_db) as conn:
                    conn.execute("UPDATE videos SET rendered_path=? WHERE id=?", (str(v_man_mp4), vid_man))
                    conn.commit()
                fake_bot = SimpleNamespace(send_video=AsyncMock())
                with patch("modules.bot_control.get_bot", return_value=fake_bot), patch(
                    "modules.bot_control._ensure_live_bot", return_value=fake_bot
                ), patch("modules.bot_control.get_admin_chat_ids", return_value=[12345]):
                    ok_man = asyncio.run(publish_due_video(get_video_by_id(vid_man, db_path=temp_db), cfg, db_path=temp_db))
                self.assertTrue(ok_man)
                self.assertEqual(get_video_by_id(vid_man, db_path=temp_db)["status"], "MANUAL_READY")
                self.assertTrue(v_man_mp4.exists())
                sent_kb = fake_bot.send_video.call_args[1]["reply_markup"].inline_keyboard
                self.assertIsNotNone(sent_kb[0][0].copy_text)
                self.assertIn(f"mark_posted_{vid_man}", [b.callback_data for row in sent_kb for b in row])

                # Bot mark_posted callback marks POSTED and unlinks file
                cb_mp = SimpleNamespace(
                    from_user=SimpleNamespace(id=1),
                    data=f"mark_posted_{vid_man}",
                    answer=AsyncMock(),
                    message=SimpleNamespace(caption="📱", text=None, edit_caption=AsyncMock()),
                )
                with patch("modules.bot_control._is_tg_admin", return_value=True), patch(
                    "modules.bot_control.get_video_by_id", side_effect=lambda i: get_video_by_id(i, db_path=temp_db)
                ), patch(
                    "modules.bot_control.update_video", side_effect=lambda vid, **kw: __import__("modules.database", fromlist=["update_video"]).update_video(vid, db_path=temp_db, **kw)
                ), patch("modules.bot_control.update_account_state"):
                    asyncio.run(cb_mark_posted(cb_mp))
                self.assertEqual(get_video_by_id(vid_man, db_path=temp_db)["status"], "POSTED")
                self.assertFalse(v_man_mp4.exists())

                # Bot account card toggles delivery & hook cleanly
                card_txt, card_kb = get_account_card_view("acc_man", cfg)
                card_cbs = [b.callback_data for row in card_kb.inline_keyboard for b in row]
                self.assertIn("card_delivery_acc_man", card_cbs)
                self.assertIn("card_hook_acc_man", card_cbs)
                cb_tog = SimpleNamespace(
                    from_user=SimpleNamespace(id=1),
                    data="card_delivery_acc_man",
                    answer=AsyncMock(),
                    message=SimpleNamespace(edit_text=AsyncMock(), answer=AsyncMock()),
                )
                with patch("modules.bot_control._is_tg_admin", return_value=True), patch(
                    "modules.bot_control.load_config", return_value=cfg
                ), patch("modules.bot_control.save_config"):
                    asyncio.run(cb_account_card_action(cb_tog))
                self.assertEqual(cfg["accounts"]["acc_man"]["delivery_mode"], "api")
            finally:
                self._cleanup_db(temp_db)


if __name__ == "__main__":
    unittest.main()
