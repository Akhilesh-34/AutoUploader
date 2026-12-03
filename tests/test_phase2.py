import json
import shutil
import sqlite3
import subprocess
import sys
import tempfile
import unittest
import urllib.error
from pathlib import Path
from unittest.mock import MagicMock, patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.frame_extractor import (
    FrameExtractionError,
    calculate_timestamps,
    extract_frames,
    inspect_video,
)
from core.ollama_client import OllamaClient, OllamaError
from core.video_analyzer import VideoAnalysisError, VideoAnalyzer
from database.db import JobDatabase


class TestOllamaClient(unittest.TestCase):
    def setUp(self):
        self.client = OllamaClient("http://localhost:11434", timeout=5)

    @patch("urllib.request.urlopen", side_effect=urllib.error.URLError("Connection refused"))
    def test_server_unavailable(self, _mock):
        res = self.client.check_connection()
        self.assertFalse(res["connected"])
        self.assertIn("Connection refused", res["error"])

    @patch("urllib.request.urlopen")
    def test_successful_connection(self, mock_open):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"version": "0.5.1"}).encode("utf-8")
        resp.__enter__.return_value = resp
        mock_open.return_value = resp

        res = self.client.check_connection()
        self.assertTrue(res["connected"])
        self.assertEqual(res["version"], "0.5.1")

    @patch("urllib.request.urlopen")
    def test_empty_model_list(self, mock_open):
        resp = MagicMock()
        resp.read.return_value = json.dumps({"models": []}).encode("utf-8")
        resp.__enter__.return_value = resp
        mock_open.return_value = resp

        models = self.client.list_models()
        self.assertEqual(models, [])

    @patch.object(OllamaClient, "list_models", return_value=[{"name": "qwen2.5:7b"}])
    def test_configured_model_missing(self, _mock):
        res = self.client.verify_configured_models("llava", "qwen2.5:7b", "missing-model")
        self.assertFalse(res["analysis_model"]["available"])
        self.assertTrue(res["metadata_model"]["available"])
        self.assertFalse(res["decision_model"]["available"])

    @patch("urllib.request.urlopen")
    def test_invalid_model_response(self, mock_open):
        resp = MagicMock()
        resp.read.return_value = b"not-json"
        resp.__enter__.return_value = resp
        mock_open.return_value = resp

        with self.assertRaises(OllamaError):
            self.client.list_models()

    @patch("urllib.request.urlopen", side_effect=TimeoutError("timed out"))
    def test_request_timeout(self, _mock):
        with self.assertRaises(OllamaError):
            self.client.list_models()


class TestFrameExtraction(unittest.TestCase):
    def test_timestamp_calculation_limits_and_dedup(self):
        ts_short = calculate_timestamps(0.8, interval_seconds=5, max_frames=20)
        self.assertEqual(ts_short, [0.0])

        ts_long = calculate_timestamps(120.0, interval_seconds=2.0, max_frames=10)
        self.assertLessEqual(len(ts_long), 10)
        self.assertEqual(ts_long[0], 0.0)
        self.assertEqual(len(ts_long), len(set(ts_long)))

    @patch("shutil.which", return_value=None)
    def test_missing_ffprobe_and_ffmpeg(self, _mock):
        with tempfile.TemporaryDirectory() as tmp:
            dummy = Path(tmp) / "video.mp4"
            dummy.write_bytes(b"00")
            with self.assertRaises(FrameExtractionError):
                inspect_video(dummy)
            with self.assertRaises(FrameExtractionError):
                extract_frames(dummy, Path(tmp) / "out")

    def test_valid_short_no_audio_and_invalid_video(self):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            valid_vid = t / "test_no_audio.mp4"
            subprocess.run(
                [
                    "ffmpeg", "-y", "-f", "lavfi", "-i", "color=c=blue:s=320x240:d=1.5",
                    "-pix_fmt", "yuv420p", str(valid_vid),
                ],
                capture_output=True,
                check=True,
            )
            meta = inspect_video(valid_vid)
            self.assertFalse(meta["has_audio"])
            self.assertEqual(meta["resolution"], "320x240")

            _, frames, _ = extract_frames(valid_vid, t / "frames", interval_seconds=1.0, max_frames=5, max_dimension=256)
            self.assertGreaterEqual(len(frames), 1)
            self.assertLessEqual(len(frames), 5)

            invalid_vid = t / "corrupt.mp4"
            invalid_vid.write_bytes(b"not a real video")
            with self.assertRaises(FrameExtractionError):
                inspect_video(invalid_vid)


class TestDatabaseAndAnalyzer(unittest.TestCase):
    def test_migration_and_duplicate_prevention(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            legacy_db = t / "autotransform.sqlite3"
            con = sqlite3.connect(legacy_db)
            con.execute("""
                CREATE TABLE jobs (
                    id INTEGER PRIMARY KEY AUTOINCREMENT,
                    source_path TEXT NOT NULL,
                    filename TEXT NOT NULL,
                    content_hash TEXT UNIQUE,
                    status TEXT NOT NULL DEFAULT 'queued',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    final_path TEXT,
                    youtube_video_id TEXT,
                    youtube_url TEXT,
                    upload_verified INTEGER NOT NULL DEFAULT 0,
                    raw_deleted INTEGER NOT NULL DEFAULT 0,
                    final_deleted INTEGER NOT NULL DEFAULT 0,
                    notes TEXT
                )
            """)
            con.execute(
                "INSERT INTO jobs (source_path, filename, content_hash, status, created_at, updated_at) "
                "VALUES ('a.mp4', 'a.mp4', 'hash123', 'queued', '2026-01-01', '2026-01-01')"
            )
            con.commit()
            con.close()

            db = JobDatabase(t / "autouploader.sqlite3")
            jobs = db.list_jobs()
            self.assertEqual(len(jobs), 1)
            self.assertEqual(jobs[0]["content_hash"], "hash123")
            self.assertFalse(db.add_video(Path("b.mp4"), "hash123"))

    @patch("core.video_analyzer.extract_frames")
    def test_analyzer_valid_repair_and_retry(self, mock_extract):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            frame = t / "f1.jpg"
            frame.write_bytes(b"jpg")
            mock_extract.return_value = (
                {"duration": 5.0, "resolution": "1080x1920", "fps": 30.0},
                [frame],
                [0.0],
            )
            db = JobDatabase(t / "autouploader.sqlite3")
            vid = t / "v.mp4"
            vid.write_bytes(b"v")
            db.add_video(vid, "h1")
            job_id = db.list_jobs()[0]["id"]

            client = MagicMock(spec=OllamaClient)
            client.verify_vision_capability.return_value = {"vision_supported": True, "reason": "ok"}
            valid_payload = {
                "main_subject": "cat",
                "video_category": "pets",
                "scene_description": "A cat sitting.",
                "visual_transformation_or_action": "none",
                "important_objects": ["cat"],
                "background_and_environment": "living room",
                "dominant_colours": ["orange"],
                "visual_style": "handheld",
                "beginning_to_ending_progression": "static",
                "most_interesting_visual_moment": "0.00s",
                "suggested_youtube_shorts_content_angle": "cute pet",
                "potential_content_quality_issues": "none",
                "confidence_level": "high",
            }
            # First call invalid JSON, second call (repair) valid JSON
            client.chat_with_images.side_effect = [
                "Here is the JSON: {invalid",
                json.dumps(valid_payload),
            ]
            analyzer = VideoAnalyzer(db, client, {"folders": {"processing": str(t / "proc")}}, t)
            report = analyzer.analyze_job(job_id)
            self.assertEqual(report["main_subject"], "cat")
            saved = db.get_job(job_id)
            self.assertEqual(saved["analysis_status"], "ANALYSIS_COMPLETED")

            # Text-only model rejection
            client.verify_vision_capability.return_value = {
                "vision_supported": False,
                "reason": "does not support multimodal",
            }
            with self.assertRaises(VideoAnalysisError):
                analyzer.analyze_job(job_id)
            self.assertEqual(db.get_job(job_id)["analysis_status"], "ANALYSIS_FAILED")

            # Simulate model unavailable failure on retry: stale JSON and raw response must be cleared
            client.verify_vision_capability.return_value = {"vision_supported": True, "reason": "ok"}
            client.chat_with_images.side_effect = OllamaError("model unavailable")
            with self.assertRaises(VideoAnalysisError):
                analyzer.analyze_job(job_id)
            failed_job = db.get_job(job_id)
            self.assertEqual(failed_job["analysis_status"], "ANALYSIS_FAILED")
            self.assertIsNone(failed_job["analysis_json"])
            self.assertIsNone(failed_job["analysis_raw_response"])

            # Successful retry saves fresh JSON with all 13 fields and persists across DB reconnect
            fresh_payload = dict(valid_payload)
            fresh_payload["main_subject"] = "dog"
            client.chat_with_images.side_effect = [json.dumps(fresh_payload)]
            analyzer.analyze_job(job_id)
            db_reopened = JobDatabase(t / "autouploader.sqlite3")
            reloaded = db_reopened.get_job(job_id)
            self.assertEqual(reloaded["analysis_status"], "ANALYSIS_COMPLETED")
            parsed_reloaded = json.loads(reloaded["analysis_json"])
            self.assertEqual(parsed_reloaded["main_subject"], "dog")
            self.assertEqual(len(parsed_reloaded), 13)

    def test_model_defaults(self):
        from app.dashboard import DEFAULT_CONFIG
        ollama_defaults = DEFAULT_CONFIG["ollama"]
        self.assertEqual(ollama_defaults["analysis_model"], "qwen2.5vl:7b")
        self.assertEqual(ollama_defaults["metadata_model"], "qwen3.5:4b")
        self.assertEqual(ollama_defaults["decision_model"], "qwen3.5:4b")
        self.assertEqual(ollama_defaults["request_timeout_seconds"], 180)


if __name__ == "__main__":
    unittest.main()
