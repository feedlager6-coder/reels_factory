import asyncio
import json
import os
import random
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock, patch

PROJECT_ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(PROJECT_ROOT))


class TestUniquifier(unittest.TestCase):
    def test_build_atempo_chain_handles_normal_and_extreme_ratios(self):
        from modules.uniquifier import build_atempo_chain

        c_norm = build_atempo_chain(1.012)
        self.assertEqual(c_norm, "atempo=1.01200")

        c_fast = build_atempo_chain(3.5)
        self.assertEqual(c_fast, "atempo=2.0,atempo=1.75000")

        c_slow = build_atempo_chain(0.20)
        self.assertEqual(c_slow, "atempo=0.5,atempo=0.5,atempo=0.80000")

    def test_silence_detection_trims_edges_and_protects_short_or_silent_files(self):
        from modules.uniquifier import detect_edge_trim_bounds

        dummy = Path("dummy_clip.mp4")

        # 1) Too short or silent audio disabled -> untouched
        self.assertEqual(detect_edge_trim_bounds(dummy, duration=2.8, has_audio=True), (0.0, 2.8))
        self.assertEqual(detect_edge_trim_bounds(dummy, duration=10.0, has_audio=False), (0.0, 10.0))

        # 2) Leading (0..1.4s) + trailing (8.6..10.0s) dead silence -> gently trimmed
        stderr_edges = (
            "[silencedetect @ 0x1] silence_start: 0\n"
            "[silencedetect @ 0x1] silence_end: 1.40 | silence_duration: 1.40\n"
            "[silencedetect @ 0x1] silence_start: 8.60\n"
            "[silencedetect @ 0x1] silence_end: 10.00 | silence_duration: 1.40\n"
        )
        with patch(
            "modules.uniquifier.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=stderr_edges),
        ):
            s, e = detect_edge_trim_bounds(dummy, duration=10.0, has_audio=True)
        self.assertAlmostEqual(s, 1.32, places=2)
        self.assertAlmostEqual(e, 8.72, places=2)

        # 3) Entirely silent clip -> protected, stays (0.0, duration)
        stderr_all_silent = (
            "[silencedetect @ 0x1] silence_start: 0\n"
            "[silencedetect @ 0x1] silence_end: 9.95 | silence_duration: 9.95\n"
        )
        with patch(
            "modules.uniquifier.subprocess.run",
            return_value=SimpleNamespace(returncode=0, stdout="", stderr=stderr_all_silent),
        ):
            self.assertEqual(detect_edge_trim_bounds(dummy, duration=10.0, has_audio=True), (0.0, 10.0))

    def test_build_uniquify_params_bounds_even_dimensions_and_randomization(self):
        from modules.uniquifier import build_uniquify_params

        p1 = build_uniquify_params(721, 1281, trimmed_duration=15.0, has_audio=True, fps=29.97, rng=random.Random(101))
        p2 = build_uniquify_params(721, 1281, trimmed_duration=15.0, has_audio=True, fps=29.97, rng=random.Random(202))

        for p in (p1, p2):
            self.assertEqual(p["out_w"], 720)
            self.assertEqual(p["out_h"], 1280)
            self.assertEqual(p["crop_w"] % 2, 0)
            self.assertEqual(p["crop_h"] % 2, 0)
            self.assertLess(p["crop_w"], p["out_w"])
            self.assertLess(p["crop_h"], p["out_h"])
            self.assertGreaterEqual(p["zoom"], 1.015)
            self.assertLessEqual(p["zoom"], 1.045)
            self.assertGreaterEqual(p["brightness"], -0.025)
            self.assertLessEqual(p["brightness"], 0.025)
            self.assertGreaterEqual(p["contrast"], 0.97)
            self.assertLessEqual(p["contrast"], 1.03)
            self.assertGreaterEqual(p["saturation"], 0.97)
            self.assertLessEqual(p["saturation"], 1.05)
            self.assertIn(p["noise_alls"], (2, 3, 4))
            self.assertGreaterEqual(p["tempo"], 0.985)
            self.assertLessEqual(p["tempo"], 1.015)
            self.assertNotAlmostEqual(p["tempo"], 1.0, places=3)
            self.assertGreaterEqual(p["pitch_factor"], 0.988)
            self.assertLessEqual(p["pitch_factor"], 1.012)
            self.assertEqual(p["target_fps"], 30)

        self.assertNotEqual(
            (p1["zoom"], p1["brightness"], p1["tempo"], p1["pitch_factor"]),
            (p2["zoom"], p2["brightness"], p2["tempo"], p2["pitch_factor"]),
        )

    def test_probe_video_stream_info_respects_rotation_metadata(self):
        from modules.uniquifier import probe_video_stream_info

        ffprobe_rot = json.dumps({
            "streams": [{
                "width": 1920,
                "height": 1080,
                "avg_frame_rate": "60/1",
                "tags": {"rotate": "90"},
            }]
        })
        with patch("modules.uniquifier.get_duration", return_value=12.0), patch(
            "modules.uniquifier.has_audio_stream", return_value=True
        ), patch("modules.uniquifier.subprocess.check_output", return_value=ffprobe_rot):
            info = probe_video_stream_info(Path("portrait_rot90.mov"))

        self.assertEqual(info["even_width"], 1080)
        self.assertEqual(info["even_height"], 1920)
        self.assertEqual(info["fps"], 60.0)
        self.assertTrue(info["has_audio"])

    def test_uniquify_video_real_ffmpeg_normalization_and_no_audio_command(self):
        from modules.config import get_ffprobe_bin
        from modules.uniquifier import _build_ffmpeg_command, build_uniquify_params, uniquify_video

        sample_video = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
        self.assertTrue(sample_video.exists(), "Sample circle MP4 required for smoke test")

        with tempfile.TemporaryDirectory() as td:
            out_mp4 = Path(td) / "uniquified.mp4"
            res = uniquify_video(sample_video, out_mp4, rng=random.Random(77))
            self.assertTrue(out_mp4.exists())
            self.assertGreater(res["size_bytes"], 5000)

            probe_out = subprocess.check_output(
                [
                    get_ffprobe_bin(),
                    "-v", "error",
                    "-show_entries", "format_tags:stream=codec_name,pix_fmt,r_frame_rate",
                    "-of", "json",
                    str(out_mp4),
                ],
                text=True,
                timeout=20,
            )
            pdata = json.loads(probe_out)
            codecs = {s.get("codec_name") for s in pdata.get("streams", [])}
            self.assertIn("h264", codecs)
            self.assertIn("aac", codecs)
            v_streams = [s for s in pdata.get("streams", []) if s.get("codec_name") == "h264"]
            self.assertEqual(v_streams[0].get("pix_fmt"), "yuv420p")
            # encoder tag added by libavformat is allowed, user/source device tags stripped via -map_metadata -1
            fmt_tags = (pdata.get("format") or {}).get("tags") or {}
            self.assertNotIn("creation_time", fmt_tags)

        # Silent video command (-an, no [aout])
        silent_params = build_uniquify_params(640, 480, trimmed_duration=5.0, has_audio=False, fps=25.0)
        cmd_silent = _build_ffmpeg_command(
            Path("in.mp4"), Path("out.mp4"), has_audio=False,
            trim_start=0.0, trim_end=5.0, duration=5.0, params=silent_params,
        )
        self.assertIn("-an", cmd_silent)
        self.assertIn("-map_metadata", cmd_silent)
        self.assertIn("+faststart", cmd_silent)
        self.assertNotIn("[aout]", " ".join(cmd_silent))

    def test_uniquifier_tmp_protected_when_fresh_and_cleaned_when_stale(self):
        from modules.config import cleanup_volume_storage
        from modules.uniquifier import UNIQUIFIER_TMP_DIR

        UNIQUIFIER_TMP_DIR.mkdir(parents=True, exist_ok=True)
        fresh_job = UNIQUIFIER_TMP_DIR / "job_unit_fresh"
        stale_job = UNIQUIFIER_TMP_DIR / "job_unit_stale"
        fresh_job.mkdir(parents=True, exist_ok=True)
        stale_job.mkdir(parents=True, exist_ok=True)
        try:
            fresh_file = fresh_job / "in.mp4"
            stale_file = stale_job / "old.mp4"
            fresh_file.write_bytes(b"fresh_data")
            stale_file.write_bytes(b"stale_data")
            old_ts = 1000000.0
            os.utime(stale_job, (old_ts, old_ts))
            os.utime(stale_file, (old_ts, old_ts))

            cleanup_volume_storage(force=True)

            self.assertTrue(fresh_file.exists(), "Active fresh uniquifier job must NOT be deleted by cleanup")
            self.assertFalse(stale_job.exists(), "Stale (>30m) uniquifier job folder must be reaped")
        finally:
            shutil.rmtree(fresh_job, ignore_errors=True)
            shutil.rmtree(stale_job, ignore_errors=True)

    def test_bot_uniquifier_mode_entry_exit_document_routing_and_cleanup(self):
        from modules.bot_control import (
            _handle_uniquifier_media,
            _is_uniquifier_video_document,
            _run_uniquifier_job,
            cmd_enter_uniquifier,
            cmd_exit_uniquifier,
            get_settings_view,
            handle_forwarded_video,
            user_uniquifier_mode,
        )
        from modules.uniquifier import TG_MAX_DOWNLOAD_BYTES, UNIQUIFIER_TMP_DIR

        uid = 999888
        user_uniquifier_mode.pop(uid, None)
        try:
            # 1) Single button exposed in settings & status panels without altering main 2x2 keyboard
            from modules.bot_control import get_status_view
            _, skb = get_settings_view()
            cb_datas = [b.callback_data for row in skb.inline_keyboard for b in row]
            self.assertIn("open_uniquifier", cb_datas)
            _, st_kb = get_status_view()
            st_cbs = [b.callback_data for row in st_kb.inline_keyboard for b in row]
            self.assertIn("open_uniquifier", st_cbs)

            # 2) Enter / Exit mode handlers
            msg_enter = SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock())
            with patch("modules.bot_control.is_admin", return_value=True):
                asyncio.run(cmd_enter_uniquifier(msg_enter))
            self.assertTrue(user_uniquifier_mode.get(uid))
            self.assertEqual(msg_enter.answer.call_args[1]["reply_markup"].keyboard[0][0].text, "❌ Выйти из режима")

            # Video document filter matches only when Uniquifier mode is active
            vid_doc = SimpleNamespace(file_name="clip.MOV", mime_type="video/quicktime", file_size=1024)
            msg_doc = SimpleNamespace(from_user=SimpleNamespace(id=uid), document=vid_doc)
            with patch("modules.bot_control.is_admin", return_value=True):
                self.assertTrue(_is_uniquifier_video_document(msg_doc))

            # 3) Reject oversized (>20 MB) file before download
            huge_msg = SimpleNamespace(
                from_user=SimpleNamespace(id=uid),
                chat=SimpleNamespace(id=uid),
                message_id=10,
                bot=MagicMock(),
                reply=AsyncMock(),
            )
            huge_media = SimpleNamespace(file_size=TG_MAX_DOWNLOAD_BYTES + 1024, file_name="huge.mp4")
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control._spawn_uniquifier_task"
            ) as mock_spawn:
                asyncio.run(_handle_uniquifier_media(huge_msg, huge_media))
            mock_spawn.assert_not_called()
            self.assertIn("20 МБ", huge_msg.reply.call_args[0][0])

            # 4) Valid F.video in Uniquifier mode sends immediate ack and spawns background job without DB insert
            ok_msg = SimpleNamespace(
                from_user=SimpleNamespace(id=uid),
                chat=SimpleNamespace(id=uid),
                message_id=11,
                video=SimpleNamespace(file_size=500000, file_name="sample.mp4"),
                bot=MagicMock(),
                reply=AsyncMock(),
            )
            with patch("modules.bot_control.is_admin", return_value=True), patch(
                "modules.bot_control._handle_forwarded_media", AsyncMock()
            ) as mock_fwd, patch(
                "modules.bot_control._spawn_uniquifier_task", side_effect=lambda c: c.close()
            ) as mock_spawn2:
                asyncio.run(handle_forwarded_video(ok_msg))
            mock_fwd.assert_not_awaited()
            mock_spawn2.assert_called_once()
            self.assertIn("Принял видео, начал уникализацию", ok_msg.reply.call_args[0][0])

            # 5) _run_uniquifier_job sends MP4 and cleans up temp dir in finally (both success and error)
            async def _fake_dl(media, destination, **kw):
                Path(destination).write_bytes(b"fake_input_mp4")

            def _fake_uniq(inp, outp):
                Path(outp).write_bytes(b"fake_output_mp4")
                return {"output_duration": 8.0, "width": 1080, "height": 1920, "size_bytes": 15}

            fake_bot = SimpleNamespace(
                session=SimpleNamespace(closed=False),
                download=AsyncMock(side_effect=_fake_dl),
                send_video=AsyncMock(),
                send_message=AsyncMock(),
            )
            before_dirs = {p.name for p in UNIQUIFIER_TMP_DIR.iterdir()} if UNIQUIFIER_TMP_DIR.exists() else set()
            with patch("modules.bot_control.uniquify_video", side_effect=_fake_uniq):
                asyncio.run(_run_uniquifier_job(fake_bot, uid, 11, SimpleNamespace(), ".mp4"))
            fake_bot.send_video.assert_awaited_once()
            self.assertEqual(fake_bot.send_video.call_args[1]["request_timeout"], 180)
            after_dirs = {p.name for p in UNIQUIFIER_TMP_DIR.iterdir()} if UNIQUIFIER_TMP_DIR.exists() else set()
            self.assertEqual(before_dirs, after_dirs, "Temp job dir leaked after success")

            # Failure path notifies user cleanly and cleans temp dir
            fake_bot_err = SimpleNamespace(
                session=SimpleNamespace(closed=False),
                download=AsyncMock(side_effect=_fake_dl),
                send_video=AsyncMock(),
                send_message=AsyncMock(),
            )
            with patch("modules.bot_control.uniquify_video", side_effect=RuntimeError("ffmpeg boom")):
                asyncio.run(_run_uniquifier_job(fake_bot_err, uid, 12, SimpleNamespace(), ".mp4"))
            fake_bot_err.send_message.assert_awaited_once()
            self.assertIn("Не удалось уникализировать", fake_bot_err.send_message.call_args[1]["text"])
            after_err_dirs = {p.name for p in UNIQUIFIER_TMP_DIR.iterdir()} if UNIQUIFIER_TMP_DIR.exists() else set()
            self.assertEqual(before_dirs, after_err_dirs, "Temp job dir leaked after failure")

            # 6) Exit restores normal 2x2 main keyboard and clears mode
            msg_exit = SimpleNamespace(from_user=SimpleNamespace(id=uid), answer=AsyncMock())
            with patch("modules.bot_control.is_admin", return_value=True):
                asyncio.run(cmd_exit_uniquifier(msg_exit))
            self.assertNotIn(uid, user_uniquifier_mode)
            self.assertFalse(_is_uniquifier_video_document(msg_doc))
            self.assertEqual(len(msg_exit.answer.call_args[1]["reply_markup"].keyboard), 2)
        finally:
            user_uniquifier_mode.pop(uid, None)

    def test_multi_admin_config_and_notifications(self):
        from modules.bot_control import _is_tg_admin, is_admin, send_autopilot_forward_notice
        from modules.config import (
            _RESOLVED_TG_ADMIN_IDS,
            get_admin_chat_ids,
            get_allowed_tg_usernames,
            load_config,
            register_resolved_admin_username,
        )
        from modules.publisher import send_telegram_alert

        cfg = load_config()
        self.assertIn(1505144588, get_admin_chat_ids(cfg))
        self.assertIn("abdula141", get_allowed_tg_usernames(cfg))
        self.assertTrue(is_admin(1505144588))
        with patch.dict(_RESOLVED_TG_ADMIN_IDS, {}, clear=True):
            self.assertTrue(_is_tg_admin(SimpleNamespace(id=1505144588, username=None)))
            with patch("modules.bot_control.register_resolved_admin_username") as mock_reg:
                self.assertTrue(_is_tg_admin(SimpleNamespace(id=999111222, username="Abdula141")))
                mock_reg.assert_called_once_with("abdula141", 999111222)
            self.assertFalse(_is_tg_admin(SimpleNamespace(id=999111222, username="stranger")))

            # register_resolved_admin_username persists safely without touching real workspace config
            with tempfile.TemporaryDirectory() as td:
                tmp_cfg_path = Path(td) / "config.yaml"
                with patch("modules.config.get_config_path", return_value=tmp_cfg_path):
                    register_resolved_admin_username("@TestUser", 777888999)
                saved_cfg = load_config(tmp_cfg_path)
                self.assertEqual(saved_cfg["telegram"]["resolved_admin_ids"]["testuser"], 777888999)

        # Comma-separated ADMIN_CHAT_ID must never crash and must merge cleanly
        with patch.dict(
            os.environ,
            {"ADMIN_CHAT_ID": "111,222", "ADMIN_CHAT_IDS": "333", "ALLOWED_TG_USERS": "extra_user,444"},
            clear=False,
        ):
            ids = get_admin_chat_ids(cfg)
            self.assertEqual(ids[:4], [111, 222, 333, 444])
            self.assertIn(1505144588, ids)
            self.assertIn("extra_user", get_allowed_tg_usernames(cfg))

        # send_telegram_alert iterates all admin IDs via requests.post and survives partial failure
        with patch("modules.config.get_admin_chat_ids", return_value=[111, 1505144588]), patch.dict(
            os.environ, {"BOT_TOKEN": "123456:TESTTOKEN"}, clear=False
        ), patch(
            "modules.publisher.requests.post",
            side_effect=[SimpleNamespace(ok=False, status_code=403, text="blocked"), SimpleNamespace(ok=True)],
        ) as mock_post:
            res = asyncio.run(send_telegram_alert("test multi-admin alert"))
        self.assertTrue(res)
        self.assertEqual(mock_post.call_count, 2)
        sent_chats = [c[1]["json"]["chat_id"] for c in mock_post.call_args_list]
        self.assertEqual(sent_chats, ["111", "1505144588"])

        # send_autopilot_forward_notice dispatches to all admin IDs
        fake_bot_fwd = SimpleNamespace(
            session=SimpleNamespace(closed=False),
            send_message=AsyncMock(side_effect=[None, RuntimeError("forbidden")]),
        )
        with patch("modules.bot_control.get_admin_chat_ids", return_value=[111, 1505144588]), patch(
            "modules.bot_control.load_config", return_value=cfg
        ):
            asyncio.run(
                send_autopilot_forward_notice(
                    fake_bot_fwd,
                    {"id": 42, "account_name": "acc1", "scheduled_at": "2026-12-01T12:00:00", "caption": "hello"},
                )
            )
        self.assertEqual(fake_bot_fwd.send_message.await_count, 2)


if __name__ == "__main__":
    unittest.main()
