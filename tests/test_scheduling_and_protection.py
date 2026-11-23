import unittest
import datetime
from pathlib import Path
from unittest.mock import patch, MagicMock

from modules.publisher import (
    MSK_TZ,
    get_now_msk,
    format_scheduled_time_human,
    schedule_video_time,
)
from modules.config import cleanup_volume_storage, PROJECT_ROOT


class TestSchedulingAndProtection(unittest.TestCase):
    def test_format_scheduled_time_human_today(self):
        now_msk = get_now_msk()
        sample_utc = now_msk.replace(hour=14, minute=30).astimezone(datetime.timezone.utc).isoformat()
        formatted = format_scheduled_time_human(sample_utc)
        self.assertIn("14:30", formatted)
        self.assertIn("МСК", formatted)

    def test_format_scheduled_time_human_tomorrow(self):
        now_msk = get_now_msk()
        tomorrow_msk = (now_msk + datetime.timedelta(days=1)).replace(hour=10, minute=15)
        sample_utc = tomorrow_msk.astimezone(datetime.timezone.utc).isoformat()
        formatted = format_scheduled_time_human(sample_utc)
        self.assertIn("Завтра", formatted)
        self.assertIn("10:15", formatted)
        self.assertIn("МСК", formatted)

    def test_schedule_video_time_active_hours_msk(self):
        test_cfg = {
            "accounts": {
                "acc1": {
                    "active_hours": "09:00-23:00",
                    "posts_per_day": 3,
                    "jitter_minutes": 10,
                }
            }
        }
        sched_iso = schedule_video_time("acc1", cfg=test_cfg)
        self.assertIsInstance(sched_iso, str)
        dt_utc = datetime.datetime.fromisoformat(sched_iso)
        dt_msk = dt_utc.astimezone(MSK_TZ)
        # Hour in MSK must be within [9, 23]
        self.assertGreaterEqual(dt_msk.hour, 9)
        self.assertLessEqual(dt_msk.hour, 23)

    def test_cleanup_volume_storage_protects_approved_files(self):
        """Ensures that cleanup_volume_storage never deletes files belonging to APPROVED or NEEDS_REVIEW videos."""
        test_dir = PROJECT_ROOT / "data" / "rendered"
        test_dir.mkdir(parents=True, exist_ok=True)
        dummy_approved = test_dir / "protected_approved_test.mp4"
        dummy_approved.write_bytes(b"0" * 1024)

        dummy_orphan = test_dir / "orphan_test_file.mp4"
        dummy_orphan.write_bytes(b"0" * 1024)

        try:
            with patch("modules.database.get_db_connection") as mock_conn:
                mock_db = MagicMock()
                # Mock SQLite returning dummy_approved as an active APPROVED video
                mock_db.execute.return_value.fetchall.return_value = [
                    {"rendered_path": str(dummy_approved)}
                ]
                mock_conn.return_value.__enter__.return_value = mock_db

                res = cleanup_volume_storage()
                # dummy_approved must STILL EXIST
                self.assertTrue(dummy_approved.exists(), "Approved video file was deleted by cleanup!")
                # orphan file should be cleaned
                self.assertFalse(dummy_orphan.exists(), "Orphan file was not cleaned!")
        finally:
            dummy_approved.unlink(missing_ok=True)
            dummy_orphan.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
