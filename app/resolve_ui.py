import json
import os
from pathlib import Path
from typing import Any, Dict

from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFileDialog,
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
        self.btn_refresh_cap = QPushButton("Refresh Capability Status")
        self.btn_refresh_cap.clicked.connect(self.refresh_capabilities)
        self.btn_open_resolve = QPushButton("Open Resolve")
        self.btn_open_resolve.setEnabled(bool(self._exe_path))
        self.btn_open_resolve.clicked.connect(self.open_resolve)
        btn_row.addWidget(self.btn_diag)
        btn_row.addWidget(self.btn_refresh_cap)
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

        # 3. OTIO Import
        imp_box = QGroupBox("OTIO Timeline Import")
        imp_form = QFormLayout(imp_box)
        self.otio_edit = QLineEdit()
        otio_row = QHBoxLayout()
        otio_row.addWidget(self.otio_edit, 1)
        btn_browse_otio = QPushButton("Browse")
        btn_browse_otio.clicked.connect(self.browse_otio)
        otio_row.addWidget(btn_browse_otio)
        imp_form.addRow("OTIO file", otio_row)
        self.btn_import_otio = QPushButton("Queue OTIO Import")
        self.btn_import_otio.clicked.connect(self.queue_otio_import)
        imp_form.addRow("", self.btn_import_otio)
        layout.addWidget(imp_box)

        # 4. Render Testing & Reports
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
        self.refresh_capabilities()

    def refresh_capabilities(self):
        cap_report = load_capabilities_report(self.reports_dir / "resolve_capabilities.json")
        caps = cap_report.get("capabilities", {}) if cap_report else {}
        if cap_report:
            self.cap_label.setText(f"Capabilities: {json.dumps(caps)}")
        else:
            self.cap_label.setText(
                "Capabilities: Not yet verified (run Workspace > Scripts > AutoUploaderBridge.py)"
            )
        self.btn_cfg_proj.setEnabled(caps.get("project_creation") == "SUPPORTED")
        self.btn_import_otio.setEnabled(caps.get("timeline_import") == "SUPPORTED")

    def browse_otio(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "Choose OTIO Timeline", str(self.resolve_dir), "OTIO (*.otio);;All files (*.*)"
        )
        if path:
            self.otio_edit.setText(path)

    def queue_otio_import(self):
        otio_path = self.otio_edit.text().strip()
        if not otio_path or not Path(otio_path).is_file():
            QMessageBox.warning(self, "Invalid OTIO", "Please select a valid .otio file.")
            return
        task = self.task_mgr.create_task("IMPORT_OTIO", {"otio_path": otio_path})
        QMessageBox.information(self, "Import Queued", f"Queued {task.task_id}.")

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
