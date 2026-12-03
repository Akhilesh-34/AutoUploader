import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolve_integration.resolve_task_manager import ResolveTaskError, ResolveTaskManager
from resolve_scripts.AutoUploaderBridge import process_pending_tasks


class TestResolveTasks(unittest.TestCase):
    def test_task_creation_and_unsupported_operation(self):
        with tempfile.TemporaryDirectory() as tmp:
            mgr = ResolveTaskManager(Path(tmp))
            with self.assertRaises(ResolveTaskError):
                mgr.create_task("ARBITRARY_EXEC")

            task = mgr.create_task("DIAGNOSE_CAPABILITIES")
            self.assertIsNone(mgr.read_response(task.task_id))
            mgr.write_response(task.task_id, True, result={"ok": True}, resolve_version="21.0")
            resp = mgr.read_response(task.task_id)
            self.assertTrue(resp.success)
            self.assertEqual(resp.resolve_version, "21.0")

    def test_bridge_processes_pending_task_with_mock_resolve(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            mgr = ResolveTaskManager(t)
            task = mgr.create_task("DIAGNOSE_CAPABILITIES")
            mock_resolve = MagicMock()
            mock_resolve.GetProductName.return_value = "DaVinci Resolve"
            mock_resolve.GetVersionString.return_value = "21.0.0"

            count = process_pending_tasks(t, resolve=mock_resolve)
            self.assertEqual(count, 1)
            resp = mgr.read_response(task.task_id)
            self.assertTrue(resp.success)
            self.assertEqual(resp.result["version"], "21.0.0")


if __name__ == "__main__":
    unittest.main()
