"""Comprehensive unit & integration tests for Reels Factory v2 Pro Studio & Stream Clipper."""

import base64
import hashlib
import hmac
import io
import json
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient

import modules.database as _db
from modules.database import get_db_connection, init_db
from modules.studio_ui import app
from modules.stream_clipper import (
    build_exact_hls_window_cut_command,
    build_karaoke_ass_subtitles,
    build_kick_lowres_audio_command,
    calc_telegram_safe_bitrate_kbps,
    compress_twitch_chat_to_jsonl_gz,
    detect_chat_velocity_peaks,
    is_window_dmca_muted,
)
from modules.v2_db import (
    add_source,
    compute_interval_iou,
    delete_source,
    init_v2_db,
    list_sources,
    reserve_asr_quota,
)
from modules.v2_security import (
    OneTimeTokenStore,
    escape_ass_text,
    is_ip_blocked,
    redact_secrets,
    validate_public_https_url,
    validate_tracked_source,
    verify_twitch_eventsub_signature,
)


class TestReelsFactoryV2Platform(unittest.TestCase):
    def setUp(self):
        os.environ["STUDIO_USER"] = "testadmin"
        os.environ["STUDIO_PASSWORD"] = "secret123"
        self.auth = base64.b64encode(b"testadmin:secret123").decode("ascii")
        self.headers = {"Authorization": f"Basic {self.auth}"}

    def test_v2_security_ssrf_cgnat_ass_escape_eventsub_and_tokens(self):
        for bad_ip in ("127.0.0.1", "10.0.0.5", "169.254.169.254", "100.64.0.1", "::ffff:127.0.0.1", "not-an-ip"):
            self.assertTrue(is_ip_blocked(bad_ip), f"{bad_ip} must be blocked")
        self.assertFalse(is_ip_blocked("8.8.8.8"))

        for bad_url in ("https://twitch.tv:8080/x", "http://twitch.tv/x", "https://twitch.tv:abc/x", "https://[::1/x"):
            ok, _ = validate_public_https_url(bad_url)
            self.assertFalse(ok)
        ok_arg, _, _ = validate_tracked_source("twitch", "--exec=bad")
        self.assertFalse(ok_arg)

        escaped = escape_ass_text(r"{\pos(0,0)}Hello\NWorld" + "\nLine2")
        self.assertNotIn("{", escaped)
        self.assertNotIn("}", escaped)
        self.assertIn(r"\\NWorld\NLine2", escaped)

        red = redact_secrets('{"access_token": "supersecret999"} vk1.a.ABCDEF123456789 123456789:AAHbcdefghijklmnopqrstuvwxyz12345')
        self.assertNotIn("supersecret999", red)
        self.assertNotIn("vk1.a.ABCDEF123456789", red)
        self.assertNotIn("AAHbcdefghijklmnopqrstuvwxyz12345", red)

        secret = "eventsub_sec"
        msg_id = "msg_1"
        ts = datetime.now(timezone.utc).isoformat().replace("+00:00", "Z")
        body = b'{"subscription":{"type":"stream.offline"}}'
        sig = "sha256=" + hmac.new(secret.encode(), msg_id.encode() + ts.encode() + body, hashlib.sha256).hexdigest()
        cache = {}
        ok1, _ = verify_twitch_eventsub_signature(secret, msg_id, ts, body, sig, seen_cache=cache)
        self.assertTrue(ok1)
        ok2, _ = verify_twitch_eventsub_signature(secret, msg_id, ts, body, sig, seen_cache=cache)
        self.assertFalse(ok2)

        store = OneTimeTokenStore(ttl_seconds=60)
        tok = store.issue({"user": 1})
        self.assertEqual(store.consume(tok), {"user": 1})
        self.assertIsNone(store.consume(tok))

    def test_stream_clipper_dmca_chat_streaming_kick_hls_and_karaoke(self):
        segs = [{"offset": 1.0, "duration": 10.0}, {"offset": 8.0, "duration": 10.0}]
        self.assertTrue(is_window_dmca_muted(10.0, 30.0, segs, pad_s=5.0))
        self.assertFalse(is_window_dmca_muted(30.0, 60.0, segs, pad_s=5.0))

        with self.assertRaises(ValueError):
            build_exact_hls_window_cut_command("ffmpeg", "https://127.0.0.1/bad.m3u8", 10, 30, Path("out.mp4"), resolve_dns=False)
        hls_cmd = build_exact_hls_window_cut_command("ffmpeg", "https://video-edge.ttvnw.net/v1/pl.m3u8", 100, 40, Path("out.mp4"), resolve_dns=False)
        proto_val = hls_cmd[hls_cmd.index("-protocol_whitelist") + 1]
        self.assertNotIn("file", proto_val.split(","))
        self.assertNotIn("http", proto_val.split(","))
        self.assertEqual(hls_cmd[hls_cmd.index("-ss") + 1], "95.000")
        self.assertEqual(hls_cmd[hls_cmd.index("-t") + 1], "50.000")

        with self.assertRaises(ValueError):
            build_kick_lowres_audio_command("yt-dlp", "ffmpeg", "https://kick.com/x", Path("o.opus"), proxy_url="file:///bad", resolve_dns=False)

        with tempfile.TemporaryDirectory() as tmp:
            tdir = Path(tmp)
            raw_chat = tdir / "chat.json"
            gz_chat = tdir / "chat.jsonl.gz"
            comments = [
                {"content_offset_seconds": 120.5, "commenter": {"name": f"user_{i}"}, "message": {"body": "KEKW прострел!!"}}
                for i in range(18)
            ] + [
                {"content_offset_seconds": 121.0, "commenter": {"name": "nightbot"}, "message": {"body": "!giveaway"}}
            ]
            raw_chat.write_text(json.dumps({"comments": comments}), encoding="utf-8")
            cnt = compress_twitch_chat_to_jsonl_gz(raw_chat, gz_chat, unlink_raw=True)
            self.assertEqual(cnt, 18)
            self.assertFalse(raw_chat.exists())
            peaks = detect_chat_velocity_peaks(gz_chat, vod_duration_s=600.0, top_k=3)
            self.assertEqual(len(peaks), 1)
            self.assertEqual(peaks[0]["unique_chatters_bin"], 18)
            self.assertAlmostEqual(peaks[0]["start_s"], 102.0, places=1)

            # Empty comments dict should safely yield 0 rows (not keys!)
            empty_chat = tdir / "empty_chat.json"
            empty_gz = tdir / "empty.jsonl.gz"
            empty_chat.write_text(json.dumps({"streamer": {"name": "x"}, "comments": []}), encoding="utf-8")
            self.assertEqual(compress_twitch_chat_to_jsonl_gz(empty_chat, empty_gz, unlink_raw=True), 0)

            ass_path = tdir / "sub.ass"
            build_karaoke_ass_subtitles(
                [{"word": "HELLO", "start": 0.5, "end": 1.0}, {"word": "{evil}", "start": 1.4, "end": 1.9}],
                ass_path,
                highlight_hex="INVALID",
                words_per_line="1-3",
            )
            ass_txt = ass_path.read_text(encoding="utf-8")
            self.assertIn("&H000A9FFF", ass_txt)
            self.assertIn(r"{\k40}{\kf50}", ass_txt)

        self.assertLessEqual(calc_telegram_safe_bitrate_kbps(58.0), 4400)
        self.assertGreaterEqual(calc_telegram_safe_bitrate_kbps(120.0), 700)

    def test_v2_db_isolated_temp_quota_cascade_and_iou(self):
        self.assertAlmostEqual(compute_interval_iou(10, 50, 20, 60), 30 / 50, places=3)
        with tempfile.TemporaryDirectory() as tmp:
            tdb = Path(tmp) / "test_v2.db"
            init_v2_db(db_path=tdb, seed_defaults=False)
            # Re-initializing with seed_defaults=True afterwards must still seed cleanly
            init_v2_db(db_path=tdb, seed_defaults=True)
            src = add_source(1, "twitch", "https://twitch.tv/shroud", target_accounts=["acc1"], db_path=tdb)
            self.assertIn("acc1", src["target_accounts"])
            self.assertTrue(delete_source(1, src["id"], db_path=tdb))
            with get_db_connection(tdb) as conn:
                left = conn.execute("SELECT COUNT(*) FROM v2_source_targets WHERE source_id = ?", (src["id"],)).fetchone()[0]
                self.assertEqual(left, 0)

            with self.assertRaises(ValueError):
                reserve_asr_quota(1, 0, db_path=tdb)
            ok, used, limit = reserve_asr_quota(1, 300, db_path=tdb)
            self.assertTrue(ok)
            self.assertEqual(used, 300)
            ok_over, _, _ = reserve_asr_quota(1, limit + 1, db_path=tdb)
            self.assertFalse(ok_over)

    def test_v2_ui_and_api_end_to_end_isolated_routes(self):
        with tempfile.TemporaryDirectory() as tmp:
            tdb = Path(tmp) / "isolated_v2_api.db"
            cfg_path = Path(tmp) / "config.yaml"
            tmp_cfg = {
                "autopilot": False,
                "accounts": {
                    "acc1": {"platform": "instagram", "handle": "@acc1", "posts_per_day": 3, "active_hours": "10:00-22:00"},
                    "vk1": {"platform": "vk", "handle": "@vk_group", "posts_per_day": 3, "vk_upload_mode": "clips"},
                },
                "telegram": {"channels": ["@test_donor"]},
            }
            with patch.object(_db, "DEFAULT_DB_PATH", tdb), \
                 patch("modules.v2_api.load_config", return_value=tmp_cfg), \
                 patch("modules.v2_api.save_config") as mock_save, \
                 patch("modules.v2_api.BANNERS_UPLOAD_DIR", Path(tmp) / "banners"), \
                 patch("modules.v2_db.load_config", return_value=tmp_cfg), \
                 patch("modules.v2_db.add_telegram_channel"), \
                 patch("modules.v2_db.remove_telegram_channel"):
                init_db(tdb)
                init_v2_db(db_path=tdb, seed_defaults=True)

                client = TestClient(app, raise_server_exceptions=False)
                self.assertEqual(client.get("/v2").status_code, 401)

                r_ui = client.get("/v2", headers=self.headers)
                self.assertEqual(r_ui.status_code, 200)
                self.assertIn("Обзор фермы", r_ui.text)
                self.assertIn("escapeHtml", r_ui.text)
                self.assertIn("autopilot: nextVal", r_ui.text)

                r_ov = client.get("/api/v2/overview", headers=self.headers)
                self.assertEqual(r_ov.status_code, 200)
                self.assertIn("kpis", r_ov.json())

                r_src = client.get("/api/v2/sources", headers=self.headers)
                self.assertEqual(r_src.status_code, 200)
                first_src_id = r_src.json()["sources"][0]["id"]
                r_patch_src = client.patch(
                    f"/api/v2/sources/{first_src_id}",
                    json={"auto_collect_enabled": False},
                    headers=self.headers,
                )
                self.assertEqual(r_patch_src.status_code, 200)
                self.assertEqual(r_patch_src.json()["source"]["auto_collect_enabled"], 0)

                r_q = client.get("/api/v2/queue?platform=all", headers=self.headers)
                self.assertEqual(r_q.status_code, 200)
                self.assertIn("counts", r_q.json())

                # Create new account cleanly via PATCH without NameError
                r_new_acc = client.patch(
                    "/api/v2/accounts/ig_main2",
                    json={"platform": "instagram", "delivery_mode": "manual_tg"},
                    headers=self.headers,
                )
                self.assertEqual(r_new_acc.status_code, 200)
                self.assertEqual(r_new_acc.json()["account"]["delivery_mode"], "manual_tg")
                self.assertTrue(mock_save.called)

                r_pre = client.get("/api/v2/presets", headers=self.headers)
                self.assertEqual(r_pre.status_code, 200)
                self.assertGreaterEqual(len(r_pre.json()["presets"]), 4)

                # Reject fake non-MP4 upload by strict ISO-BMFF magic bytes
                bad_mp4 = io.BytesIO(b"<html>moov_inside_html_hack</html>")
                r_bad_up = client.post(
                    "/api/v2/assets/satisfying/upload",
                    files={"file": ("evil.mp4", bad_mp4, "video/mp4")},
                    headers=self.headers,
                )
                self.assertEqual(r_bad_up.status_code, 400)

                # Test real sample asset URLs, collect-tg & account test connection
                with patch("modules.collector.collect_from_all_channels", return_value=2):
                    r_col = client.post("/api/v2/sources/collect-tg", headers=self.headers)
                    self.assertEqual(r_col.status_code, 200)
                    self.assertEqual(r_col.json()["collected"], 2)

                r_test = client.post("/api/v2/accounts/ig_main2/test", headers=self.headers)
                self.assertEqual(r_test.status_code, 200)
                self.assertTrue(r_test.json()["ok"])

                r_assets = client.get("/api/v2/assets", headers=self.headers)
                self.assertEqual(r_assets.status_code, 200)
                aj = r_assets.json()
                self.assertGreaterEqual(len(aj["satisfying"]), 6)
                first_sat = aj["satisfying"][0]
                self.assertTrue(first_sat["has_video"])
                self.assertTrue(first_sat["stream_url"].startswith("/api/v2/assets/satisfying/"))

                r_sat_stream = client.get(first_sat["stream_url"], headers=self.headers)
                self.assertEqual(r_sat_stream.status_code, 200)
                self.assertEqual(r_sat_stream.headers["content-type"], "video/mp4")

                r_sat_thumb = client.get(first_sat["thumb_url"], headers=self.headers)
                self.assertEqual(r_sat_thumb.status_code, 200)
                self.assertEqual(r_sat_thumb.headers["content-type"], "image/jpeg")

                r_circ = client.get("/api/v2/assets/sample-circle", headers=self.headers)
                self.assertEqual(r_circ.status_code, 200)

                # Check beginner guide & bell popover present in v2 HTML
                self.assertIn("workflowGuideCard", r_ui.text)
                self.assertIn("notifPopover", r_ui.text)
                self.assertIn("phoneTalknetView", r_ui.text)

                # Hardening checks: reject "..", ".bad", "@--config", cross-platform URLs, traversal bg streams
                self.assertIn(client.patch("/api/v2/accounts/..", json={"platform": "instagram"}, headers=self.headers).status_code, (400, 404))
                self.assertEqual(client.patch("/api/v2/accounts/.bad", json={"platform": "instagram"}, headers=self.headers).status_code, 400)
                ok_dash, _, _ = validate_tracked_source("twitch", "@--config", resolve_dns=False)
                self.assertFalse(ok_dash)
                ok_cross, _, _ = validate_tracked_source("twitch", "https://youtube.com/@x", resolve_dns=False)
                self.assertFalse(ok_cross)
                self.assertEqual(client.get("/api/v2/assets/background/acc1/.env/stream", headers=self.headers).status_code, 404)

                # Presets save & merge bg_asset + slime_asset + delete custom preset
                r_psave = client.post(
                    "/api/v2/presets/custom_split_test",
                    json={"name": "Custom", "layout_mode": "slime_split", "bg_asset": "bg_beach.mp4", "slime_asset": "shared_soap_pastel.mp4"},
                    headers=self.headers,
                )
                self.assertEqual(r_psave.status_code, 200)
                self.assertEqual(r_psave.json()["preset"]["slime_asset"], "shared_soap_pastel.mp4")
                self.assertEqual(r_psave.json()["preset"]["bg_asset"], "bg_beach.mp4")
                self.assertEqual(client.delete("/api/v2/presets/custom_split_test", headers=self.headers).status_code, 200)
                self.assertEqual(client.delete("/api/v2/presets/gaming_split", headers=self.headers).status_code, 400)

                # Settings & quotas + sample covers + delete account
                r_set = client.get("/api/v2/settings", headers=self.headers)
                self.assertEqual(r_set.status_code, 200)
                self.assertIn("quotas", r_set.json())
                self.assertIn("r2_configured", r_set.json())
                r_cov = client.get("/api/v2/assets/sample-cover/sample_cover_neon.jpg", headers=self.headers)
                self.assertEqual(r_cov.status_code, 200)
                r_del_acc = client.delete("/api/v2/accounts/ig_main2", headers=self.headers)
                self.assertEqual(r_del_acc.status_code, 200)

                # New v2.3 regression checks: 16:9 sample frames, calendar bucket with updated_at fallback,
                # posts_per_day 1..100 & default tg_circles, banner atomic upload/reset, circle config sync,
                # crf=23 persistence, and DOM/i18n contract.
                r_sf = client.get("/api/v2/assets/sample-frame/sample_stream_16x9.jpg", headers=self.headers)
                self.assertEqual(r_sf.status_code, 200)
                self.assertEqual(client.get("/api/v2/assets/sample-frame/../../secret.txt", headers=self.headers).status_code, 404)

                # Default preset for accounts must be tg_circles, and posts_per_day supports up to 100
                r_acc_list = client.get("/api/v2/accounts", headers=self.headers)
                self.assertEqual(r_acc_list.status_code, 200)
                acc_map = {a["account_key"]: a for a in r_acc_list.json()["accounts"]}
                self.assertEqual(acc_map["acc1"]["preset_key"], "tg_circles")
                r_ppd42 = client.patch("/api/v2/accounts/acc1", json={"posts_per_day": 42}, headers=self.headers)
                self.assertEqual(r_ppd42.status_code, 200)
                self.assertEqual(r_ppd42.json()["account"]["posts_per_day"], 42)
                self.assertEqual(client.patch("/api/v2/accounts/acc1", json={"posts_per_day": 101}, headers=self.headers).status_code, 422)
                self.assertEqual(client.patch("/api/v2/accounts/acc1", json={"preset_key": "nonexistent_preset_xyz"}, headers=self.headers).status_code, 404)

                # Saving circle_bg preset with crf=23 persists across init_v2_db & syncs auto_music_by_loudness
                r_circ_save = client.post(
                    "/api/v2/presets/tg_circles",
                    json={"layout_mode": "circle_bg", "circle_size": 780, "circle_y": 660, "music_mode": "auto", "crf_quality": 23},
                    headers=self.headers,
                )
                self.assertEqual(r_circ_save.status_code, 200)
                init_v2_db(db_path=tdb)
                pre_after = [p for p in client.get("/api/v2/presets", headers=self.headers).json()["presets"] if p["preset_key"] == "tg_circles"][0]
                self.assertEqual(pre_after["crf_quality"], 23)
                self.assertEqual(tmp_cfg["accounts"]["acc1"]["circle_size"], 780)
                self.assertTrue(tmp_cfg["accounts"]["acc1"]["auto_music_by_loudness"])

                # Banner info, atomic PNG upload (preserving previous on bad second upload), and reset
                from PIL import Image
                r_bget = client.get("/api/v2/assets/banners", headers=self.headers)
                self.assertEqual(r_bget.status_code, 200)
                png_buf = io.BytesIO()
                Image.new("RGBA", (320, 120), (10, 132, 255, 255)).save(png_buf, format="PNG")
                r_bup = client.post(
                    "/api/v2/assets/banner/upload",
                    files={"file": ("my_banner.png", png_buf.getvalue(), "image/png")},
                    headers=self.headers,
                )
                self.assertEqual(r_bup.status_code, 200)
                saved_banner_name = r_bup.json()["filename"]
                # Verify BANNERS_UPLOAD_DIR patch worked & isolated upload
                self.assertTrue((Path(tmp) / "banners" / saved_banner_name).exists())
                # Invalid subsequent upload must fail 400 WITHOUT deleting existing uploaded custom banner
                r_bup_bad = client.post(
                    "/api/v2/assets/banner/upload",
                    files={"file": ("corrupt.png", b"NOT_A_PNG", "image/png")},
                    headers=self.headers,
                )
                self.assertEqual(r_bup_bad.status_code, 400)
                self.assertTrue((Path(tmp) / "banners" / saved_banner_name).exists())
                r_brst = client.post("/api/v2/assets/banner/reset", headers=self.headers)
                self.assertEqual(r_brst.status_code, 200)
                self.assertFalse(client.get("/api/v2/assets/banners", headers=self.headers).json()["is_custom"])

                # Calendar bucket resolves POSTED weekday from updated_at when scheduled_at is NULL
                pid = _db.add_video(account_name="acc1", source_key="cal_posted_1", raw_path="data/raw/c.mp4")
                _db.update_video(pid, status="POSTED")
                r_cal = client.get("/api/v2/queue?bucket=calendar&limit=50", headers=self.headers)
                self.assertEqual(r_cal.status_code, 200)
                cal_posted = [x for x in r_cal.json()["videos"] if x["id"] == pid]
                self.assertEqual(len(cal_posted), 1)
                self.assertIn(cal_posted[0]["scheduled_weekday"], range(0, 7))

                # Studio test-render keeps bound preset intact on account
                with patch("scripts.test_render.run_test_render") as mock_tr, patch("modules.reviewer.review_video", return_value={"passed": True, "status": "OK"}):
                    out_mp4 = Path(tmp) / "rendered" / "test_reel_mock.mp4"
                    out_mp4.parent.mkdir(parents=True, exist_ok=True)
                    out_mp4.write_bytes(b"\x00\x00\x00\x18ftypmp42" + b"\x00" * 32)
                    mock_tr.return_value = out_mp4
                    r_tr = client.post("/api/v2/studio/test-render?account=acc1&preset_key=tg_circles", headers=self.headers)
                    self.assertEqual(r_tr.status_code, 200)
                    self.assertIn("/api/video/rendered/", r_tr.json()["video_url"])

                # Frontend V2 HTML contract: unique IDs, all getElementById targets exist, no missing i18n keys, no karaoke jargon
                html = r_ui.text
                import re
                from collections import Counter
                all_ids = re.findall(r'id="([^"]+)"', html)
                dups = [k for k, v in Counter(all_ids).items() if v > 1]
                self.assertEqual(dups, [])
                referenced_ids = set(re.findall(r"document\.getElementById\('([^']+)'\)", html))
                missing_ids = sorted(referenced_ids - set(all_ids))
                self.assertEqual(missing_ids, [])
                i18n_keys = set(re.findall(r'data-i18n="([^"]+)"', html))
                ru_blk = html.split("  ru: {")[1].split("  },\n  en: {")[0]
                en_blk = html.split("  en: {")[1].split("  }\n};")[0]
                self.assertEqual(sorted(i18n_keys - set(re.findall(r"(\w+):", ru_blk))), [])
                self.assertEqual(sorted(i18n_keys - set(re.findall(r"(\w+):", en_blk))), [])
                self.assertNotIn("караоке", html.lower())
                self.assertNotIn("karaoke", html.lower())


if __name__ == "__main__":
    unittest.main()
