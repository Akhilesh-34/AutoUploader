import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.cleanup_manager import CleanupError, safe_cleanup_job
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


if __name__ == "__main__":
    unittest.main()
