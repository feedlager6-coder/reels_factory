import io
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch
from PIL import Image

from modules.config import PROJECT_ROOT, get_effective_cover_path
from modules.database import add_video, get_video_by_id, init_db, update_video
from modules.publisher import publish_reel, temp_public_cover_url
from modules.studio_ui import (
    PUBLIC_MEDIA_TOKENS,
    SetDefaultCoverRequest,
    SetVideoCoverRequest,
    api_get_covers,
    api_set_default_cover,
    api_set_video_cover,
)


class TestVideoCovers(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        init_db()

    @patch("time.sleep", return_value=None)
    @patch("requests.post")
    @patch("requests.get")
    def test_publish_reel_with_cover(self, mock_get, mock_post, mock_sleep):
        mock_resp1 = MagicMock()
        mock_resp1.ok = True
        mock_resp1.json.return_value = {"id": "container_cover_123"}

        mock_resp2 = MagicMock()
        mock_resp2.ok = True
        mock_resp2.json.return_value = {"status_code": "FINISHED"}
        mock_get.return_value = mock_resp2

        mock_resp3 = MagicMock()
        mock_resp3.ok = True
        mock_resp3.json.return_value = {"id": "media_post_cover_456"}
        mock_post.side_effect = [mock_resp1, mock_resp3]

        media_id = publish_reel(
            ig_user_id="17841474328679033",
            access_token="EAA_SAMPLE",
            video_public_url="https://app.up.railway.app/public_media/video.mp4",
            caption="Test with Cover",
            cover_public_url="https://app.up.railway.app/public_media/cover.jpg",
        )

        self.assertEqual(media_id, "media_post_cover_456")

        # Verify step 1 POST payload includes cover_url
        step1_call = mock_post.call_args_list[0]
        payload = step1_call[1]["data"]
        self.assertEqual(payload.get("cover_url"), "https://app.up.railway.app/public_media/cover.jpg")
        self.assertEqual(payload.get("media_type"), "REELS")

    @patch("time.sleep", return_value=None)
    @patch("requests.post")
    @patch("requests.get")
    def test_publish_reel_without_cover(self, mock_get, mock_post, mock_sleep):
        mock_resp1 = MagicMock()
        mock_resp1.ok = True
        mock_resp1.json.return_value = {"id": "container_nocover_123"}

        mock_resp2 = MagicMock()
        mock_resp2.ok = True
        mock_resp2.json.return_value = {"status_code": "FINISHED"}
        mock_get.return_value = mock_resp2

        mock_resp3 = MagicMock()
        mock_resp3.ok = True
        mock_resp3.json.return_value = {"id": "media_post_nocover_456"}
        mock_post.side_effect = [mock_resp1, mock_resp3]

        media_id = publish_reel(
            ig_user_id="17841474328679033",
            access_token="EAA_SAMPLE",
            video_public_url="https://app.up.railway.app/public_media/video.mp4",
            caption="Test without Cover",
            cover_public_url=None,
        )

        self.assertEqual(media_id, "media_post_nocover_456")

        # Verify step 1 POST payload does NOT have cover_url
        step1_call = mock_post.call_args_list[0]
        payload = step1_call[1]["data"]
        self.assertNotIn("cover_url", payload)

    def test_get_effective_cover_path_hierarchy(self):
        # Create temp files
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f_global:
            f_global.write(b"global_cover")
            global_path = f_global.name

        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f_video:
            f_video.write(b"video_cover")
            video_path = f_video.name

        try:
            cfg = {"default_cover": global_path}

            # 1. Video has specific cover -> returns video cover
            rec_with_cover = {"cover_path": video_path, "account_name": "acc1"}
            eff = get_effective_cover_path(rec_with_cover, cfg=cfg)
            self.assertEqual(eff, Path(video_path))

            # 2. Video has no specific cover -> falls back to global
            rec_no_cover = {"cover_path": None, "account_name": "acc1"}
            eff = get_effective_cover_path(rec_no_cover, cfg=cfg)
            self.assertEqual(eff, Path(global_path))

            # 3. No global cover -> returns None
            eff_none = get_effective_cover_path(rec_no_cover, cfg={"default_cover": ""})
            self.assertIsNone(eff_none)
        finally:
            Path(global_path).unlink(missing_ok=True)
            Path(video_path).unlink(missing_ok=True)

    def test_temp_public_cover_url(self):
        with tempfile.NamedTemporaryFile(suffix=".jpg", delete=False) as f:
            f.write(b"test_image_bytes")
            tmp_path = Path(f.name)

        try:
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://test.up.railway.app", "R2_BUCKET_NAME": ""}):
                with temp_public_cover_url(tmp_path) as cover_url:
                    self.assertTrue(cover_url.startswith("https://test.up.railway.app/public_media/"))
                    self.assertTrue(cover_url.endswith(".jpg"))
                    # While inside context, token must be in PUBLIC_MEDIA_TOKENS
                    token = cover_url.split("/")[-1].replace(".jpg", "")
                    self.assertIn(token, PUBLIC_MEDIA_TOKENS)

                # After exiting context, token must be unregistered
                self.assertNotIn(token, PUBLIC_MEDIA_TOKENS)
        finally:
            tmp_path.unlink(missing_ok=True)

    def test_database_video_cover_column(self):
        import uuid
        key = f"test_cover_key_{uuid.uuid4().hex[:8]}"
        vid_id = add_video(
            source_key=key,
            raw_path="data/raw/test.mp4",
            cover_path="data/uploads/covers/test.jpg",
        )
        self.assertIsNotNone(vid_id)
        vid = get_video_by_id(vid_id)
        self.assertEqual(vid.get("cover_path"), "data/uploads/covers/test.jpg")

        # Update cover_path
        update_video(vid_id, cover_path="data/uploads/covers/updated.jpg")
        vid_updated = get_video_by_id(vid_id)
        self.assertEqual(vid_updated.get("cover_path"), "data/uploads/covers/updated.jpg")

    def test_api_set_default_cover(self):
        res = api_set_default_cover(SetDefaultCoverRequest(cover_path="data/uploads/covers/sample.jpg"))
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["default_cover"], "data/uploads/covers/sample.jpg")

        covers_info = api_get_covers()
        self.assertEqual(covers_info["default_cover"], "data/uploads/covers/sample.jpg")

        # Reset
        res_reset = api_set_default_cover(SetDefaultCoverRequest(cover_path=""))
        self.assertEqual(res_reset["status"], "ok")
        self.assertEqual(res_reset["default_cover"], "")

    def test_auto_discovery_fallback_when_config_empty(self):
        covers_dir = PROJECT_ROOT / "data" / "uploads" / "covers"
        covers_dir.mkdir(parents=True, exist_ok=True)
        test_file = covers_dir / "autodiscover_test_cover.jpg"
        test_file.write_bytes(b"A" * 1024)

        try:
            eff = get_effective_cover_path(None, cfg={"default_cover": ""})
            self.assertIsNotNone(eff)
            self.assertTrue(eff.exists())
            self.assertEqual(eff.name, "autodiscover_test_cover.jpg")
        finally:
            test_file.unlink(missing_ok=True)

    def test_api_save_config_preserves_default_cover(self):
        from modules.config import PROJECT_ROOT, get_config_path, load_config, save_config
        from modules.studio_ui import api_save_config
        import asyncio

        cfg_path = get_config_path()
        original_cfg = load_config(cfg_path)
        root_cfg = PROJECT_ROOT / "config.yaml"
        original_root_bytes = root_cfg.read_bytes() if root_cfg.exists() else None

        try:
            # Set a default_cover
            seeded_cfg = dict(original_cfg)
            seeded_cfg["default_cover"] = "data/uploads/covers/keeper.jpg"
            save_config(seeded_cfg, cfg_path)

            # Send empty default_cover from client
            client_payload = {"accounts": {"acc1": {}}, "default_cover": ""}
            asyncio.run(api_save_config(client_payload))

            # Verify keeper.jpg was preserved
            saved = load_config(cfg_path)
            self.assertEqual(saved.get("default_cover"), "data/uploads/covers/keeper.jpg")
        finally:
            save_config(original_cfg, cfg_path)
            if original_root_bytes is not None:
                root_cfg.write_bytes(original_root_bytes)

    def test_api_upload_cover_image_resizing_to_9_16(self):
        import asyncio
        from fastapi import UploadFile
        from modules.studio_ui import api_upload_cover

        # Create a horizontal 800x600 test image
        test_img = Image.new("RGB", (800, 600), color=(255, 0, 0))
        buf = io.BytesIO()
        test_img.save(buf, format="JPEG")
        buf.seek(0)

        upload_file = UploadFile(filename="Тестовая Обложка 800x600.jpg", file=buf)
        res = asyncio.run(api_upload_cover(upload_file, set_as_default=False))

        self.assertEqual(res["status"], "ok")
        saved_path = PROJECT_ROOT / res["rel_path"]
        self.assertTrue(saved_path.exists())

        try:
            with Image.open(saved_path) as saved_img:
                self.assertEqual(saved_img.size, (1080, 1920))
                self.assertEqual(saved_img.format, "JPEG")
        finally:
            saved_path.unlink(missing_ok=True)
            # Also clean backup in assets/covers
            (PROJECT_ROOT / "assets" / "covers" / res["filename"]).unlink(missing_ok=True)

    def test_upload_cover_russian_filename_and_safe_ascii(self):
        import asyncio
        from fastapi import UploadFile
        from modules.studio_ui import api_upload_cover, serve_public_media

        test_img = Image.new("RGB", (400, 400), color=(0, 255, 0))
        buf = io.BytesIO()
        test_img.save(buf, format="PNG")
        buf.seek(0)

        upload_file = UploadFile(filename="Обложка_тест.png", file=buf)
        res = asyncio.run(api_upload_cover(upload_file, set_as_default=False))

        self.assertEqual(res["status"], "ok")
        saved_path = PROJECT_ROOT / res["rel_path"]
        self.assertTrue(saved_path.exists())
        self.assertTrue(saved_path.name.isascii())

        # Test serve_public_media: register token and call serve_public_media
        token = "test_cover_ascii_token_123"
        PUBLIC_MEDIA_TOKENS[token] = saved_path
        try:
            response = serve_public_media(f"{token}.jpg")
            cd_header = response.headers.get("Content-Disposition")
            self.assertIn(token, cd_header)
            # Ensure latin-1 encoding does not fail
            cd_header.encode("latin-1")
        finally:
            PUBLIC_MEDIA_TOKENS.pop(token, None)
            saved_path.unlink(missing_ok=True)
            (PROJECT_ROOT / "assets" / "covers" / res["filename"]).unlink(missing_ok=True)

    def test_upload_cover_corrupt_file_raises_400(self):
        import asyncio
        from fastapi import HTTPException, UploadFile
        from modules.studio_ui import api_upload_cover

        corrupt_buf = io.BytesIO(b"totally corrupt non image bytes")
        upload_file = UploadFile(filename="corrupt.jpg", file=corrupt_buf)
        with self.assertRaises(HTTPException) as cm:
            asyncio.run(api_upload_cover(upload_file, set_as_default=False))
        self.assertEqual(cm.exception.status_code, 400)

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_reel")
    def test_publish_due_video_cover_fallback_on_2207052(self, mock_publish_reel, mock_alert):
        import asyncio
        from modules.database import get_account_state, init_account, update_account_state
        from modules.publisher import InstagramPublishError, publish_due_video

        rendered_file = PROJECT_ROOT / "data" / "rendered" / "test_fallback_reel.mp4"
        rendered_file.parent.mkdir(parents=True, exist_ok=True)
        rendered_file.write_bytes(b"dummy mp4 data")

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_fallback_cover.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920), color=(10, 20, 30)).save(cover_file, "JPEG", quality=88)

        init_account("acc1")
        update_account_state("acc1", is_paused=0, pause_reason=None)

        import uuid
        key = f"test_fallback_vid_key_{uuid.uuid4().hex[:8]}"
        vid_id = add_video(
            source_key=key,
            raw_path="data/raw/raw_test.mp4",
            cover_path=str(cover_file.relative_to(PROJECT_ROOT)),
            account_name="acc1",
        )
        update_video(vid_id, status="APPROVED", rendered_path=str(rendered_file.relative_to(PROJECT_ROOT)))

        # Mock publish_reel: First call (with cover) raises 2207052. Second call (fallback without cover) succeeds.
        def publish_side_effect(**kwargs):
            if kwargs.get("cover_public_url"):
                raise InstagramPublishError("Media upload has failed (#2207052)")
            return "media_id_fallback_success_789"

        mock_publish_reel.side_effect = publish_side_effect

        cfg = {
            "accounts": {
                "acc1": {
                    "ig_user_id": "17841474328679033",
                    "access_token": "EAA_TEST",
                    "posts_per_day": 3,
                }
            }
        }

        try:
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://test.up.railway.app", "R2_BUCKET_NAME": ""}):
                vid_record = get_video_by_id(vid_id)
                success = asyncio.run(publish_due_video(vid_record, cfg))

            self.assertTrue(success)
            self.assertEqual(mock_publish_reel.call_count, 2)

            # Video must be POSTED
            updated_vid = get_video_by_id(vid_id)
            self.assertEqual(updated_vid["status"], "POSTED")
            self.assertEqual(updated_vid["ig_media_id"], "media_id_fallback_success_789")

            # Account MUST NOT be paused!
            acc_state = get_account_state("acc1")
            self.assertEqual(acc_state["is_paused"], 0)
        finally:
            rendered_file.unlink(missing_ok=True)
            cover_file.unlink(missing_ok=True)

    def test_head_request_on_public_media_returns_real_headers(self):
        from starlette.testclient import TestClient
        from modules.studio_ui import app

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_head_cover.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920), color=(30, 40, 50)).save(cover_file, "JPEG", quality=88)
        expected_size = str(cover_file.stat().st_size)
        token = "test_head_meta_token"
        PUBLIC_MEDIA_TOKENS[token] = cover_file
        try:
            client = TestClient(app, raise_server_exceptions=False)
            resp = client.head(f"/public_media/{token}.jpg")
            self.assertEqual(resp.status_code, 200)
            self.assertEqual(resp.headers.get("content-type"), "image/jpeg")
            self.assertEqual(resp.headers.get("content-length"), expected_size)
            self.assertEqual(resp.headers.get("accept-ranges"), "bytes")
        finally:
            PUBLIC_MEDIA_TOKENS.pop(token, None)
            cover_file.unlink(missing_ok=True)

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_reel")
    def test_corrupt_legacy_cover_is_safely_ignored(self, mock_publish_reel, mock_alert):
        import asyncio
        import uuid
        from modules.database import init_account, update_account_state
        from modules.publisher import publish_due_video

        rendered_file = PROJECT_ROOT / "data" / "rendered" / "test_corrupt_cov_reel.mp4"
        rendered_file.parent.mkdir(parents=True, exist_ok=True)
        rendered_file.write_bytes(b"dummy mp4 data")

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_corrupt_legacy.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        cover_file.write_bytes(b"not_an_image_garbage")

        init_account("acc1")
        update_account_state("acc1", is_paused=0)
        vid_id = add_video(
            source_key=f"test_corrupt_cov_{uuid.uuid4().hex[:8]}",
            raw_path="data/raw/raw_test.mp4",
            cover_path=str(cover_file.relative_to(PROJECT_ROOT)),
            account_name="acc1",
        )
        update_video(vid_id, status="APPROVED", rendered_path=str(rendered_file.relative_to(PROJECT_ROOT)))
        mock_publish_reel.return_value = "media_id_clean_111"

        cfg = {"accounts": {"acc1": {"ig_user_id": "123", "access_token": "EAA_TEST", "posts_per_day": 3}}}
        try:
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://test.up.railway.app", "R2_BUCKET_NAME": ""}):
                success = asyncio.run(publish_due_video(get_video_by_id(vid_id), cfg))
            self.assertTrue(success)
            self.assertIsNone(mock_publish_reel.call_args[1].get("cover_public_url"))
            self.assertEqual(get_video_by_id(vid_id)["status"], "POSTED")
        finally:
            rendered_file.unlink(missing_ok=True)
            cover_file.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
