import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.editing_planner import (
    EditingPlanError,
    EditingPlanner,
    validate_editing_plan,
)
from core.ollama_client import OllamaClient, OllamaError
from database.db import JobDatabase


def _sample_plan(editing_required=False, actions=None):
    if actions is None:
        actions = [
            {
                "action_id": "act-1",
                "action_type": "PRESERVE_ORIGINAL",
                "reason": "Video is already well-paced and framed.",
                "start_time_seconds": None,
                "end_time_seconds": None,
                "parameters": {},
                "risk_level": "low",
                "requires_user_approval": False,
            }
        ]
    return {
        "job_id": 1,
        "source_filename": "clip.mp4",
        "editing_required": editing_required,
        "overall_assessment": "Good quality transformation video.",
        "preservation_notes": "Preserve full reveal.",
        "detected_issues": [],
        "recommended_actions": actions,
        "rejected_or_avoided_actions": ["TRIM_SEGMENT"],
        "target_aspect_ratio": "9:16",
        "estimated_output_duration_seconds": 10.0,
        "confidence_level": "high",
        "decision_model": "qwen3.5:4b",
        "created_at": "2026-12-03T10:00:00Z",
    }


class TestEditingPlanValidation(unittest.TestCase):
    def test_valid_preservation_plan(self):
        plan = _sample_plan(editing_required=False)
        validated = validate_editing_plan(plan, video_duration=10.0)
        self.assertFalse(validated["editing_required"])

    def test_missing_required_fields(self):
        plan = _sample_plan()
        del plan["overall_assessment"]
        with self.assertRaises(EditingPlanError):
            validate_editing_plan(plan, video_duration=10.0)

    def test_invalid_action_type(self):
        plan = _sample_plan(
            editing_required=True,
            actions=[
                {
                    "action_id": "a1",
                    "action_type": "DELETE_EVERYTHING",
                    "reason": "bad",
                    "start_time_seconds": None,
                    "end_time_seconds": None,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }
            ],
        )
        with self.assertRaises(EditingPlanError):
            validate_editing_plan(plan, video_duration=10.0)

    def test_invalid_timestamps_and_out_of_bounds(self):
        # start >= end
        plan1 = _sample_plan(
            editing_required=True,
            actions=[
                {
                    "action_id": "a1",
                    "action_type": "TRIM_START",
                    "reason": "trim",
                    "start_time_seconds": 5.0,
                    "end_time_seconds": 3.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }
            ],
        )
        with self.assertRaises(EditingPlanError):
            validate_editing_plan(plan1, video_duration=10.0)

        # end > video_duration
        plan2 = _sample_plan(
            editing_required=True,
            actions=[
                {
                    "action_id": "a1",
                    "action_type": "TRIM_END",
                    "reason": "trim",
                    "start_time_seconds": 8.0,
                    "end_time_seconds": 15.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }
            ],
        )
        with self.assertRaises(EditingPlanError):
            validate_editing_plan(plan2, video_duration=10.0)

    def test_invalid_numeric_parameters(self):
        plan = _sample_plan(
            editing_required=True,
            actions=[
                {
                    "action_id": "a1",
                    "action_type": "BRIGHTNESS_ADJUST",
                    "reason": "too dark",
                    "start_time_seconds": None,
                    "end_time_seconds": None,
                    "parameters": {"brightness": 2.5},
                    "risk_level": "medium",
                    "requires_user_approval": True,
                }
            ],
        )
        with self.assertRaises(EditingPlanError):
            validate_editing_plan(plan, video_duration=10.0)


class TestEditingPlannerAndPersistence(unittest.TestCase):
    def _setup_completed_job(self, tmp_dir: Path):
        db = JobDatabase(tmp_dir / "autouploader.sqlite3")
        vid = tmp_dir / "clip.mp4"
        vid.write_bytes(b"video")
        db.add_video(vid, "hash_clip")
        job_id = db.list_jobs()[0]["id"]
        db.update_video_metadata(job_id, duration=10.0, resolution="1080x1920", fps=30.0, frame_count=3)
        db.save_analysis_result(job_id, json.dumps({"main_subject": "wood carving"}), "qwen2.5vl:7b")
        return db, job_id

    def test_plan_persistence_retry_and_phase2_preservation(self):
        with tempfile.TemporaryDirectory(ignore_cleanup_errors=True) as tmp:
            t = Path(tmp)
            db, job_id = self._setup_completed_job(t)
            client = MagicMock(spec=OllamaClient)
            cfg = {"ollama": {"decision_model": "qwen3.5:4b", "request_timeout_seconds": 180}}
            planner = EditingPlanner(db, client, cfg)

            # 1. Ollama failure marks PLAN_FAILED and preserves Phase 2 analysis
            client.chat.side_effect = OllamaError("connection refused")
            with self.assertRaises(EditingPlanError):
                planner.generate_plan(job_id)
            failed = db.get_job(job_id)
            self.assertEqual(failed["editing_plan_status"], "PLAN_FAILED")
            self.assertEqual(failed["analysis_status"], "ANALYSIS_COMPLETED")
            self.assertIn("wood carving", failed["analysis_json"])

            # 2. Retry succeeds and persists across DB reconnect
            client.chat.side_effect = [json.dumps(_sample_plan(editing_required=False))]
            planner.generate_plan(job_id)
            self.assertEqual(client.chat.call_args.kwargs.get("think"), False)
            self.assertEqual(client.chat.call_args.kwargs.get("response_format"), "json")
            self.assertEqual(client.chat.call_args.kwargs.get("options"), {"num_ctx": 8192})
            db2 = JobDatabase(t / "autouploader.sqlite3")
            reloaded = db2.get_job(job_id)
            self.assertEqual(reloaded["editing_plan_status"], "PLAN_READY")
            self.assertIsNotNone(reloaded["editing_plan_json"])
            self.assertEqual(reloaded["analysis_status"], "ANALYSIS_COMPLETED")

            # 3. Invalid JSON followed by successful repair
            client.chat.side_effect = [
                "{bad json",
                json.dumps(_sample_plan(editing_required=False)),
            ]
            rep = planner.generate_plan(job_id)
            self.assertFalse(rep["editing_required"])
            self.assertEqual(db.get_job(job_id)["editing_plan_status"], "PLAN_READY")

            # 4. Invalid JSON followed by failed repair -> PLAN_FAILED, no PLAN_READY
            client.chat.side_effect = ["{bad1", "{bad2"]
            with self.assertRaises(EditingPlanError):
                planner.generate_plan(job_id)
            failed_rep = db.get_job(job_id)
            self.assertEqual(failed_rep["editing_plan_status"], "PLAN_FAILED")
            self.assertIsNone(failed_rep["editing_plan_json"])

    def test_ollama_think_false_and_empty_content_with_thinking(self):
        from unittest.mock import patch

        client = OllamaClient("http://localhost:11434", timeout=30)
        captured_payloads = []

        def fake_request(method, endpoint, payload=None, timeout=None):
            captured_payloads.append(payload)
            return {
                "done_reason": "length",
                "prompt_eval_count": 100,
                "eval_count": 50,
                "message": {"content": "", "thinking": "long internal reasoning"},
            }

        with patch.object(client, "_request", side_effect=fake_request):
            with self.assertRaises(OllamaError) as ctx:
                client.chat("qwen3.5:4b", "hello", think=False)

        self.assertEqual(captured_payloads[0]["think"], False)
        self.assertIn("thinking_len=23", str(ctx.exception))
        self.assertIn("done_reason=length", str(ctx.exception))


if __name__ == "__main__":
    unittest.main()
