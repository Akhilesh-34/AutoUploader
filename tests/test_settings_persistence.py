import copy
import json
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PyQt6.QtWidgets import QApplication, QMessageBox

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.dashboard import DEFAULT_CONFIG, Dashboard, load_config, save_config


class TestSettingsPersistence(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_save_and_reload_all_sections(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg = copy.deepcopy(DEFAULT_CONFIG)
            cfg["folders"]["raw"] = "D:/Videos/Raw"
            cfg["folders"]["recursive_scan"] = True
            cfg["ollama"]["analysis_model"] = "qwen2.5vl:7b"
            cfg["video"]["target_aspect_ratio"] = "1:1"
            cfg["music"]["default_music_volume"] = 0.25
            cfg["youtube"]["visibility"] = "unlisted"
            cfg["cleanup"]["require_confirmation"] = False

            save_config(cfg, config_path=cfg_path)
            reloaded = load_config(config_path=cfg_path)
            self.assertEqual(reloaded["folders"]["raw"], "D:/Videos/Raw")
            self.assertTrue(reloaded["folders"]["recursive_scan"])
            self.assertEqual(reloaded["ollama"]["analysis_model"], "qwen2.5vl:7b")
            self.assertEqual(reloaded["video"]["target_aspect_ratio"], "1:1")
            self.assertEqual(reloaded["music"]["default_music_volume"], 0.25)
            self.assertEqual(reloaded["youtube"]["visibility"], "unlisted")
            self.assertFalse(reloaded["cleanup"]["require_confirmation"])

    def test_invalid_json_falls_back_to_defaults(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            cfg_path.write_text("{corrupt json", encoding="utf-8")
            loaded = load_config(config_path=cfg_path)
            self.assertEqual(loaded["ollama"]["analysis_model"], DEFAULT_CONFIG["ollama"]["analysis_model"])

    def test_write_failure_preserves_existing_file_and_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            original = copy.deepcopy(DEFAULT_CONFIG)
            save_config(original, config_path=cfg_path)

            modified = copy.deepcopy(original)
            modified["ollama"]["analysis_model"] = "broken-model"

            with patch("os.replace", side_effect=PermissionError("Access denied")):
                with self.assertRaises(PermissionError):
                    save_config(modified, config_path=cfg_path)

            on_disk = load_config(config_path=cfg_path)
            self.assertEqual(on_disk["ollama"]["analysis_model"], original["ollama"]["analysis_model"])

    def test_dashboard_reopen_preserves_saved_settings(self):
        with tempfile.TemporaryDirectory() as tmp:
            cfg_path = Path(tmp) / "config.json"
            save_config(copy.deepcopy(DEFAULT_CONFIG), config_path=cfg_path)

            with patch("app.dashboard.CONFIG_PATH", cfg_path), \
                 patch.object(QMessageBox, "information"), \
                 patch.object(QMessageBox, "critical"):
                w1 = Dashboard()
                w1.folder_edits["raw"].setText("D:/Test/Raw")
                w1.save_folder_settings()
                w1.analysis_model.setText("llava:13b")
                w1.ollama_timeout.setValue(600)
                w1.save_ai_settings()
                self.assertEqual(w1._ollama_client().timeout, 600)
                w1.close()

                w2 = Dashboard()
                self.assertEqual(w2.folder_edits["raw"].text(), "D:/Test/Raw")
                self.assertEqual(w2.analysis_model.text(), "llava:13b")
                self.assertEqual(w2.ollama_timeout.value(), 600)
                self.assertEqual(w2._ollama_client().timeout, 600)
                w2.close()


if __name__ == "__main__":
    unittest.main()
