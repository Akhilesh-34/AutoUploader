import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolve_integration.otio_exporter import OTIOExportError, export_otio_timeline
from core.resolve_integration.resolve_detector import detect_resolve


def _make_job(job_id, src_path, editing_required, actions, duration=10.0, fps=30.0):
    plan = {
        "job_id": job_id,
        "source_filename": src_path.name,
        "editing_required": editing_required,
        "overall_assessment": "OK",
        "preservation_notes": "Preserve",
        "detected_issues": [],
        "recommended_actions": actions,
        "rejected_or_avoided_actions": [],
        "target_aspect_ratio": "9:16",
        "estimated_output_duration_seconds": duration,
        "confidence_level": "high",
        "decision_model": "qwen3.5:4b",
        "created_at": "2026-12-03T10:00:00Z",
    }
    return {
        "id": job_id,
        "source_path": str(src_path),
        "filename": src_path.name,
        "video_duration": duration,
        "frame_rate": fps,
        "resolution": "1080x1920",
        "editing_plan_json": json.dumps(plan),
    }


class TestResolveIntegration(unittest.TestCase):
    def test_preserve_trim_start_and_trim_end_exports(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            src = t / "clip.mp4"
            src.write_bytes(b"dummy")
            out_dir = t / "resolve_projects"

            # 1. Preserve
            job_p = _make_job(
                1,
                src,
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
            res_p = export_otio_timeline(job_p, out_dir)
            otio_p = json.loads(Path(res_p["otio_path"]).read_text(encoding="utf-8"))
            self.assertEqual(otio_p["metadata"]["autouploader"]["target_aspect_ratio"], "9:16")
            self.assertEqual(otio_p["metadata"]["autouploader"]["frame_rate"], 30.0)
            clip_p = otio_p["tracks"]["children"][0]["children"][0]
            self.assertEqual(clip_p["media_reference"]["target_url"], src.resolve().as_uri())
            self.assertTrue(Path(res_p["manifest_path"]).is_file())
            self.assertTrue(Path(res_p["readme_path"]).is_file())

            # 2. Collision without overwrite
            with self.assertRaises(OTIOExportError):
                export_otio_timeline(job_p, out_dir, overwrite=False)

            # 3. TRIM_START (2.0s -> 10.0s)
            job_s = _make_job(
                2,
                src,
                True,
                [{
                    "action_id": "a2",
                    "action_type": "TRIM_START",
                    "reason": "Trim intro",
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 2.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }],
            )
            res_s = export_otio_timeline(job_s, out_dir)
            self.assertEqual(res_s["manifest"]["in_seconds"], 2.0)
            self.assertEqual(res_s["manifest"]["out_seconds"], 10.0)

            # 4. TRIM_END (0.0s -> 7.5s)
            job_e = _make_job(
                3,
                src,
                True,
                [{
                    "action_id": "a3",
                    "action_type": "TRIM_END",
                    "reason": "Trim outro",
                    "start_time_seconds": 7.5,
                    "end_time_seconds": 10.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }],
            )
            res_e = export_otio_timeline(job_e, out_dir)
            self.assertEqual(res_e["manifest"]["in_seconds"], 0.0)
            self.assertEqual(res_e["manifest"]["out_seconds"], 7.5)

    def test_rejections_and_missing_source(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            missing = t / "missing.mp4"
            job_m = _make_job(1, missing, False, [])
            with self.assertRaises(OTIOExportError):
                export_otio_timeline(job_m, t / "out")

            src = t / "clip.mp4"
            src.write_bytes(b"dummy")
            job_u = _make_job(
                2,
                src,
                True,
                [{
                    "action_id": "a1",
                    "action_type": "CROP_ASPECT_RATIO",
                    "reason": "Crop",
                    "start_time_seconds": None,
                    "end_time_seconds": None,
                    "parameters": {},
                    "risk_level": "medium",
                    "requires_user_approval": True,
                }],
            )
            with self.assertRaises(OTIOExportError):
                export_otio_timeline(job_u, t / "out")

            job_bad_ts = _make_job(
                3,
                src,
                True,
                [{
                    "action_id": "a1",
                    "action_type": "TRIM_START",
                    "reason": "Bad",
                    "start_time_seconds": 0.0,
                    "end_time_seconds": 25.0,
                    "parameters": {},
                    "risk_level": "low",
                    "requires_user_approval": True,
                }],
                duration=10.0,
            )
            with self.assertRaises(OTIOExportError):
                export_otio_timeline(job_bad_ts, t / "out")

    @patch("core.resolve_integration.resolve_detector._read_registry_info", return_value={"version": None, "edition": None, "install_location": None})
    @patch("core.resolve_integration.resolve_detector.DEFAULT_RESOLVE_PATHS", [])
    def test_resolve_not_installed(self, _mock_reg):
        info = detect_resolve()
        self.assertFalse(info["installed"])
        self.assertFalse(info["scripting_assumed"])


if __name__ == "__main__":
    unittest.main()
