import json
import os
from pathlib import Path
from typing import Any, Dict

from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QLineEdit,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)

from core.resolve_integration.models import ResolveProjectProfile
from core.resolve_integration.resolve_api_compatibility import load_capabilities_report
from core.resolve_integration.resolve_detector import detect_resolve
from core.resolve_integration.resolve_project_manager import ResolveProjectManager
from core.resolve_integration.resolve_render_manager import ResolveRenderError, ResolveRenderManager
from core.resolve_integration.resolve_task_manager import ResolveTaskManager


class ResolveTab(QWidget):
    """DaVinci Resolve 21.0 Free integration tab."""

    def __init__(self, root_dir: Path, parent=None):
        super().__init__(parent)
        self.root_dir = Path(root_dir)
        self.resolve_dir = self.root_dir / "storage" / "resolve_projects"
        self.tasks_dir = self.resolve_dir / "tasks"
        self.reports_dir = self.resolve_dir / "reports"
        self.renders_dir = self.resolve_dir / "renders"
        self.task_mgr = ResolveTaskManager(self.tasks_dir)
        self.proj_mgr = ResolveProjectManager(self.task_mgr)
        self.render_mgr = ResolveRenderManager(self.task_mgr, self.renders_dir)
        self._build()

    def _build(self):
        layout = QVBoxLayout(self)

        # 1. Resolve Connection
        conn_box = QGroupBox("Resolve Connection & Capability Diagnostic")
        conn_l = QVBoxLayout(conn_box)
        info = detect_resolve()
        self._exe_path = info.get("executable_path")
        self.conn_label = QLabel(
            f"Installed: {'Yes' if info['installed'] else 'No'} | "
            f"Edition: {info['edition'] or 'Unknown'} | "
            f"Version: {info['version'] or 'Unconfirmed'}"
        )
        conn_l.addWidget(self.conn_label)

        cap_report = load_capabilities_report(self.reports_dir / "resolve_capabilities.json")
        cap_txt = (
            f"Capabilities: {json.dumps(cap_report.get('capabilities', {}))}"
            if cap_report
            else "Capabilities: Not yet verified (run Workspace > Scripts > AutoUploaderBridge.py)"
        )
        self.cap_label = QLabel(cap_txt)
        self.cap_label.setWordWrap(True)
        conn_l.addWidget(self.cap_label)

        btn_row = QHBoxLayout()
        self.btn_diag = QPushButton("Queue Capability Diagnostic")
        self.btn_diag.clicked.connect(self.queue_diagnostic)
        self.btn_open_resolve = QPushButton("Open Resolve")
        self.btn_open_resolve.setEnabled(bool(self._exe_path))
        self.btn_open_resolve.clicked.connect(self.open_resolve)
        btn_row.addWidget(self.btn_diag)
        btn_row.addWidget(self.btn_open_resolve)
        btn_row.addStretch()
        conn_l.addLayout(btn_row)
        layout.addWidget(conn_box)

        # 2. Project Configuration
        proj_box = QGroupBox("Project Configuration (9:16 Vertical Default)")
        proj_form = QFormLayout(proj_box)
        self.proj_name = QLineEdit("AutoUploader_9x16")
        self.width_spin = QSpinBox()
        self.width_spin.setRange(360, 4320)
        self.width_spin.setValue(1080)
        self.height_spin = QSpinBox()
        self.height_spin.setRange(360, 4320)
        self.height_spin.setValue(1920)
        self.fps_spin = QDoubleSpinBox()
        self.fps_spin.setRange(15.0, 120.0)
        self.fps_spin.setValue(29.97)
        proj_form.addRow("Project name", self.proj_name)
        proj_form.addRow("Timeline width", self.width_spin)
        proj_form.addRow("Timeline height", self.height_spin)
        proj_form.addRow("Frame rate (FPS)", self.fps_spin)

        self.btn_cfg_proj = QPushButton("Queue Project Configuration")
        self.btn_cfg_proj.clicked.connect(self.queue_project_config)
        proj_form.addRow("", self.btn_cfg_proj)
        layout.addWidget(proj_box)

        # 3. Render Testing & Reports
        rep_box = QGroupBox("Render Testing & Reports")
        rep_l = QHBoxLayout(rep_box)
        self.btn_open_renders = QPushButton("Open Renders Folder")
        self.btn_open_renders.clicked.connect(self.open_renders_folder)
        self.btn_open_reports = QPushButton("Open Reports Folder")
        self.btn_open_reports.clicked.connect(self.open_reports_folder)
        rep_l.addWidget(self.btn_open_renders)
        rep_l.addWidget(self.btn_open_reports)
        rep_l.addStretch()
        layout.addWidget(rep_box)

        layout.addStretch()

    def queue_diagnostic(self):
        task = self.task_mgr.create_task("DIAGNOSE_CAPABILITIES")
        QMessageBox.information(
            self,
            "Diagnostic Queued",
            f"Queued task {task.task_id}.\nRun AutoUploaderBridge.py from Resolve > Workspace > Scripts.",
        )

    def open_resolve(self):
        if self._exe_path:
            os.startfile(self._exe_path)

    def queue_project_config(self):
        reply = QMessageBox.question(
            self,
            "Confirm Project Task",
            f"Queue project configuration for '{self.proj_name.text().strip()}'?",
        )
        if reply != QMessageBox.StandardButton.Yes:
            return
        profile = ResolveProjectProfile(
            timeline_width=self.width_spin.value(),
            timeline_height=self.height_spin.value(),
            frame_rate=self.fps_spin.value(),
        )
        try:
            task = self.proj_mgr.queue_configure_project(self.proj_name.text(), profile)
            QMessageBox.information(self, "Task Queued", f"Queued {task.task_id}.")
        except ValueError as exc:
            QMessageBox.warning(self, "Invalid input", str(exc))

    def open_renders_folder(self):
        self.renders_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.renders_dir))

    def open_reports_folder(self):
        self.reports_dir.mkdir(parents=True, exist_ok=True)
        os.startfile(str(self.reports_dir))
