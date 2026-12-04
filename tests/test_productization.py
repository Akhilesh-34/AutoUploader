import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path

from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.dashboard import DEFAULT_CONFIG, Dashboard
from app.first_launch_ui import FirstLaunchDialog
from core.youtube_client import YouTubeClient, YouTubeUploadError


class TestProductization(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_oauth_credential_import_replace_and_remove(self):
        with tempfile.TemporaryDirectory() as tmp:
            t = Path(tmp)
            dest = t / "creds" / "client_secrets.json"
            bad = t / "bad.json"
            bad.write_text("{invalid", encoding="utf-8")
            with self.assertRaises(YouTubeUploadError):
                YouTubeClient.import_client_secrets(bad, dest)

            good = t / "client_secrets.json"
            good.write_text(
                json.dumps({"installed": {"client_id": "cid", "client_secret": "csec"}}),
                encoding="utf-8",
            )
            name = YouTubeClient.import_client_secrets(good, dest)
            self.assertEqual(name, "client_secrets.json")
            self.assertTrue(dest.is_file())
            self.assertTrue(YouTubeClient.remove_client_secrets(dest))
            self.assertFalse(dest.is_file())

    def test_watermark_editor_profiles_and_presets(self):
        w = Dashboard()
        ed = w.watermark_editor_tab
        ed.profile_combo.setCurrentIndex(0)  # Portrait
        ed.preset_combo.setCurrentText("Center")
        self.assertEqual(ed.x_spin.value(), 50.0)
        self.assertEqual(ed.y_spin.value(), 50.0)

        ed.profile_combo.setCurrentIndex(1)  # Landscape
        self.assertNotEqual(ed.size_spin.value(), 9.0)
        ed._reset_profile()
        self.assertEqual(ed.size_spin.value(), 18.0)

        for rw, rh in ((1280, 720), (1366, 768), (1920, 1080)):
            w.resize(rw, rh)
            self.assertGreaterEqual(w.width(), 980)
        w.close()

    def test_first_launch_dialog(self):
        cfg = copy.deepcopy(DEFAULT_CONFIG)
        dlg = FirstLaunchDialog(cfg)
        dlg.raw_edit.setText("D:/Raw")
        updated = dlg.apply_to_config(cfg)
        self.assertEqual(updated["folders"]["raw"], "D:/Raw")
        self.assertTrue(updated["first_launch_completed"])


if __name__ == "__main__":
    unittest.main()
