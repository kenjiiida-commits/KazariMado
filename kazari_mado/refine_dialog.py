"""切り出しの手直し：ブラシで「消す」「戻す」を塗る

force 配列（画像全体と同じ大きさ, int8）に書き込みます。
  0 = 自動のまま / -1 = 必ず透明 / 1 = 必ず元の絵を残す
"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import QPointF, QRectF, Qt, Signal
from PySide6.QtGui import QColor, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QButtonGroup, QDialog, QHBoxLayout, QLabel, QPushButton, QRadioButton, QSlider, QVBoxLayout,
    QWidget,
)


def _to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


def apply_force(rgb: np.ndarray, rgba: np.ndarray, force: np.ndarray) -> np.ndarray:
    """自動の結果(rgba)に、手直し(force)を重ねる"""
    out = rgba.copy()
    keep = force > 0
    out[keep, :3] = rgb[keep]
    out[keep, 3] = 255
    out[force < 0] = 0
    return out


class BrushCanvas(QWidget):
    painted = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(520, 520)
        self.setMouseTracking(True)
        self.view_img: QImage | None = None
        self.size_px = 20
        self.mode = -1
        self.on_stroke = None   # (画像座標x, y, 半径, mode) を受け取る関数
        self._cursor: QPointF | None = None
        self._last = None
        self._checker = self._make_checker()

    @staticmethod
    def _make_checker():
        pm = QPixmap(24, 24)
        pm.fill(QColor(235, 235, 235))
        p = QPainter(pm)
        p.fillRect(0, 0, 12, 12, QColor(200, 200, 200))
        p.fillRect(12, 12, 12, 12, QColor(200, 200, 200))
        p.end()
        return pm

    def set_image(self, img: QImage):
        self.view_img = img
        self.update()

    def _target(self) -> QRectF:
        if not self.view_img:
            return QRectF()
        s = min((self.width() - 16) / self.view_img.width(), (self.height() - 16) / self.view_img.height())
        w, h = self.view_img.width() * s, self.view_img.height() * s
        return QRectF((self.width() - w) / 2, (self.height() - h) / 2, w, h)

    def _scale(self):
        t = self._target()
        return t.width() / max(1, self.view_img.width())

    def _to_img(self, p: QPointF):
        t = self._target()
        sc = self._scale()
        return (p.x() - t.x()) / sc, (p.y() - t.y()) / sc

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(60, 63, 70))
        if not self.view_img:
            return
        t = self._target()
        p.drawTiledPixmap(t, self._checker)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(t, self.view_img)
        if self._cursor is not None:
            r = self.size_px * self._scale()
            p.setRenderHint(QPainter.Antialiasing)
            p.setBrush(Qt.NoBrush)
            p.setPen(QPen(QColor(255, 60, 60) if self.mode < 0 else QColor(40, 200, 90), 2))
            p.drawEllipse(self._cursor, r, r)

    def _paint_at(self, pos: QPointF):
        x, y = self._to_img(pos)
        if self._last is not None:  # 間を埋める
            lx, ly = self._last
            n = max(1, int(max(abs(x - lx), abs(y - ly)) / max(1, self.size_px / 3)))
            for i in range(1, n + 1):
                self.on_stroke(lx + (x - lx) * i / n, ly + (y - ly) * i / n, self.size_px, self.mode)
        else:
            self.on_stroke(x, y, self.size_px, self.mode)
        self._last = (x, y)
        self.painted.emit()

    def mousePressEvent(self, e):
        if e.button() == Qt.LeftButton and self.view_img and self.on_stroke:
            self._last = None
            self.stroke_started = True
            self.parent_dialog.push_undo()
            self._paint_at(e.position())

    def mouseMoveEvent(self, e):
        self._cursor = e.position()
        if e.buttons() & Qt.LeftButton and self.view_img and self.on_stroke:
            self._paint_at(e.position())
        self.update()

    def mouseReleaseEvent(self, e):
        self._last = None

    def leaveEvent(self, e):
        self._cursor = None
        self.update()


class RefineDialog(QDialog):
    """box の範囲を拡大して手直しする。force は呼び出し側の配列をそのまま書き換える"""

    def __init__(self, rgb: np.ndarray, auto_rgba: np.ndarray, force: np.ndarray, box, parent=None):
        super().__init__(parent)
        self.setWindowTitle("切り出しの手直し")
        self.resize(820, 760)
        H, W = rgb.shape[:2]
        x, y, w, h = box
        pad = 20
        self.x0, self.y0 = max(0, x - pad), max(0, y - pad)
        self.x1, self.y1 = min(W, x + w + pad), min(H, y + h + pad)
        self.rgb = rgb[self.y0:self.y1, self.x0:self.x1]
        self.auto = auto_rgba[self.y0:self.y1, self.x0:self.x1]
        self.force_full = force
        self.force = force[self.y0:self.y1, self.x0:self.x1]   # 元の配列の一部（書き換えると元も変わる）
        self.backup = self.force.copy()
        self.undo_stack: list[np.ndarray] = []
        self.show_removed = True

        self.canvas = BrushCanvas()
        self.canvas.parent_dialog = self
        self.canvas.on_stroke = self._stroke
        self.canvas.painted.connect(self._refresh)

        self.erase = QRadioButton("消す（赤い丸）")
        self.restore = QRadioButton("戻す（緑の丸）")
        self.erase.setChecked(True)
        grp = QButtonGroup(self)
        grp.addButton(self.erase)
        grp.addButton(self.restore)
        self.erase.toggled.connect(lambda on: setattr(self.canvas, "mode", -1 if on else 1))
        self.size_s = QSlider(Qt.Horizontal)
        self.size_s.setRange(2, 80)
        self.size_s.setValue(20)
        self.size_s.valueChanged.connect(lambda v: setattr(self.canvas, "size_px", v))
        self.ghost = QPushButton("消した所を薄く表示")
        self.ghost.setCheckable(True)
        self.ghost.setChecked(True)
        self.ghost.toggled.connect(self._toggle_ghost)
        undo = QPushButton("1つ戻す")
        undo.clicked.connect(self._undo)
        reset = QPushButton("手直しを全部やめる")
        reset.clicked.connect(self._reset)
        ok = QPushButton("できた")
        ok.setStyleSheet("font-weight:bold; padding:6px;")
        ok.clicked.connect(self.accept)
        cancel = QPushButton("やめる")
        cancel.clicked.connect(self._cancel)

        r1 = QHBoxLayout()
        r1.addWidget(self.erase)
        r1.addWidget(self.restore)
        r1.addWidget(QLabel("  ブラシの大きさ"))
        r1.addWidget(self.size_s, 1)
        r2 = QHBoxLayout()
        r2.addWidget(self.ghost)
        r2.addWidget(undo)
        r2.addWidget(reset)
        r2.addStretch()
        r2.addWidget(cancel)
        r2.addWidget(ok)
        hint = QLabel("残った背景は「消す」で、欠けたキャラは「戻す」でなぞってください。"
                      "薄い赤は、消えている元の絵です。")
        hint.setWordWrap(True)
        hint.setStyleSheet("color: gray;")
        lay = QVBoxLayout(self)
        lay.addWidget(self.canvas, 1)
        lay.addWidget(hint)
        lay.addLayout(r1)
        lay.addLayout(r2)
        self._refresh()

    # ブラシ（円）で force を塗る
    def _stroke(self, cx, cy, r, mode):
        h, w = self.force.shape
        y0, y1 = int(max(0, cy - r)), int(min(h, cy + r + 1))
        x0, x1 = int(max(0, cx - r)), int(min(w, cx + r + 1))
        if y0 >= y1 or x0 >= x1:
            return
        yy, xx = np.ogrid[y0:y1, x0:x1]
        disk = (yy - cy) ** 2 + (xx - cx) ** 2 <= r * r
        self.force[y0:y1, x0:x1][disk] = mode

    def push_undo(self):
        self.undo_stack.append(self.force.copy())
        self.undo_stack = self.undo_stack[-40:]

    def _undo(self):
        if self.undo_stack:
            self.force[:] = self.undo_stack.pop()
            self._refresh()

    def _reset(self):
        self.push_undo()
        self.force[:] = 0
        self._refresh()

    def _cancel(self):
        self.force[:] = self.backup
        self.reject()

    def _toggle_ghost(self, on):
        self.show_removed = on
        self._refresh()

    def result_rgba(self):
        return apply_force(self.rgb, self.auto, self.force)

    def _refresh(self):
        out = self.result_rgba()
        if self.show_removed:
            # 消えている所に元の絵を薄い赤で重ねる
            gone = out[:, :, 3] == 0
            ghost = out.copy()
            tint = (self.rgb.astype(np.float32) * 0.5 + np.array([255, 60, 60]) * 0.5).astype(np.uint8)
            ghost[gone, :3] = tint[gone]
            ghost[gone, 3] = 90
            out = ghost
        self.canvas.set_image(_to_qimage(out))
