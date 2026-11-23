import datetime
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


if __name__ == "__main__":
    unittest.main()
