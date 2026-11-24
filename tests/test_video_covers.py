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
        from modules.config import get_config_path, load_config, save_config
        cfg_path = get_config_path()
        original_cfg = load_config(cfg_path)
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
            save_config(original_cfg, cfg_path)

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

    def test_robots_txt_open_for_meta_crawlers(self):
        from starlette.testclient import TestClient
        from modules.studio_ui import app

        client = TestClient(app, raise_server_exceptions=False)
        r = client.get("/robots.txt", headers={"User-Agent": "facebookexternalhit/1.1"})
        self.assertEqual(r.status_code, 200)
        self.assertIn("facebookexternalhit", r.text)
        self.assertIn("Allow: /public_media/", r.text)

    def test_public_media_range_headers_and_hit_telemetry(self):
        from starlette.testclient import TestClient
        from modules.studio_ui import app, get_public_media_hits, register_public_media, unregister_public_media

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_range_cover.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920), color=(30, 40, 50)).save(cover_file, "JPEG", quality=88, subsampling=2)
        token = "test_range_telemetry_tok"
        register_public_media(token, cover_file)
        try:
            client = TestClient(app, raise_server_exceptions=False)
            r_head = client.head(f"/public_media/{token}.jpg", headers={"User-Agent": "facebookexternalhit/1.1"})
            self.assertEqual(r_head.status_code, 200)
            self.assertIn("no-transform", r_head.headers.get("cache-control", ""))

            r_range = client.get(
                f"/public_media/{token}.jpg",
                headers={"User-Agent": "facebookexternalhit/1.1", "Range": "bytes=0-15"},
            )
            self.assertEqual(r_range.status_code, 206)
            self.assertEqual(len(r_range.content), 16)

            hits = get_public_media_hits(token)
            self.assertEqual(len(hits), 2)
            self.assertEqual(hits[0]["method"], "HEAD")
            self.assertEqual(hits[1]["method"], "GET")
        finally:
            unregister_public_media(token)
            cover_file.unlink(missing_ok=True)

    def test_prepare_meta_compliant_cover_enforces_420_and_supports_4_5(self):
        from PIL import JpegImagePlugin
        from modules.publisher import prepare_meta_compliant_cover

        cover_444 = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_subsampling_444.jpg"
        cover_444.parent.mkdir(parents=True, exist_ok=True)
        # subsampling=0 forces 4:4:4; prepare_meta_compliant_cover must normalize to 4:2:0 (sampling=2)
        Image.new("RGB", (1080, 1920), color=(90, 10, 20)).save(cover_444, "JPEG", quality=92, subsampling=0)
        norm_916 = None
        norm_45 = None
        try:
            norm_916 = prepare_meta_compliant_cover(cover_444, (1080, 1920))
            self.assertIsNotNone(norm_916)
            self.assertNotEqual(norm_916, cover_444)
            with Image.open(norm_916) as im:
                self.assertEqual(im.size, (1080, 1920))
                self.assertEqual(JpegImagePlugin.get_sampling(im), 2)

            norm_45 = prepare_meta_compliant_cover(cover_444, (1080, 1350))
            self.assertIsNotNone(norm_45)
            with Image.open(norm_45) as im45:
                self.assertEqual(im45.size, (1080, 1350))
                self.assertEqual(JpegImagePlugin.get_sampling(im45), 2)
        finally:
            cover_444.unlink(missing_ok=True)
            if norm_916 and norm_916.exists():
                norm_916.unlink(missing_ok=True)
            if norm_45 and norm_45.exists():
                norm_45.unlink(missing_ok=True)

    @patch("modules.publisher.send_telegram_alert", return_value=None)
    @patch("modules.publisher.publish_reel")
    def test_publish_due_video_retries_4_5_cover_when_step1_rejects_9_16(self, mock_publish_reel, mock_alert):
        import asyncio
        import uuid
        from modules.database import init_account, update_account_state
        from modules.publisher import InstagramPublishError, publish_due_video

        rendered_file = PROJECT_ROOT / "data" / "rendered" / "test_cascade_reel.mp4"
        rendered_file.parent.mkdir(parents=True, exist_ok=True)
        rendered_file.write_bytes(b"dummy mp4 data")

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_cascade_cover.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920), color=(20, 60, 100)).save(cover_file, "JPEG", quality=88, subsampling=2)

        init_account("acc1")
        update_account_state("acc1", is_paused=0)
        vid_id = add_video(
            source_key=f"test_cascade_{uuid.uuid4().hex[:8]}",
            raw_path="data/raw/raw_test.mp4",
            cover_path=str(cover_file.relative_to(PROJECT_ROOT)),
            account_name="acc1",
        )
        update_video(vid_id, status="APPROVED", rendered_path=str(rendered_file.relative_to(PROJECT_ROOT)))

        calls = []

        def side_effect(**kwargs):
            calls.append(kwargs.get("cover_public_url"))
            if len(calls) == 1:
                raise InstagramPublishError("Create container failed [HTTP 400, Code: 36003, Subcode: 2207009]: aspect ratio not supported")
            return "media_id_4_5_success"

        mock_publish_reel.side_effect = side_effect
        cfg = {"accounts": {"acc1": {"ig_user_id": "123", "access_token": "EAA_TEST", "posts_per_day": 3}}}
        try:
            with patch.dict(os.environ, {"PUBLIC_BASE_URL": "https://test.up.railway.app", "R2_BUCKET_NAME": ""}):
                ok = asyncio.run(publish_due_video(get_video_by_id(vid_id), cfg))
            self.assertTrue(ok)
            self.assertEqual(len(calls), 2)
            self.assertIsNotNone(calls[0])
            self.assertIsNotNone(calls[1])
            self.assertEqual(get_video_by_id(vid_id)["ig_media_id"], "media_id_4_5_success")
        finally:
            rendered_file.unlink(missing_ok=True)
            cover_file.unlink(missing_ok=True)

    def test_upload_to_r2_uses_presigned_url_when_public_base_missing(self):
        from modules.storage_r2 import upload_to_r2

        tmp_jpg = PROJECT_ROOT / "data" / "studio_cache" / "test_r2_presign.jpg"
        tmp_jpg.parent.mkdir(parents=True, exist_ok=True)
        tmp_jpg.write_bytes(b"\xff\xd8\xff\xe0dummy")

        fake_client = MagicMock()
        fake_client.generate_presigned_url.return_value = "https://signed.example.r2/object?X-Amz-Signature=abc"
        try:
            with patch("modules.storage_r2.get_r2_client", return_value=fake_client), patch.dict(
                os.environ, {"R2_BUCKET_NAME": "mybucket", "R2_PUBLIC_BASE_URL": ""}
            ):
                url, _key = upload_to_r2(tmp_jpg, content_type="image/jpeg")
            self.assertEqual(url, "https://signed.example.r2/object?X-Amz-Signature=abc")
            fake_client.generate_presigned_url.assert_called_once()
        finally:
            tmp_jpg.unlink(missing_ok=True)

    def test_format_meta_error_handles_non_dict_and_non_string_fields(self):
        from modules.publisher import _format_meta_error

        msg_list = _format_meta_error("Step1", ["bad", 400], http_status=400)
        self.assertIn("Step1 [HTTP 400]", msg_list)
        self.assertIn("bad", msg_list)

        msg_str_err = _format_meta_error("Step1", {"error": "raw failure", "status": 502}, http_status=502)
        self.assertIn("Step1 [HTTP 502]", msg_str_err)

        msg_nested = _format_meta_error(
            "Step1",
            {
                "error": {
                    "message": 12345,
                    "code": 36003,
                    "error_subcode": 2207052,
                    "error_user_title": 99,
                    "error_user_msg": {"detail": "nested"},
                    "fbtrace_id": 777,
                }
            },
            http_status=400,
        )
        self.assertIn("Code: 36003", msg_nested)
        self.assertIn("Subcode: 2207052", msg_nested)
        self.assertIn("12345", msg_nested)
        self.assertIn("[trace:777]", msg_nested)

    def test_prepare_meta_compliant_cover_palette_p_trns_preserves_black_background(self):
        from PIL import JpegImagePlugin
        from modules.publisher import prepare_meta_compliant_cover

        p_png = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_palette_trns.png"
        p_png.parent.mkdir(parents=True, exist_ok=True)
        # Palette index 0 = red RGB (made transparent via tRNS=0), index 1 = green RGB (opaque)
        im = Image.new("P", (200, 200), 0)
        palette = [255, 0, 0, 0, 200, 0] + [0, 0, 0] * 254
        im.putpalette(palette)
        # Fill center strip (x in 100..199) with opaque green index 1; left half stays transparent index 0
        for y in range(200):
            for x in range(100, 200):
                im.putpixel((x, y), 1)
        im.save(p_png, "PNG", transparency=0)

        out_jpg = None
        try:
            out_jpg = prepare_meta_compliant_cover(p_png, (1080, 1920))
            self.assertIsNotNone(out_jpg)
            with Image.open(out_jpg) as res:
                self.assertEqual(res.format, "JPEG")
                self.assertEqual(res.mode, "RGB")
                self.assertEqual(res.size, (1080, 1920))
                self.assertEqual(JpegImagePlugin.get_sampling(res), 2)
                # Transparent left region must composite onto black (0,0,0), NOT raw palette red (255,0,0)
                r_left, g_left, b_left = res.getpixel((100, 960))
                self.assertLess(r_left, 30)
                self.assertLess(g_left, 30)
                self.assertLess(b_left, 30)
                # Opaque right region must remain green
                r_right, g_right, b_right = res.getpixel((980, 960))
                self.assertGreater(g_right, 150)
                self.assertLess(r_right, 40)
        finally:
            p_png.unlink(missing_ok=True)
            if out_jpg and out_jpg.exists():
                out_jpg.unlink(missing_ok=True)

    def test_api_test_cover_reachability_r2_presigned_and_direct_modes(self):
        from contextlib import asynccontextmanager
        from starlette.testclient import TestClient
        from modules.studio_ui import app

        cover_file = PROJECT_ROOT / "data" / "uploads" / "covers" / "test_reach_unit.jpg"
        cover_file.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (1080, 1920), color=(40, 80, 120)).save(cover_file, "JPEG", quality=88, subsampling=2)

        client = TestClient(app, raise_server_exceptions=False)
        try:
            # 1. R2 Presigned URL mode -> skips HEAD, uses Range GET, returns 206 OK
            @asynccontextmanager
            async def fake_presigned_ctx(p):
                yield "https://bucket.r2.cloudflarestorage.com/covers/test.jpg?X-Amz-Signature=deadbeef"

            mock_range_resp = MagicMock()
            mock_range_resp.status_code = 206
            mock_range_resp.headers = {"content-type": "image/jpeg"}

            with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}), patch(
                "modules.config.get_effective_cover_path", return_value=cover_file
            ), patch("modules.storage_r2.is_r2_configured", return_value=True), patch(
                "modules.publisher.async_temp_public_cover_url", side_effect=fake_presigned_ctx
            ), patch("modules.studio_ui.requests.head") as mock_head, patch(
                "modules.studio_ui.requests.get", return_value=mock_range_resp
            ) as mock_get:
                resp = client.post("/api/debug/test-cover-reachability")
                self.assertEqual(resp.status_code, 200)
                data = resp.json()
                self.assertTrue(data["ok"])
                self.assertIn("Presigned", data["mode"])
                self.assertIsNone(data["head_status"])
                self.assertEqual(data["get_status"], 206)
                mock_head.assert_not_called()
                self.assertEqual(mock_get.call_args[1]["headers"].get("Range"), "bytes=0-1023")

            # 2. Direct /public_media/ mode -> performs HEAD + GET and expects 200 + 200
            @asynccontextmanager
            async def fake_direct_ctx(p):
                yield "https://app.up.railway.app/public_media/tok123.jpg"

            mock_head_ok = MagicMock(status_code=200, headers={"content-type": "image/jpeg"})
            mock_get_ok = MagicMock(status_code=200, headers={"content-type": "image/jpeg"})

            with patch.dict(os.environ, {"STUDIO_USER": "", "STUDIO_PASSWORD": ""}), patch(
                "modules.config.get_effective_cover_path", return_value=cover_file
            ), patch("modules.storage_r2.is_r2_configured", return_value=False), patch(
                "modules.publisher.async_temp_public_cover_url", side_effect=fake_direct_ctx
            ), patch("modules.studio_ui.requests.head", return_value=mock_head_ok) as mock_head2, patch(
                "modules.studio_ui.requests.get", return_value=mock_get_ok
            ) as mock_get2:
                resp2 = client.post("/api/debug/test-cover-reachability")
                self.assertEqual(resp2.status_code, 200)
                data2 = resp2.json()
                self.assertTrue(data2["ok"])
                self.assertIn("Direct", data2["mode"])
                self.assertEqual(data2["head_status"], 200)
                self.assertEqual(data2["get_status"], 200)
                mock_head2.assert_called_once()
                mock_get2.assert_called_once()
        finally:
            cover_file.unlink(missing_ok=True)

    def test_is_r2_configured_rejects_quoted_empty_values(self):
        from modules.storage_r2 import is_r2_configured

        with patch.dict(
            os.environ,
            {
                "R2_ACCOUNT_ID": "acc_123",
                "R2_ACCESS_KEY_ID": "key_123",
                "R2_SECRET_ACCESS_KEY": "sec_123",
                "R2_BUCKET_NAME": '""',
            },
        ):
            self.assertFalse(is_r2_configured())


if __name__ == "__main__":
    unittest.main()
