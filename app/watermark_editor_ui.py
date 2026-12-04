import copy
from pathlib import Path
from typing import Optional

from PyQt6.QtCore import QPoint, QRect, Qt, pyqtSignal
from PyQt6.QtGui import QColor, QPainter, QPen, QPixmap
from PyQt6.QtWidgets import (
    QComboBox,
    QDoubleSpinBox,
    QFormLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from core.watermark_processor import compute_watermark_geometry

PRESET_COORDS = {
    "Top Left": (2.0, 2.0),
    "Top Center": (50.0, 2.0),
    "Top Right": (98.0, 2.0),
    "Center Left": (2.0, 50.0),
    "Center": (50.0, 50.0),
    "Center Right": (98.0, 50.0),
    "Bottom Left": (2.0, 98.0),
    "Bottom Center": (50.0, 98.0),
    "Bottom Right": (98.0, 98.0),
}


class WatermarkPreviewCanvas(QWidget):
    """Aspect-ratio-preserving video preview canvas with draggable watermark."""

    position_changed = pyqtSignal(float, float)

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(360, 280)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Expanding)
        self._bg_pixmap: Optional[QPixmap] = None
        self._wm_pixmap: Optional[QPixmap] = None
        self._aspect_w = 9
        self._aspect_h = 16
        self._x_pct = 96.0
        self._y_pct = 95.0
        self._size_pct = 9.0
        self._opacity = 0.85
        self._dragging = False
        self._drag_offset = QPoint(0, 0)

    def set_aspect(self, w: int, h: int):
        self._aspect_w = max(1, w)
        self._aspect_h = max(1, h)
        self.update()

    def set_background(self, image_path: Optional[Path]):
        if image_path and Path(image_path).is_file():
            self._bg_pixmap = QPixmap(str(image_path))
        else:
            self._bg_pixmap = None
        self.update()

    def set_watermark_image(self, wm_path: Optional[Path]):
        if wm_path and Path(wm_path).is_file():
            self._wm_pixmap = QPixmap(str(wm_path))
        else:
            self._wm_pixmap = None
        self.update()

    def set_params(self, x_pct: float, y_pct: float, size_pct: float, opacity: float):
        self._x_pct = max(0.0, min(100.0, float(x_pct)))
        self._y_pct = max(0.0, min(100.0, float(y_pct)))
        self._size_pct = max(2.0, min(95.0, float(size_pct)))
        self._opacity = max(0.0, min(1.0, float(opacity)))
        self.update()

    def _video_rect(self) -> QRect:
        avail_w = max(1, self.width() - 16)
        avail_h = max(1, self.height() - 16)
        ratio = self._aspect_w / self._aspect_h
        if avail_w / avail_h > ratio:
            vh = avail_h
            vw = int(vh * ratio)
        else:
            vw = avail_w
            vh = int(vw / ratio)
        vx = (self.width() - vw) // 2
        vy = (self.height() - vh) // 2
        return QRect(vx, vy, vw, vh)

    def _watermark_rect(self, vrect: QRect) -> QRect:
        iw = self._wm_pixmap.width() if (self._wm_pixmap and not self._wm_pixmap.isNull()) else 100
        ih = self._wm_pixmap.height() if (self._wm_pixmap and not self._wm_pixmap.isNull()) else 50
        geom = compute_watermark_geometry(
            vrect.width(),
            vrect.height(),
            iw,
            ih,
            self._x_pct,
            self._y_pct,
            self._size_pct,
            self._opacity,
        )
        return QRect(vrect.left() + geom["x"], vrect.top() + geom["y"], geom["wm_w"], geom["wm_h"])

    def paintEvent(self, _event):
        painter = QPainter(self)
        painter.fillRect(self.rect(), QColor("#2B1B1E"))
        vrect = self._video_rect()

        if self._bg_pixmap and not self._bg_pixmap.isNull():
            painter.drawPixmap(vrect, self._bg_pixmap)
        else:
            painter.fillRect(vrect, QColor("#1A1416"))
            painter.setPen(QColor("#9E8287"))
            painter.drawText(vrect, Qt.AlignmentFlag.AlignCenter, f"Video Preview ({self._aspect_w}:{self._aspect_h})")

        painter.setPen(QPen(QColor("#FFE5BF"), 2))
        painter.drawRect(vrect)

        wrect = self._watermark_rect(vrect)
        painter.save()
        painter.setOpacity(self._opacity)
        if self._wm_pixmap and not self._wm_pixmap.isNull():
            painter.drawPixmap(wrect, self._wm_pixmap)
        else:
            painter.fillRect(wrect, QColor("#F62440"))
        painter.restore()

        painter.setPen(QPen(QColor("#F62440"), 1, Qt.PenStyle.DashLine))
        painter.drawRect(wrect)

    def mousePressEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            vrect = self._video_rect()
            wrect = self._watermark_rect(vrect)
            if wrect.contains(event.pos()):
                self._dragging = True
                self._drag_offset = event.pos() - wrect.topLeft()

    def mouseMoveEvent(self, event):
        if not self._dragging:
            return
        vrect = self._video_rect()
        wrect = self._watermark_rect(vrect)
        new_left = max(vrect.left(), min(vrect.right() - wrect.width() + 1, event.pos().x() - self._drag_offset.x()))
        new_top = max(vrect.top(), min(vrect.bottom() - wrect.height() + 1, event.pos().y() - self._drag_offset.y()))
        max_x = max(1, vrect.width() - wrect.width())
        max_y = max(1, vrect.height() - wrect.height())
        self._x_pct = round(((new_left - vrect.left()) / max_x) * 100.0, 2)
        self._y_pct = round(((new_top - vrect.top()) / max_y) * 100.0, 2)
        self.update()
        self.position_changed.emit(self._x_pct, self._y_pct)

    def mouseReleaseEvent(self, event):
        if event.button() == Qt.MouseButton.LeftButton:
            self._dragging = False


class WatermarkEditorTab(QWidget):
    """Dedicated Visual Watermark Editor with Portrait and Landscape profiles."""

    def __init__(self, dashboard):
        super().__init__()
        self.dashboard = dashboard
        self._syncing = False
        self._build()
        self._load_profile()

    def _build(self):
        outer = QHBoxLayout(self)
        splitter = QSplitter(Qt.Orientation.Horizontal)
        outer.addWidget(splitter)

        self.canvas = WatermarkPreviewCanvas()
        self.canvas.position_changed.connect(self._on_canvas_dragged)
        splitter.addWidget(self.canvas)

        controls = QGroupBox("Watermark Controls")
        form = QFormLayout(controls)

        self.profile_combo = QComboBox()
        self.profile_combo.addItems(["Portrait / Shorts (9:16)", "Landscape (16:9)"])
        self.profile_combo.currentIndexChanged.connect(self._on_profile_changed)

        self.preset_combo = QComboBox()
        self.preset_combo.addItems(list(PRESET_COORDS.keys()) + ["Custom"])
        self.preset_combo.currentTextChanged.connect(self._on_preset_changed)

        self.x_spin = QDoubleSpinBox()
        self.x_spin.setRange(0.0, 100.0)
        self.x_spin.valueChanged.connect(self._on_controls_changed)

        self.y_spin = QDoubleSpinBox()
        self.y_spin.setRange(0.0, 100.0)
        self.y_spin.valueChanged.connect(self._on_controls_changed)

        self.size_spin = QDoubleSpinBox()
        self.size_spin.setRange(2.0, 95.0)
        self.size_spin.valueChanged.connect(self._on_controls_changed)

        self.opacity_spin = QDoubleSpinBox()
        self.opacity_spin.setRange(0.0, 100.0)
        self.opacity_spin.setSingleStep(5.0)
        self.opacity_spin.valueChanged.connect(self._on_controls_changed)

        form.addRow("Orientation Profile", self.profile_combo)
        form.addRow("Position Preset", self.preset_combo)
        form.addRow("X Position (%)", self.x_spin)
        form.addRow("Y Position (%)", self.y_spin)
        form.addRow("Size (% width)", self.size_spin)
        form.addRow("Opacity (%)", self.opacity_spin)

        btn_row = QHBoxLayout()
        btn_reset = QPushButton("Reset")
        btn_save = QPushButton("Save Settings")
        btn_reset.clicked.connect(self._reset_profile)
        btn_save.clicked.connect(self._save_profile)
        btn_row.addWidget(btn_reset)
        btn_row.addWidget(btn_save)
        form.addRow("", btn_row)

        splitter.addWidget(controls)
        splitter.setStretchFactor(0, 3)
        splitter.setStretchFactor(1, 1)

    def _is_portrait(self) -> bool:
        return self.profile_combo.currentIndex() == 0

    def _profile_key(self) -> str:
        return "watermark_portrait" if self._is_portrait() else "watermark"

    def _load_profile(self):
        self._syncing = True
        if self._is_portrait():
            self.canvas.set_aspect(9, 16)
            p = self.dashboard.cfg.get("watermark_portrait", {})
            x = float(p.get("x_percent", 96.0))
            y = float(p.get("y_percent", 95.0))
            s = float(p.get("scale_percent", 9.0))
            o = float(p.get("opacity", 0.85)) * 100.0
        else:
            self.canvas.set_aspect(16, 9)
            p = self.dashboard.cfg.get("watermark", {})
            x = float(p.get("x_percent", 98.0))
            y = float(p.get("y_percent", 98.0))
            s = float(p.get("scale_percent", 18.0))
            o = float(p.get("opacity", 0.85)) * 100.0

        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self.size_spin.setValue(s)
        self.opacity_spin.setValue(o)
        wm_rel = self.dashboard.cfg.get("folders", {}).get("watermark_image", "")
        if wm_rel:
            wm_p = Path(wm_rel)
            if not wm_p.is_absolute():
                wm_p = (self.dashboard.root_dir / wm_p).resolve()
            self.canvas.set_watermark_image(wm_p)
        self.canvas.set_params(x, y, s, o / 100.0)
        self._syncing = False

    def _on_profile_changed(self):
        self._load_profile()

    def _on_preset_changed(self, text: str):
        if self._syncing or text not in PRESET_COORDS:
            return
        self._syncing = True
        x, y = PRESET_COORDS[text]
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self._syncing = False
        self._on_controls_changed()

    def _on_controls_changed(self):
        if self._syncing:
            return
        self.canvas.set_params(
            self.x_spin.value(),
            self.y_spin.value(),
            self.size_spin.value(),
            self.opacity_spin.value() / 100.0,
        )

    def _on_canvas_dragged(self, x: float, y: float):
        self._syncing = True
        self.x_spin.setValue(x)
        self.y_spin.setValue(y)
        self.preset_combo.setCurrentText("Custom")
        self._syncing = False

    def _reset_profile(self):
        self._syncing = True
        if self._is_portrait():
            self.x_spin.setValue(96.0)
            self.y_spin.setValue(95.0)
            self.size_spin.setValue(9.0)
        else:
            self.x_spin.setValue(98.0)
            self.y_spin.setValue(98.0)
            self.size_spin.setValue(18.0)
        self.opacity_spin.setValue(85.0)
        self._syncing = False
        self._on_controls_changed()

    def _save_profile(self):
        candidate = copy.deepcopy(self.dashboard.cfg)
        key = self._profile_key()
        candidate.setdefault(key, {}).update({
            "x_percent": self.x_spin.value(),
            "y_percent": self.y_spin.value(),
            "scale_percent": self.size_spin.value(),
            "opacity": round(self.opacity_spin.value() / 100.0, 3),
        })
        self.dashboard.persist_config(candidate, f"Saved {key} watermark profile.")
