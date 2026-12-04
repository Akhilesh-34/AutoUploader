from PyQt6.QtWidgets import (
    QDialog,
    QFileDialog,
    QFormLayout,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QPushButton,
    QVBoxLayout,
)


class FirstLaunchDialog(QDialog):
    """Simple first-launch setup wizard for folders and watermark."""

    def __init__(self, cfg: dict, parent=None):
        super().__init__(parent)
        self.cfg = cfg
        self.setWindowTitle("Welcome to AutoUploader")
        self.resize(560, 320)
        layout = QVBoxLayout(self)

        intro = QLabel(
            "Welcome to AutoUploader! Configure your footage folders and watermark image.\n"
            "You can connect your YouTube account now or later in Settings."
        )
        intro.setWordWrap(True)
        layout.addWidget(intro)

        form = QFormLayout()
        self.raw_edit = self._row(form, "Raw Footage Folder", cfg["folders"].get("raw", "storage/input"))
        self.final_edit = self._row(form, "Final Footage Folder", cfg["folders"].get("final", "storage/final"))
        self.wm_edit = self._row(
            form,
            "Watermark Image (PNG/WebP)",
            cfg["folders"].get("watermark_image", "storage/watermark/after_action_logo.webp"),
            is_file=True,
        )
        layout.addLayout(form)

        btns = QHBoxLayout()
        btn_skip = QPushButton("Skip for Now")
        btn_finish = QPushButton("Finish Setup")
        btn_skip.clicked.connect(self.reject)
        btn_finish.clicked.connect(self.accept)
        btns.addStretch()
        btns.addWidget(btn_skip)
        btns.addWidget(btn_finish)
        layout.addLayout(btns)

    def _row(self, form, label: str, initial: str, is_file: bool = False):
        h = QHBoxLayout()
        edit = QLineEdit(initial)
        btn = QPushButton("Browse")

        def browse():
            if is_file:
                p, _ = QFileDialog.getOpenFileName(self, "Choose Watermark", "", "Images (*.png *.webp)")
            else:
                p = QFileDialog.getExistingDirectory(self, "Choose Folder")
            if p:
                edit.setText(p)

        btn.clicked.connect(browse)
        h.addWidget(edit, 1)
        h.addWidget(btn)
        form.addRow(label, h)
        return edit

    def apply_to_config(self, cfg: dict) -> dict:
        cfg["folders"]["raw"] = self.raw_edit.text().strip() or cfg["folders"]["raw"]
        cfg["folders"]["final"] = self.final_edit.text().strip() or cfg["folders"]["final"]
        cfg["folders"]["watermark_image"] = self.wm_edit.text().strip() or cfg["folders"]["watermark_image"]
        cfg["first_launch_completed"] = True
        return cfg
