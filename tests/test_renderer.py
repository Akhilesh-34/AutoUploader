import json
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.render_validator import RenderValidationError, validate_preserve_output, validate_trim_output
from core.renderer import RenderEngine, RenderError
from core.scanner import sha256_file
from database.db import JobDatabase


def _make_plan(job_id, filename, editing_required, actions):
    return {
        "job_id": job_id,
        "source_filename": filename,
        "editing_required": editing_required,
        "overall_assessment": "Test plan",
        "preservation_notes": "Preserve core content",
        "detected_issues": [],
        "recommended_actions": actions,
        "rejected_or_avoided_actions": [],
        "target_aspect_ratio": "9:16",
        "estimated_output_duration_seconds": 3.0,
        "confidence_level": "high",
        "decision_model": "qwen3.5:4b",
        "created_at": "2026-12-03T10:00:00Z",
    }


def _create_synthetic_video(path: Path, duration: float = 3.0):
    subprocess.run(
        [
            "ffmpeg", "-y",
            "-f", "lavfi", "-i", f"color=c=red:s=320x240:d={duration}",
            "-f", "lavfi", "-i", f"sine=frequency=440:duration={duration}",
            "-pix_fmt", "yuv420p", "-c:v", "libx264", "-c:a", "aac",
            str(path),
        ],
        capture_output=True,
        check=True,
    )


class TestRenderer(unittest.TestCase):
    def test_validator_checks(self):
        src_meta = {"duration": 10.0, "resolution": "320x240", "has_audio": True}
        with self.assertRaises(RenderValidationError):
            validate_preserve_output(src_meta, src_meta, "aaa", "bbb")
        with self.assertRaises(RenderValidationError):
            validate_trim_output(src_meta, {"duration": 0.0, "resolution": "320x240", "has_audio": True}, 5.0)
        with self.assertRaises(RenderValidationError):
            validate_trim_output(src_meta, {"duration": 5.0, "resolution": "320x240", "has_audio": False}, 5.0)

    def test_preserve_trim_unsupported_collision_and_retry(self):
        if not (shutil.which("ffmpeg") and shutil.which("ffprobe")):
            self.skipTest("ffmpeg/ffprobe not installed")

        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            db = JobDatabase(t / "autouploader.sqlite3")
            src = t / "sample.mp4"
            _create_synthetic_video(src, duration=3.0)
            src_hash = sha256_file(src)

            db.add_video(src, src_hash)
            job_id = db.list_jobs()[0]["id"]
            db.save_analysis_result(job_id, json.dumps({"main_subject": "test"}), "qwen2.5vl:7b")

            engine = RenderEngine(db, {"folders": {"render_tests": str(t / "out")}}, t)

            # 1. Unapproved plan rejected
            plan_preserve = _make_plan(
                job_id,
                src.name,
                False,
                [{
                    "action_id": "a1",
                    "action_type": "PRESERVE_ORIGINAL",
                    "reason": "Good",
                    "start_time_seconds": None,
                    "end_time_seconds": None,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": False,
                }],
            )
            db.save_editing_plan(job_id, json.dumps(plan_preserve), "qwen3.5:4b")
            with self.assertRaises(RenderError):
                engine.render_job(job_id, require_approval=True)

            # 2. Approve and preserve: SHA-256 must match
            db.approve_editing_plan(job_id)
            rep1 = engine.render_job(job_id, require_approval=True)
            self.assertEqual(rep1["source_sha256"], rep1["output_sha256"])
            self.assertEqual(db.get_job(job_id)["render_status"], "RENDERED")
            self.assertEqual(sha256_file(src), src_hash)

            # 3. Existing output collision without overwrite
            with self.assertRaises(RenderError):
                engine.render_job(job_id, require_approval=True, overwrite=False)

            # 4. Unsupported action rejected
            plan_unsup = _make_plan(
                job_id,
                src.name,
                True,
                [{
                    "action_id": "a2",
                    "action_type": "CROP_ASPECT_RATIO",
                    "reason": "Crop",
                    "start_time_seconds": None,
                    "end_time_seconds": None,
                    "parameters": {},
                    "risk_level": "medium",
                    "requires_user_approval": True,
                }],
            )
            db.save_editing_plan(job_id, json.dumps(plan_unsup), "qwen3.5:4b")
            db.approve_editing_plan(job_id)
            with self.assertRaises(RenderError):
                engine.render_job(job_id, overwrite=True)

            # 5. TRIM_START (1.0s -> 3.0s)
            plan_trim = _make_plan(
                job_id,
                src.name,
                True,
                [{
                    "action_id": "a3",
                    "action_type": "TRIM_START",
                    "reason": "Trim intro",
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 1.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }],
            )
            db.save_editing_plan(job_id, json.dumps(plan_trim), "qwen3.5:4b")
            db.approve_editing_plan(job_id)
            rep2 = engine.render_job(job_id, overwrite=True)
            self.assertLess(rep2["output_duration"], rep2["source_duration"])
            self.assertEqual(rep2["output_resolution"], "320x240")
            self.assertEqual(sha256_file(src), src_hash)

            # 6. Empty output / failed render retry
            with patch("core.renderer.run_trim", side_effect=RenderError("simulated failure")):
                with self.assertRaises(RenderError):
                    engine.render_job(job_id, overwrite=True)
            self.assertEqual(db.get_job(job_id)["render_status"], "RENDER_FAILED")


if __name__ == "__main__":
    unittest.main()
