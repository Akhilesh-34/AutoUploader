import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.ffmpeg_engine import FFmpegError, resolve_ffmpeg, run_trim
from core.media_probe import MediaProbeError, probe_media, resolve_ffprobe


class TestFFmpegEngine(unittest.TestCase):
    @patch("shutil.which", return_value=None)
    def test_missing_ffmpeg_and_ffprobe(self, _mock):
        with self.assertRaises(FFmpegError):
            resolve_ffmpeg()
        with self.assertRaises(MediaProbeError):
            resolve_ffprobe()

    @patch("core.ffmpeg_engine.resolve_ffmpeg", return_value="ffmpeg")
    @patch("subprocess.run")
    def test_failed_ffmpeg_process(self, mock_run, _mock_res):
        mock_run.return_value = MagicMock(returncode=1, stderr="Invalid data found")
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.mp4"
            src.write_bytes(b"data")
            with self.assertRaises(FFmpegError) as ctx:
                run_trim(src, Path(tmp) / "out.mp4", start_time=1.0)
            self.assertIn("Invalid data found", str(ctx.exception))

    @patch("core.ffmpeg_engine.resolve_ffmpeg", return_value="ffmpeg")
    @patch("subprocess.run", side_effect=subprocess.TimeoutExpired(cmd="ffmpeg", timeout=10))
    def test_ffmpeg_timeout(self, _mock_run, _mock_res):
        with tempfile.TemporaryDirectory() as tmp:
            src = Path(tmp) / "in.mp4"
            src.write_bytes(b"data")
            with self.assertRaises(FFmpegError):
                run_trim(src, Path(tmp) / "out.mp4", start_time=1.0, timeout=10)

    def test_corrupted_source_probe_fails(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "corrupt.mp4"
            bad.write_bytes(b"not a video")
            with self.assertRaises(MediaProbeError):
                probe_media(bad)


if __name__ == "__main__":
    unittest.main()
