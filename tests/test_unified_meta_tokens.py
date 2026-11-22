import os
import unittest
from unittest.mock import MagicMock, patch

from modules.publisher import (
    InstagramPublishError,
    check_and_refresh_token,
    get_graph_base_url,
    publish_reel,
    refresh_long_lived_token,
)
from modules.studio_ui import VerifyTokenRequest, api_verify_instagram_token


class TestUnifiedMetaTokens(unittest.TestCase):
    def test_get_graph_base_url(self):
        # EAA tokens -> graph.facebook.com
        self.assertEqual(
            get_graph_base_url("EAAXYtlOIKFsBTLr3pTLqYyTBqrf..."),
            "https://graph.facebook.com/v24.0",
        )
        self.assertEqual(
            get_graph_base_url("  EAAB12345  "),
            "https://graph.facebook.com/v24.0",
        )

        # Non-EAA (IG or standard tokens) -> graph.instagram.com
        self.assertEqual(
            get_graph_base_url("IGQWR0..."),
            "https://graph.instagram.com/v24.0",
        )
        self.assertEqual(
            get_graph_base_url("random_token"),
            "https://graph.instagram.com/v24.0",
        )
        self.assertEqual(
            get_graph_base_url(""),
            "https://graph.instagram.com/v24.0",
        )

    def test_eaa_token_skip_refresh(self):
        # Permanent EAA tokens must not call Meta refresh endpoint
        with patch("requests.get") as mock_get:
            res = refresh_long_lived_token("EAAToken123")
            self.assertEqual(res, {"access_token": "EAAToken123"})
            mock_get.assert_not_called()

    @patch("modules.publisher.get_account_state")
    def test_check_and_refresh_token_eaa(self, mock_state):
        mock_state.return_value = {
            "access_token": "EAATestTokenPermanent",
            "token_updated_at": "2020-01-01T00:00:00+00:00",  # Very old
        }
        with patch("modules.publisher.refresh_long_lived_token") as mock_refresh:
            tok = check_and_refresh_token("acc1")
            self.assertEqual(tok, "EAATestTokenPermanent")
            mock_refresh.assert_not_called()

    @patch("time.sleep", return_value=None)
    @patch("requests.post")
    @patch("requests.get")
    def test_publish_reel_with_eaa_token(self, mock_get, mock_post, mock_sleep):
        # Step 1 response
        mock_resp1 = MagicMock()
        mock_resp1.ok = True
        mock_resp1.json.return_value = {"id": "container_123"}

        # Step 3 response
        mock_resp3 = MagicMock()
        mock_resp3.ok = True
        mock_resp3.json.return_value = {"id": "media_post_789"}

        mock_post.side_effect = [mock_resp1, mock_resp3]

        # Step 2 poll response
        mock_resp2 = MagicMock()
        mock_resp2.ok = True
        mock_resp2.json.return_value = {"status_code": "FINISHED"}
        mock_get.return_value = mock_resp2

        media_id = publish_reel(
            ig_user_id="17841474328679033",
            access_token="EAA_SAMPLE_TOKEN",
            video_public_url="https://app.up.railway.app/public_media/test.mp4",
            caption="Test Caption",
        )

        self.assertEqual(media_id, "media_post_789")

        # Verify calls went to graph.facebook.com
        step1_url = mock_post.call_args_list[0][0][0]
        self.assertTrue(step1_url.startswith("https://graph.facebook.com/v24.0/17841474328679033/media"))

        step2_url = mock_get.call_args_list[0][0][0]
        self.assertTrue(step2_url.startswith("https://graph.facebook.com/v24.0/container_123"))

        step3_url = mock_post.call_args_list[1][0][0]
        self.assertTrue(step3_url.startswith("https://graph.facebook.com/v24.0/17841474328679033/media_publish"))

    @patch("time.sleep", return_value=None)
    @patch("requests.post")
    @patch("requests.get")
    def test_publish_reel_container_error(self, mock_get, mock_post, mock_sleep):
        mock_resp1 = MagicMock()
        mock_resp1.ok = True
        mock_resp1.json.return_value = {"id": "container_err"}
        mock_post.return_value = mock_resp1

        mock_resp2 = MagicMock()
        mock_resp2.ok = True
        mock_resp2.json.return_value = {
            "status_code": "ERROR",
            "error": {"message": "Video format invalid: aspect ratio mismatch"},
        }
        mock_get.return_value = mock_resp2

        with self.assertRaises(InstagramPublishError) as ctx:
            publish_reel(
                ig_user_id="12345",
                access_token="EAA123",
                video_public_url="https://url/test.mp4",
                caption="caption",
            )
        self.assertIn("aspect ratio mismatch", str(ctx.exception))

    @patch("requests.get")
    def test_verify_token_eaa_with_user_id(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "id": "17841474328679033",
            "username": "cnn.ys1",
            "name": "CNN mem",
            "followers_count": 0,
        }
        mock_get.return_value = mock_resp

        req = VerifyTokenRequest(
            account="acc1",
            token="EAAXYtlOIKFsB...",
            ig_user_id="17841474328679033",
        )
        res = api_verify_instagram_token(req)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["ig_user_id"], "17841474328679033")
        self.assertEqual(res["username"], "cnn.ys1")
        self.assertEqual(res["account_type"], "UNIFIED_SYSTEM_USER")
        self.assertEqual(res["days_left"], "Бессрочный (Unified Login)")

    @patch("requests.get")
    def test_verify_token_eaa_auto_discovery(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.ok = True
        mock_resp.json.return_value = {
            "data": [{"id": "17841474328679033", "username": "cnn.ys1"}]
        }
        mock_get.return_value = mock_resp

        req = VerifyTokenRequest(
            account="acc1",
            token="EAAXYtlOIKFsB...",
            ig_user_id="",
        )
        res = api_verify_instagram_token(req)
        self.assertEqual(res["status"], "ok")
        self.assertEqual(res["ig_user_id"], "17841474328679033")
        self.assertEqual(res["username"], "cnn.ys1")

    @patch("requests.get")
    def test_verify_token_error_message_and_code(self, mock_get):
        mock_resp = MagicMock()
        mock_resp.ok = False
        mock_resp.json.return_value = {
            "error": {
                "message": "Invalid OAuth access token - Cannot parse access token",
                "code": 190,
            }
        }
        mock_get.return_value = mock_resp

        req = VerifyTokenRequest(
            account="acc1",
            token="EAA_INVALID",
            ig_user_id="17841474328679033",
        )
        res = api_verify_instagram_token(req)
        self.assertEqual(res["status"], "error")
        self.assertIn("Code 190", res["message"])
        self.assertIn("Invalid OAuth access token", res["message"])


if __name__ == "__main__":
    unittest.main()
