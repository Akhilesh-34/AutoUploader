import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolve_integration.resolve_api_compatibility import (
    inspect_resolve_object,
    load_capabilities_report,
    save_capabilities_report,
)


class TestResolveAPICompatibility(unittest.TestCase):
    def test_resolve_unavailable(self):
        rep = inspect_resolve_object(None)
        self.assertFalse(rep["resolve_available"])
        self.assertEqual(rep["capabilities"]["project_manager"], "UNSUPPORTED")

    def test_mocked_resolve_and_report_persistence(self):
        pm = MagicMock()
        proj = MagicMock()
        mp = MagicMock()
        tl = MagicMock()
        pm.GetCurrentProject.return_value = proj
        proj.GetMediaPool.return_value = mp
        proj.GetCurrentTimeline.return_value = tl

        res = MagicMock()
        res.GetProductName.return_value = "DaVinci Resolve"
        res.GetVersionString.return_value = "21.0.0"
        res.GetProjectManager.return_value = pm

        rep = inspect_resolve_object(res)
        self.assertTrue(rep["resolve_available"])
        self.assertEqual(rep["capabilities"]["timeline_import"], "SUPPORTED")

        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "resolve_capabilities.json"
            save_capabilities_report(rep, p)
            loaded = load_capabilities_report(p)
            self.assertEqual(loaded["version"], "21.0.0")


if __name__ == "__main__":
    unittest.main()
