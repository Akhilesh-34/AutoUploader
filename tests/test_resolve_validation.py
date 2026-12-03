import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolve_integration.models import ResolveProjectProfile
from core.resolve_integration.resolve_output_validator import (
    ResolveOutputValidationError,
    validate_resolve_output,
)
from core.resolve_integration.resolve_render_manager import ResolveRenderError, ResolveRenderManager
from core.resolve_integration.resolve_task_manager import ResolveTaskManager
from core.resolve_integration.resolve_validator import build_timeline_validation_report


class TestResolveValidationAndRender(unittest.TestCase):
    def test_timeline_validation_statuses(self):
        ok = build_timeline_validation_report(
            "21.0", "P", "T", "1080x1920", 29.97, 10.0, 1, 1, 0, [], [], 0.0, 10.0, expected_duration=10.0
        )
        self.assertEqual(ok["validation_status"], "PASS")
        self.assertTrue(ok["human_visual_inspection_required"])

        fail = build_timeline_validation_report(
            "21.0", "P", "T", "1080x1920", 29.97, 10.0, 1, 1, 1, [], [], 0.0, 10.0
        )
        self.assertEqual(fail["validation_status"], "FAIL")

    def test_render_overwrite_protection_and_output_validation(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            mgr = ResolveTaskManager(t / "tasks")
            rm = ResolveRenderManager(mgr, t / "renders")
            profile = ResolveProjectProfile()

            existing = t / "renders" / "Job_1_Resolve_Test_Render.mp4"
            existing.write_bytes(b"existing")
            with self.assertRaises(ResolveRenderError):
                rm.queue_test_render(1, profile, overwrite=False)

            task = rm.queue_test_render(2, profile, overwrite=False)
            self.assertEqual(task.operation, "SUBMIT_RENDER")

            with self.assertRaises(ResolveOutputValidationError):
                validate_resolve_output(t / "renders" / "missing.mp4", expected_duration=5.0)

            with patch(
                "core.resolve_integration.resolve_output_validator.probe_media",
                return_value={"resolution": "1080x1920", "duration": 5.0, "has_audio": True},
            ):
                res = validate_resolve_output(existing, expected_duration=5.0)
                self.assertEqual(res["validation_status"], "PASS")


if __name__ == "__main__":
    unittest.main()
