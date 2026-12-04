import sys
import unittest
from pathlib import Path

from PyQt6.QtCore import Qt
from PyQt6.QtWidgets import QApplication

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from app.dashboard import Dashboard


class TestVideosTabRedesign(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication(sys.argv)

    def test_three_stage_navigation_and_metadata_persistence(self):
        w = Dashboard()
        vt = w.videos_tab
        self.assertEqual(vt.stage_stack.count(), 3)
        self.assertEqual(vt.stage_stack.currentIndex(), 0)
        self.assertFalse(vt.btn_back.isEnabled())

        vt.next_stage()
        self.assertEqual(vt.stage_stack.currentIndex(), 1)
        vt.title_edit.setText("My Edited Title")
        vt.desc_edit.setPlainText("My Edited Description")

        vt.prev_stage()
        self.assertEqual(vt.stage_stack.currentIndex(), 0)
        vt.next_stage()
        self.assertEqual(vt.title_edit.text(), "My Edited Title")
        self.assertEqual(vt.desc_edit.toPlainText(), "My Edited Description")
        w.close()

    def test_select_all_deselect_all_and_responsive_splitter(self):
        w = Dashboard()
        vt = w.videos_tab
        vt._set_all_checked(True)
        vt._set_all_checked(False)
        self.assertEqual(vt.selected_count_lbl.text(), "Selected: 0")

        from unittest.mock import patch
        with patch.object(vt, "width", return_value=1000):
            vt.resizeEvent(None)
        self.assertEqual(vt.splitter.orientation(), Qt.Orientation.Vertical)

        with patch.object(vt, "width", return_value=1366):
            vt.resizeEvent(None)
        self.assertEqual(vt.splitter.orientation(), Qt.Orientation.Horizontal)
        w.close()


if __name__ == "__main__":
    unittest.main()
