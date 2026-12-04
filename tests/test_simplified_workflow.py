import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.dashboard import Dashboard
from core.cleanup_manager import CleanupError, safe_cleanup_job
from core.scanner import sha256_file
from core.video_scanner import scan_raw_folder
from core.watermark_processor import WatermarkError, apply_watermark, compute_watermark_geometry, select_watermark_profile
from core.youtube_client import YouTubeClient, YouTubeUploadError
from database.db import JobDatabase


def _create_synthetic_video(path: Path, duration: float = 2.0):
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=blue:s=320x240:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
            str(path),
        ],
        capture_output=True,
        check=True,
    )


def _create_synthetic_png(path: Path):
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", "color=c=red@0.5:s=64x64:d=0.1",
            "-frames:v", "1",
            str(path),
        ],
        capture_output=True,
        check=True,
    )


class TestSimplifiedWorkflow(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_dashboard_has_four_tabs(self):
        w = Dashboard()
        self.assertEqual(w.pages.count(), 5)
        titles = [b.text() for b in w.nav_buttons]
        self.assertEqual(titles, ["Dashboard", "Videos", "Watermark Editor", "Upload History", "Settings"])
        w.close()

    def test_scan_watermark_and_safe_cleanup(self):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            raw_dir = t / "input"
            final_dir = t / "final"
            thumbs_dir = t / "thumbs"
            raw_dir.mkdir()
            final_dir.mkdir()

            vid = raw_dir / "clip.mp4"
            wm = t / "logo.png"
            _create_synthetic_video(vid, duration=2.0)
            _create_synthetic_png(wm)
            orig_hash = sha256_file(vid)

            db = JobDatabase(t / "autouploader.sqlite3")
            res1 = scan_raw_folder(db, str(raw_dir), thumbs_dir)
            self.assertEqual(res1["added"], 1)
            res2 = scan_raw_folder(db, str(raw_dir), thumbs_dir)
            self.assertEqual(res2["added"], 0)
            self.assertEqual(res2["skipped_duplicates"], 1)

            job_id = db.list_jobs()[0]["id"]
            wm_res = apply_watermark(vid, wm, final_dir, overwrite=True)
            out_path = Path(wm_res["output_path"])
            self.assertTrue(out_path.is_file())
            self.assertEqual(wm_res["output_meta"]["resolution"], "320x240")
            self.assertTrue(wm_res["output_meta"]["has_audio"])
            self.assertEqual(sha256_file(vid), orig_hash)

            db.update_watermark_result(job_id, str(out_path), "PROCESSED")

            # Cleanup refused before verified upload
            with self.assertRaises(CleanupError):
                safe_cleanup_job(db, job_id, raw_dir, final_dir, enabled=True, confirmation_granted=True)

            # Record verified upload, then cleanup
            db.record_upload_result(
                job_id, "UPLOADED", video_id="yt123", url="https://youtube.com/watch?v=yt123", verified=True
            )
            with patch("core.cleanup_manager.move_to_recycle_bin") as mock_recycle:
                c_res = safe_cleanup_job(db, job_id, raw_dir, final_dir, enabled=True, confirmation_granted=True)
                self.assertEqual(c_res["cleanup_status"], "COMPLETED")
                self.assertEqual(mock_recycle.call_count, 2)

            # Fingerprint preserved
            self.assertEqual(db.get_job(job_id)["content_hash"], orig_hash)

    def test_youtube_rejects_past_schedule(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            vid = t / "v.mp4"
            vid.write_bytes(b"mp4")
            yt = YouTubeClient(t / "cs.json", t / "tok.json")
            with self.assertRaises(YouTubeUploadError):
                yt.upload_video(vid, "Title", "Desc", publish_at="2020-01-01T00:00:00Z")

    def test_orientation_aware_watermark_profile_selection(self):
        cfg = {
            "watermark": {"position": "bottom-right", "scale_percent": 18.0, "opacity": 0.85, "margin_x_percent": 2.0, "margin_y_percent": 2.0},
            "watermark_portrait": {"position": "bottom-right", "scale_percent": 9.0, "opacity": 0.85, "margin_x_percent": 4.0, "margin_y_percent": 5.0},
        }
        land = select_watermark_profile(1920, 1080, cfg)
        self.assertEqual(land["orientation"], "landscape")
        self.assertEqual(land["scale_percent"], 18.0)

        port = select_watermark_profile(2160, 3840, cfg)
        self.assertEqual(port["orientation"], "portrait")
        self.assertEqual(port["scale_percent"], 9.0)
        self.assertEqual(port["margin_x_percent"], 4.0)
        self.assertEqual(port["margin_y_percent"], 5.0)

        sq = select_watermark_profile(1080, 1080, cfg)
        self.assertEqual(sq["orientation"], "square")
        self.assertEqual(sq["scale_percent"], 18.0)

    def test_shared_watermark_geometry_and_vertical_render(self):
        # Test exact user-reported parameters: X=94.05%, Y=95.93%, Size=25%, Opacity=85%
        g = compute_watermark_geometry(1080, 1920, 200, 100, x_percent=94.05, y_percent=95.93, size_percent=25.0, opacity=0.85)
        self.assertEqual(g["wm_w"], 270)
        self.assertEqual(g["wm_h"], 135)
        self.assertGreaterEqual(g["x"], 0)
        self.assertLessEqual(g["x"] + g["wm_w"], 1080)
        self.assertGreaterEqual(g["y"], 0)
        self.assertLessEqual(g["y"] + g["wm_h"], 1920)

        # Corners and centre
        for xp, yp in ((0.0, 0.0), (100.0, 0.0), (0.0, 100.0), (100.0, 100.0), (50.0, 50.0)):
            gc = compute_watermark_geometry(1080, 1920, 200, 100, x_percent=xp, y_percent=yp, size_percent=25.0)
            self.assertLessEqual(gc["x"] + gc["wm_w"], 1080)
            self.assertLessEqual(gc["y"] + gc["wm_h"], 1920)

        if shutil.which("ffmpeg") and shutil.which("ffprobe"):
            with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
                t = Path(tmp)
                vid = t / "vert.mp4"
                wm = t / "logo.png"
                subprocess.run(
                    ["ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=360x640:d=1.0", "-pix_fmt", "yuv420p", str(vid)],
                    capture_output=True,
                    check=True,
                )
                _create_synthetic_png(wm)
                res = apply_watermark(
                    vid, wm, t / "out", scale_percent=25.0, opacity=0.85, x_percent=94.05, y_percent=95.93, overwrite=True
                )
                self.assertEqual(res["output_meta"]["resolution"], "360x640")


if __name__ == "__main__":
    unittest.main()
