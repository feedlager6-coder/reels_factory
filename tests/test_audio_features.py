import unittest
from pathlib import Path
from unittest.mock import patch, MagicMock

from modules.renderer import (
    measure_audio_loudness,
    has_audio_stream,
    render_reel,
    PROJECT_ROOT,
)


class TestAudioFeatures(unittest.TestCase):
    def setUp(self):
        self.sample_circle = PROJECT_ROOT / "assets" / "samples" / "test_circle.mp4"
        self.sample_music = PROJECT_ROOT / "assets" / "music" / "test_ambient.mp3"

    def test_measure_audio_loudness_real_file(self):
        """Checks loudness measurement on existing test circle."""
        if not self.sample_circle.exists():
            self.skipTest("Sample test_circle.mp4 not present")
        
        info = measure_audio_loudness(self.sample_circle, max_analyze_seconds=5.0)
        self.assertIsInstance(info, dict)
        self.assertTrue(info.get("has_audio"))
        self.assertIsNotNone(info.get("mean_volume"))
        self.assertIsInstance(info["mean_volume"], float)
        # Normal audio volume is between -50 dB and 0 dB
        self.assertLessEqual(info["mean_volume"], 0.0)
        self.assertGreaterEqual(info["mean_volume"], -60.0)

    def test_measure_audio_loudness_missing_file(self):
        """Checks fallback for nonexistent file."""
        nonexistent = PROJECT_ROOT / "assets" / "nonexistent_audio.mp4"
        info = measure_audio_loudness(nonexistent)
        self.assertFalse(info.get("has_audio"))
        self.assertIsNone(info.get("mean_volume"))
        self.assertIsNone(info.get("max_volume"))

    @patch("modules.renderer.measure_audio_loudness")
    @patch("subprocess.run")
    def test_auto_music_by_loudness_skips_music_when_loud(self, mock_run, mock_loudness):
        """When circle is louder than threshold, auto-music skips background music."""
        mock_loudness.return_value = {"mean_volume": -18.0, "max_volume": -0.5, "has_audio": True}
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        bg = PROJECT_ROOT / "фон.mov"
        banner = PROJECT_ROOT / "assets" / "banner_alpha.mov"
        out = PROJECT_ROOT / "data" / "rendered" / "test_loud_reel.mp4"

        with patch("modules.renderer.get_duration", return_value=10.0), \
             patch("modules.renderer.ensure_mask"), \
             patch("modules.renderer.ensure_circle_shadow"), \
             patch("modules.renderer.has_audio_stream", return_value=True):
            render_reel(
                circle_path=self.sample_circle,
                bg_path=bg,
                banner_alpha_path=banner,
                music_path=self.sample_music,
                output_path=out,
                auto_music_by_loudness=True,
                loudness_threshold_db=-28.0,
                music_volume=0.25,
            )

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        # Background music file should NOT be added to inputs since video was loud
        self.assertNotIn("test_ambient.mp3", cmd_str)
        # Sidechain compress should NOT be present since music was skipped
        self.assertNotIn("sidechaincompress", cmd_str)

    @patch("modules.renderer.measure_audio_loudness")
    @patch("subprocess.run")
    def test_auto_music_by_loudness_keeps_music_when_quiet(self, mock_run, mock_loudness):
        """When circle is quieter than threshold, auto-music includes background music."""
        mock_loudness.return_value = {"mean_volume": -38.0, "max_volume": -15.0, "has_audio": True}
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        bg = PROJECT_ROOT / "фон.mov"
        banner = PROJECT_ROOT / "assets" / "banner_alpha.mov"
        out = PROJECT_ROOT / "data" / "rendered" / "test_quiet_reel.mp4"

        with patch("modules.renderer.get_duration", return_value=10.0), \
             patch("modules.renderer.ensure_mask"), \
             patch("modules.renderer.ensure_circle_shadow"), \
             patch("modules.renderer.has_audio_stream", return_value=True):
            render_reel(
                circle_path=self.sample_circle,
                bg_path=bg,
                banner_alpha_path=banner,
                music_path=self.sample_music,
                output_path=out,
                auto_music_by_loudness=True,
                loudness_threshold_db=-28.0,
                music_volume=0.25,
            )

        cmd = mock_run.call_args[0][0]
        cmd_str = " ".join(cmd)
        # Background music file SHOULD be added
        self.assertIn("test_ambient.mp3", cmd_str)
        self.assertIn("sidechaincompress", cmd_str)

    @patch("subprocess.run")
    def test_music_start_offset_filter(self, mock_run):
        """Checks that music_start_offset inserts atrim and asetpts into filtergraph."""
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        bg = PROJECT_ROOT / "фон.mov"
        banner = PROJECT_ROOT / "assets" / "banner_alpha.mov"
        out = PROJECT_ROOT / "data" / "rendered" / "test_offset_reel.mp4"

        with patch("modules.renderer.get_duration", return_value=10.0), \
             patch("modules.renderer.ensure_mask"), \
             patch("modules.renderer.ensure_circle_shadow"), \
             patch("modules.renderer.has_audio_stream", return_value=True):
            render_reel(
                circle_path=self.sample_circle,
                bg_path=bg,
                banner_alpha_path=banner,
                music_path=self.sample_music,
                output_path=out,
                music_start_offset=8.5,
                music_volume=0.25,
            )

        cmd = mock_run.call_args[0][0]
        filter_complex_idx = cmd.index("-filter_complex") + 1
        filter_complex = cmd[filter_complex_idx]
        self.assertIn("atrim=start=8.50", filter_complex)

    @patch("subprocess.run")
    def test_audio_video_pts_sync_and_no_silenceremove(self, mock_run):
        """Checks PTS-STARTPTS alignment, aresample async=1000, and absence of silenceremove."""
        mock_proc = MagicMock()
        mock_proc.returncode = 0
        mock_run.return_value = mock_proc

        bg = PROJECT_ROOT / "фон.mov"
        banner = PROJECT_ROOT / "assets" / "banner_alpha.mov"
        out = PROJECT_ROOT / "data" / "rendered" / "test_sync_reel.mp4"

        with patch("modules.renderer.get_duration", return_value=10.0), \
             patch("modules.renderer.ensure_mask"), \
             patch("modules.renderer.ensure_circle_shadow"), \
             patch("modules.renderer.has_audio_stream", return_value=True):
            render_reel(
                circle_path=self.sample_circle,
                bg_path=bg,
                banner_alpha_path=banner,
                music_path=self.sample_music,
                output_path=out,
                trim_start_silence=False,
            )

        cmd = mock_run.call_args[0][0]
        filter_complex_idx = cmd.index("-filter_complex") + 1
        filter_complex = cmd[filter_complex_idx]

        # Video must use (PTS-STARTPTS)
        self.assertIn("*(PTS-STARTPTS)", filter_complex)
        # Audio must use asetpts=PTS-STARTPTS
        self.assertIn("asetpts=PTS-STARTPTS", filter_complex)
        # Audio must use aresample=async=1000:first_pts=0
        self.assertIn("aresample=async=1000:first_pts=0", filter_complex)
        # Voice must NOT contain silenceremove (which causes desync)
        self.assertNotIn("silenceremove", filter_complex)


if __name__ == "__main__":
    unittest.main()
