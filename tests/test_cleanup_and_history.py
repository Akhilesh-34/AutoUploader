import os
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.cleanup_manager import CleanupError, move_to_recycle_bin, safe_cleanup_job
from database.db import JobDatabase


class TestCleanupAndHistory(unittest.TestCase):
    def _setup_job(self, t: Path):
        raw_dir = t / "input"
        final_dir = t / "final"
        raw_dir.mkdir()
        final_dir.mkdir()
        raw = raw_dir / "raw.mp4"
        fin = final_dir / "raw_watermarked.mp4"
        thumb = t / "thumb.jpg"
        raw.write_bytes(b"raw")
        fin.write_bytes(b"fin")
        thumb.write_bytes(b"jpg")

        db = JobDatabase(t / "autouploader.sqlite3")
        db.add_scanned_video(raw, "sha_123", 10.0, "1080x1920", 3, str(thumb))
        jid = db.list_jobs()[0]["id"]
        db.update_watermark_result(jid, str(fin), "PROCESSED")
        return db, jid, raw_dir, final_dir, raw, fin, thumb

    def test_failed_and_uncertain_upload_retain_files(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db, jid, raw_dir, final_dir, raw, fin, _ = self._setup_job(Path(tmp))
            db.record_upload_result(jid, "FAILED", verified=False)
            with self.assertRaises(CleanupError):
                safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=True)
            self.assertTrue(raw.is_file())
            self.assertTrue(fin.is_file())

    def test_scheduled_upload_cleanup_and_duplicate_prevention(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db, jid, raw_dir, final_dir, raw, fin, thumb = self._setup_job(Path(tmp))
            db.record_upload_result(
                jid,
                "SCHEDULED",
                video_id="yt_sched_1",
                url="https://youtube.com/watch?v=yt_sched_1",
                scheduled_publish_time="2026-12-10T10:00:00Z",
                verified=True,
            )
            with patch("core.cleanup_manager.move_to_recycle_bin") as mock_rec:
                res = safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=True)
                self.assertEqual(res["cleanup_status"], "COMPLETED")
                self.assertEqual(mock_rec.call_count, 2)
            self.assertFalse(thumb.is_file())
            # Duplicate prevention still works
            self.assertFalse(db.add_scanned_video(raw, "sha_123", 10.0, "1080x1920", 3))

    def test_partial_cleanup_recovery_and_local_history_delete(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            db, jid, raw_dir, final_dir, _raw, _fin, _ = self._setup_job(Path(tmp))
            db.record_upload_result(
                jid, "UPLOADED", video_id="yt_1", url="https://youtube.com/watch?v=yt_1", verified=True
            )
            with patch("core.cleanup_manager.move_to_recycle_bin", side_effect=[None, RuntimeError("locked")]):
                with self.assertRaises(CleanupError):
                    safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=True)
            self.assertEqual(db.get_job(jid)["cleanup_status"], "PARTIAL_CLEANUP")

            with patch("core.cleanup_manager.move_to_recycle_bin"):
                res = safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=True)
                self.assertEqual(res["cleanup_status"], "COMPLETED")

            self.assertTrue(db.delete_job(jid))
            self.assertIsNone(db.get_job(jid))

    def test_declined_or_disabled_cleanup_and_missing_or_outside_files(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            db, jid, raw_dir, final_dir, raw, fin, _ = self._setup_job(t)
            db.record_upload_result(
                jid, "UPLOADED", video_id="yt_2", url="https://youtube.com/watch?v=yt_2", verified=True
            )

            # Declined confirmation -> SKIPPED, files remain, upload stays UPLOADED
            res_declined = safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=False)
            self.assertEqual(res_declined["cleanup_status"], "SKIPPED")
            self.assertTrue(raw.is_file() and fin.is_file())
            self.assertEqual(db.get_job(jid)["upload_status"], "UPLOADED")

            # Disabled -> SKIPPED
            res_disabled = safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=False, confirmation_granted=True)
            self.assertEqual(res_disabled["cleanup_status"], "SKIPPED")

            # Missing files -> FAILED
            raw.unlink()
            fin.unlink()
            with self.assertRaises(CleanupError):
                safe_cleanup_job(db, jid, raw_dir, final_dir, enabled=True, confirmation_granted=True)
            self.assertEqual(db.get_job(jid)["cleanup_status"], "FAILED")

            # Outside configured folder -> CleanupError
            outside = t / "outside.mp4"
            outside.write_bytes(b"out")
            db.add_scanned_video(outside, "sha_out", 5.0, "1080x1920", 3)
            jid2 = db.list_jobs()[0]["id"]
            db.record_upload_result(jid2, "UPLOADED", video_id="yt_3", url="https://youtube.com/watch?v=yt_3", verified=True)
            with self.assertRaises(CleanupError):
                safe_cleanup_job(db, jid2, raw_dir, final_dir, enabled=True, confirmation_granted=True)
            self.assertTrue(outside.is_file())

            # PowerShell unavailable and nonzero exit code
            with patch("subprocess.run", side_effect=FileNotFoundError("no powershell")):
                with self.assertRaises(CleanupError):
                    move_to_recycle_bin(outside)
            with patch("subprocess.run") as mock_run:
                mock_run.return_value.returncode = 1
                mock_run.return_value.stderr = "Access denied"
                with self.assertRaises(CleanupError):
                    move_to_recycle_bin(outside)

    @unittest.skipUnless(os.environ.get("RUN_REAL_RECYCLE_TEST") == "1", "Opt-in real Windows Recycle Bin test")
    def test_real_windows_recycle_bin_with_special_chars(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "test 'quote' & unicode_α.mp4"
            p.write_bytes(b"temp")
            move_to_recycle_bin(p)
            self.assertFalse(p.exists())


if __name__ == "__main__":
    unittest.main()
