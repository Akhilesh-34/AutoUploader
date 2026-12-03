import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from core.resolve_integration.resolve_task_manager import ResolveTaskError, ResolveTaskManager
from resolve_scripts.AutoUploaderBridge import process_pending_tasks, resolve_autouploader_root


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

    def test_root_resolution_and_missing_root(self):
        with tempfile.TemporaryDirectory() as tmp:
            bad = Path(tmp) / "not_autouploader"
            bad.mkdir()
            with self.assertRaises(FileNotFoundError):
                resolve_autouploader_root(configured_root=bad)
            resolved = resolve_autouploader_root(configured_root=ROOT)
            self.assertEqual(resolved, ROOT.resolve())

    def test_project_protection_failed_settings_and_render_safety(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            mgr = ResolveTaskManager(t)
            pm = MagicMock()
            pm.GetProjectListInCurrentFolder.return_value = ["ExistingProj"]
            res = MagicMock()
            res.GetVersionString.return_value = "21.0.0"
            res.GetProjectManager.return_value = pm

            # 1. Existing project protection
            t1 = mgr.create_task("CONFIGURE_PROJECT", {"project_name": "ExistingProj"})
            process_pending_tasks(t, resolve=res)
            r1 = mgr.read_response(t1.task_id)
            self.assertFalse(r1.success)
            self.assertIn("already exists", r1.error)

            # 2. Failed SetSetting
            proj = MagicMock()
            proj.SetSetting.return_value = False
            pm.CreateProject.return_value = proj
            t2 = mgr.create_task("CONFIGURE_PROJECT", {"project_name": "NewProj", "confirm_create": True})
            process_pending_tasks(t, resolve=res)
            r2 = mgr.read_response(t2.task_id)
            self.assertFalse(r2.success)
            self.assertIn("SetSetting", r2.error)

            # 3. Output overwrite protection
            pm.GetCurrentProject.return_value = proj
            out_file = t / "existing.mp4"
            out_file.write_bytes(b"mp4")
            t3 = mgr.create_task("SUBMIT_RENDER", {"target_file": str(out_file)})
            process_pending_tasks(t, resolve=res)
            r3 = mgr.read_response(t3.task_id)
            self.assertFalse(r3.success)
            self.assertIn("overwrite", r3.error.lower())

            # 4. Render status completion
            proj.IsRenderingInProgress.return_value = False
            proj.GetRenderJobStatus.return_value = {"JobStatus": "Complete"}
            t4 = mgr.create_task("GET_RENDER_STATUS", {"render_job_id": "j1", "target_file": str(out_file)})
            process_pending_tasks(t, resolve=res)
            r4 = mgr.read_response(t4.task_id)
            self.assertTrue(r4.success)
            self.assertTrue(r4.result["completed"])


if __name__ == "__main__":
    unittest.main()
