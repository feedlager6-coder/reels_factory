import unittest
import datetime
import os
import time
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

    def test_multi_video_scheduling_respects_daily_limits(self):
        """Tests that scheduling 15 videos sequentially respects posts_per_day = 3 and active hours."""
        test_cfg = {
            "accounts": {
                "acc_test": {
                    "active_hours": "09:00-23:00",
                    "posts_per_day": 3,
                    "jitter_minutes": 5,
                }
            }
        }
        # Simulate an in-memory schedule tracker
        scheduled_db = []

        def mock_db_execute(query, params=None):
            mock_cursor = MagicMock()
            if "SELECT scheduled_at FROM videos" in query:
                if scheduled_db:
                    latest = scheduled_db[-1]
                    mock_cursor.fetchone.return_value = {"scheduled_at": latest}
                else:
                    mock_cursor.fetchone.return_value = None
            return mock_cursor

        def mock_posted_count(account_name=None, target_date=None, db_path=None):
            return 0

        def mock_scheduled_count(account_name=None, target_date=None, db_path=None):
            # Count how many in scheduled_db match target_date in MSK
            cnt = 0
            for s in scheduled_db:
                dt = datetime.datetime.fromisoformat(s).astimezone(MSK_TZ)
                if dt.strftime("%Y-%m-%d") == target_date:
                    cnt += 1
            return cnt

        mock_now = datetime.datetime(2026, 11, 23, 8, 30, tzinfo=MSK_TZ)
        with patch("modules.publisher.get_now_msk", return_value=mock_now), \
             patch("modules.publisher.get_db_connection") as mock_conn, \
             patch("modules.publisher.get_daily_posted_count", side_effect=mock_posted_count), \
             patch("modules.publisher.get_daily_scheduled_count", side_effect=mock_scheduled_count):
            
            mock_conn.return_value.__enter__.return_value.execute.side_effect = mock_db_execute

            # Schedule 15 videos
            for _ in range(15):
                sched_iso = schedule_video_time("acc_test", cfg=test_cfg)
                scheduled_db.append(sched_iso)

            self.assertEqual(len(scheduled_db), 15)

            # Analyze day distribution in MSK
            day_counts = {}
            for s in scheduled_db:
                dt_msk = datetime.datetime.fromisoformat(s).astimezone(MSK_TZ)
                # Ensure within active hours (09:00 - 23:00)
                self.assertGreaterEqual(dt_msk.hour, 9, f"Scheduled before 09:00: {dt_msk}")
                self.assertLessEqual(dt_msk.hour, 23, f"Scheduled after 23:00: {dt_msk}")
                d_str = dt_msk.strftime("%Y-%m-%d")
                day_counts[d_str] = day_counts.get(d_str, 0) + 1

            # No single day may have more than 3 posts!
            for d_str, count in day_counts.items():
                self.assertLessEqual(count, 3, f"Day {d_str} has {count} posts, exceeding limit of 3!")

            # 15 posts / 3 per day = 5 days
            self.assertEqual(len(day_counts), 5, f"Expected 5 days for 15 posts, got {len(day_counts)} days: {day_counts}")

    def test_get_due_approved_videos_tz_aware(self):
        """Verifies that get_due_approved_videos accurately filters due videos regardless of ISO formatting."""
        from modules.database import get_due_approved_videos

        now = datetime.datetime.now(datetime.timezone.utc)
        past_str = (now - datetime.timedelta(minutes=10)).isoformat()
        future_str = (now + datetime.timedelta(minutes=30)).isoformat()

        with patch("modules.database.get_db_connection") as mock_conn:
            mock_cur = MagicMock()
            mock_cur.fetchall.return_value = [
                {"id": 1, "account_name": "acc1", "status": "APPROVED", "scheduled_at": past_str},
                {"id": 2, "account_name": "acc1", "status": "APPROVED", "scheduled_at": future_str},
                {"id": 3, "account_name": "acc1", "status": "APPROVED", "scheduled_at": None},
            ]
            mock_conn.return_value.__enter__.return_value.execute.return_value = mock_cur

            due = get_due_approved_videos("acc1")
            due_ids = [d["id"] for d in due]
            # Past and None should be due, future should NOT
            self.assertIn(1, due_ids)
            self.assertIn(3, due_ids)
            self.assertNotIn(2, due_ids)

    def test_cleanup_volume_storage_protects_approved_files(self):
        """Ensures that cleanup_volume_storage never deletes files belonging to APPROVED or NEEDS_REVIEW videos,
        and protects files created within the last 10 minutes."""
        test_dir = PROJECT_ROOT / "data" / "rendered"
        test_dir.mkdir(parents=True, exist_ok=True)
        dummy_approved = test_dir / "protected_approved_test.mp4"
        dummy_approved.write_bytes(b"0" * 1024)

        dummy_orphan = test_dir / "orphan_test_file.mp4"
        dummy_orphan.write_bytes(b"0" * 1024)

        dummy_recent_orphan = test_dir / "recent_orphan_test.mp4"
        dummy_recent_orphan.write_bytes(b"0" * 1024)

        # Set old timestamps for dummy_approved and dummy_orphan (> 10 min old)
        old_time = time.time() - 1200
        os.utime(dummy_approved, (old_time, old_time))
        os.utime(dummy_orphan, (old_time, old_time))

        try:
            with patch("modules.database.get_db_connection") as mock_conn:
                mock_db = MagicMock()
                # Mock SQLite returning dummy_approved as an active APPROVED video
                mock_db.execute.return_value.fetchall.return_value = [
                    {"rendered_path": str(dummy_approved)}
                ]
                mock_conn.return_value.__enter__.return_value = mock_db

                res = cleanup_volume_storage()
                # dummy_approved must STILL EXIST even if old
                self.assertTrue(dummy_approved.exists(), "Approved video file was deleted by cleanup!")
                # recent orphan must STILL EXIST due to 10-minute safety window
                self.assertTrue(dummy_recent_orphan.exists(), "Recent file (<10 min) was deleted by cleanup!")
                # old orphan file should be cleaned
                self.assertFalse(dummy_orphan.exists(), "Old orphan file was not cleaned!")
        finally:
            dummy_approved.unlink(missing_ok=True)
            dummy_orphan.unlink(missing_ok=True)
            dummy_recent_orphan.unlink(missing_ok=True)


if __name__ == "__main__":
    unittest.main()
