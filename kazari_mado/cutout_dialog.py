"""かざり窓：「画像からキャラを切り出す」画面

使い方（かざり窓の中から）:
    from cutout_dialog import CutoutDialog
    dlg = CutoutDialog(self)              # 画像は画面の中で開ける
    if dlg.exec():
        for path in dlg.saved_paths():    # 切り出して保存したPNGのパス
            self.add_character_image(path)  # ← かざり窓のキャラ画像追加の関数名に合わせる

単体で試す:
    python3 cutout_dialog.py ずんだもん.png
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

import numpy as np
from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QIcon, QImage, QPainter, QPen, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QDialog, QFileDialog, QHBoxLayout,
    QLabel, QListWidget, QListWidgetItem, QMessageBox, QPushButton, QSlider,
    QSpinBox, QVBoxLayout, QWidget, QGroupBox, QFormLayout,
)

try:
    from .cutout_core import CutoutSettings, crop_rgba, cutout, detect_background_color, find_objects
    from .refine_dialog import RefineDialog, apply_force
except ImportError:
    from cutout_core import CutoutSettings, crop_rgba, cutout, detect_background_color, find_objects
    from refine_dialog import RefineDialog, apply_force

DEFAULT_SAVE_DIR = Path.home() / "Pictures" / "かざり窓" / "切り出し"


# ------------------------------------------------------------
# QImage ⇔ numpy
# ------------------------------------------------------------
def qimage_to_rgb(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format_RGB888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h)
    return buf.reshape(h, bpl)[:, : w * 3].reshape(h, w, 3).copy()


def rgba_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


def checker_pixmap(size=12) -> QPixmap:
    pm = QPixmap(size * 2, size * 2)
    pm.fill(QColor(235, 235, 235))
    p = QPainter(pm)
    p.fillRect(0, 0, size, size, QColor(200, 200, 200))
    p.fillRect(size, size, size, size, QColor(200, 200, 200))
    p.end()
    return pm


# ------------------------------------------------------------
# 大きなプレビュー（クリックで選ぶ／ドラッグで範囲を足す／スポイト）
# ------------------------------------------------------------
class PreviewView(QWidget):
    boxClicked = Signal(int)
    boxDrawn = Signal(QRect)       # 画像の座標
    colorPicked = Signal(QPoint)   # 画像の座標

    def __init__(self, parent=None):
        super().__init__(parent)
        self.setMinimumSize(560, 360)
        self.setMouseTracking(True)
        self._img: QImage | None = None
        self._boxes: list[tuple[QRect, bool, str]] = []
        self._pick_mode = False
        self._drag_from: QPoint | None = None
        self._drag_to: QPoint | None = None
        self._checker = checker_pixmap()

    def set_image(self, img: QImage | None, boxes):
        self._img = img
        self._boxes = boxes
        self.update()

    def set_pick_mode(self, on: bool):
        self._pick_mode = on
        self.setCursor(Qt.CrossCursor if on else Qt.ArrowCursor)

    # 画面⇔画像の座標
    def _target(self) -> QRect:
        if not self._img:
            return QRect()
        s = self._img.size().scaled(self.size() - QSize(16, 16), Qt.KeepAspectRatio)
        return QRect((self.width() - s.width()) // 2, (self.height() - s.height()) // 2, s.width(), s.height())

    def _to_img(self, p: QPoint) -> QPoint:
        t = self._target()
        sc = self._img.width() / max(1, t.width())
        return QPoint(int((p.x() - t.x()) * sc), int((p.y() - t.y()) * sc))

    def _to_view(self, r: QRect) -> QRect:
        t = self._target()
        sc = t.width() / max(1, self._img.width())
        return QRect(int(t.x() + r.x() * sc), int(t.y() + r.y() * sc), int(r.width() * sc), int(r.height() * sc))

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(60, 63, 70))
        if not self._img:
            p.setPen(QColor(230, 230, 230))
            p.drawText(self.rect(), Qt.AlignCenter, "「画像を開く」で、キャラが並んだ画像を選んでください")
            return
        t = self._target()
        p.drawTiledPixmap(t, self._checker)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(t, self._img)
        for i, (r, on, label) in enumerate(self._boxes):
            vr = self._to_view(r)
            pen = QPen(QColor(40, 170, 90) if on else QColor(150, 150, 150), 3 if on else 2)
            if not on:
                pen.setStyle(Qt.DashLine)
            p.setPen(pen)
            p.drawRect(vr)
            tag = QRect(vr.x(), vr.y() - 22, 26 + 8 * len(label), 22)
            p.fillRect(tag, QColor(40, 170, 90) if on else QColor(120, 120, 120))
            p.setPen(Qt.white)
            p.drawText(tag, Qt.AlignCenter, label)
        if self._drag_from and self._drag_to:
            p.setPen(QPen(QColor(255, 170, 0), 2, Qt.DashLine))
            p.drawRect(QRect(self._drag_from, self._drag_to).normalized())

    def mousePressEvent(self, e):
        if not self._img or e.button() != Qt.LeftButton:
            return
        ip = self._to_img(e.position().toPoint())
        if self._pick_mode:
            self.colorPicked.emit(ip)
            return
        for i, (r, _, _) in enumerate(self._boxes):
            if r.contains(ip):
                self._click_box = i
                break
        else:
            self._click_box = -1
        self._drag_from = e.position().toPoint()
        self._drag_to = None

    def mouseMoveEvent(self, e):
        if self._drag_from is not None:
            self._drag_to = e.position().toPoint()
            self.update()

    def mouseReleaseEvent(self, e):
        if self._drag_from is None:
            return
        a, b = self._drag_from, self._drag_to
        self._drag_from = self._drag_to = None
        self.update()
        if b and (abs(a.x() - b.x()) > 8 or abs(a.y() - b.y()) > 8):
            r = QRect(self._to_img(a), self._to_img(b)).normalized()
            self.boxDrawn.emit(r.intersected(QRect(0, 0, self._img.width(), self._img.height())))
        elif getattr(self, "_click_box", -1) >= 0:
            self.boxClicked.emit(self._click_box)


# ------------------------------------------------------------
# ダイアログ本体
# ------------------------------------------------------------
class CutoutDialog(QDialog):
    def __init__(self, parent=None, image_path: str | None = None, save_dir: str | os.PathLike | None = None):
        super().__init__(parent)
        self.setWindowTitle("画像からキャラを切り出す")
        self.resize(1100, 680)
        self.save_dir = Path(save_dir) if save_dir else DEFAULT_SAVE_DIR
        self._rgb: np.ndarray | None = None
        self._rgba: np.ndarray | None = None
        self._bg = None
        self._auto_bg = True
        self._items: list[dict] = []   # {"box":(x,y,w,h), "on":bool, "manual":bool}
        self._saved: list[str] = []
        self._name = "キャラ"

        self.view = PreviewView()
        self.view.boxClicked.connect(self._toggle_box)
        self.view.boxDrawn.connect(self._add_manual_box)
        self.view.colorPicked.connect(self._pick_color)

        # --- 右側 ---
        open_btn = QPushButton("画像を開く…")
        open_btn.clicked.connect(self._open_dialog)

        bg_box = QGroupBox("背景")
        self.bg_swatch = QLabel()
        self.bg_swatch.setFixedSize(40, 24)
        self.pick_btn = QPushButton("スポイト")
        self.pick_btn.setCheckable(True)
        self.pick_btn.setToolTip("押してから、画像の背景部分をクリックします")
        self.pick_btn.toggled.connect(self.view.set_pick_mode)
        color_btn = QPushButton("色を選ぶ")
        color_btn.clicked.connect(self._choose_color)
        auto_btn = QPushButton("自動")
        auto_btn.clicked.connect(self._auto_color)
        row = QHBoxLayout()
        for w in (self.bg_swatch, self.pick_btn, color_btn, auto_btn):
            row.addWidget(w)

        self.tol = QSlider(Qt.Horizontal)
        self.tol.setRange(5, 120)
        self.tol.setValue(40)
        self.tol_label = QLabel("40")
        self.tol.valueChanged.connect(lambda v: (self.tol_label.setText(str(v)), self._schedule()))
        tol_row = QHBoxLayout()
        tol_row.addWidget(self.tol)
        tol_row.addWidget(self.tol_label)

        self.holes = QCheckBox("腕と体のすき間なども透明にする")
        self.holes.setChecked(True)
        self.holes.toggled.connect(self._schedule)

        form = QFormLayout()
        form.addRow("背景色", row)
        form.addRow("消す範囲", tol_row)
        form.addRow("", self.holes)
        hint = QLabel("背景が残る → 「消す範囲」を右へ\nキャラが欠ける → 左へ")
        hint.setStyleSheet("color: gray;")
        form.addRow("", hint)
        bg_box.setLayout(form)

        list_box = QGroupBox("見つかったキャラ（チェックしたものを使います）")
        self.list = QListWidget()
        self.list.setIconSize(QSize(56, 80))
        self.list.itemChanged.connect(self._list_changed)
        lhint = QLabel("・画像の枠をクリックでも選べます\n・くっついている時は、画像の上をドラッグして範囲を足せます")
        lhint.setStyleSheet("color: gray;")
        lhint.setWordWrap(True)
        clear_manual = QPushButton("足した範囲を消す")
        clear_manual.clicked.connect(self._clear_manual)
        lv = QVBoxLayout()
        lv.addWidget(self.list)
        lv.addWidget(lhint)
        refine_btn = QPushButton("選んだキャラを手直し…（ブラシ）")
        refine_btn.setToolTip("残った背景を消したり、欠けた所を戻したりできます")
        refine_btn.clicked.connect(self._refine)
        lv.addWidget(refine_btn)
        lv.addWidget(clear_manual)
        list_box.setLayout(lv)

        self.margin = QSpinBox()
        self.margin.setRange(0, 200)
        self.margin.setValue(8)
        self.margin.setSuffix(" px")
        mrow = QHBoxLayout()
        mrow.addWidget(QLabel("まわりの余白"))
        mrow.addWidget(self.margin)
        mrow.addStretch()

        save_btn = QPushButton("PNGで保存だけする…")
        save_btn.clicked.connect(self._save_only)
        self.use_btn = QPushButton("切り出してサムネに置く")
        self.use_btn.setDefault(True)
        self.use_btn.setStyleSheet("font-weight: bold; padding: 8px;")
        self.use_btn.clicked.connect(self._use)
        cancel_btn = QPushButton("やめる")
        cancel_btn.clicked.connect(self.reject)

        side = QVBoxLayout()
        side.addWidget(open_btn)
        side.addWidget(bg_box)
        side.addWidget(list_box, 1)
        side.addLayout(mrow)
        side.addWidget(save_btn)
        side.addWidget(self.use_btn)
        side.addWidget(cancel_btn)
        side_w = QWidget()
        side_w.setLayout(side)
        side_w.setFixedWidth(340)

        lay = QHBoxLayout(self)
        lay.addWidget(self.view, 1)
        lay.addWidget(side_w)

        self._timer = QTimer(self, singleShot=True, interval=150)
        self._timer.timeout.connect(self._recompute)
        self._update_swatch()

        if image_path:
            self.load_image(image_path)

    # ---------- 画像 ----------
    def _open_dialog(self):
        path, _ = QFileDialog.getOpenFileName(
            self, "キャラが並んだ画像を開く", str(Path.home()),
            "画像 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            self.load_image(path)

    def load_image(self, path: str):
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "開けません", f"画像を開けませんでした:\n{path}")
            return
        self._name = Path(path).stem
        self._rgb = qimage_to_rgb(img)
        self._items = []
        self._force = np.zeros(self._rgb.shape[:2], dtype=np.int8)
        self._auto_bg = True
        self._bg = detect_background_color(self._rgb)
        self._auto_holes()
        self._recompute(reset=True)

    # ---------- 背景色 ----------
    def _update_swatch(self):
        c = self._bg or (255, 255, 255)
        self.bg_swatch.setStyleSheet(f"background: rgb{tuple(c)}; border: 1px solid #555;")

    def _pick_color(self, p: QPoint):
        if self._rgb is None:
            return
        h, w = self._rgb.shape[:2]
        x, y = min(max(p.x(), 0), w - 1), min(max(p.y(), 0), h - 1)
        patch = self._rgb[max(0, y - 2):y + 3, max(0, x - 2):x + 3].reshape(-1, 3)
        self._bg = tuple(int(v) for v in np.median(patch, axis=0))
        self._auto_bg = False
        self.pick_btn.setChecked(False)
        self._schedule()

    def _auto_holes(self):
        """背景が白や黒のときは、服や白目も同じ色のことが多いので「すき間も透明」を切っておく"""
        bg = np.array(self._bg, dtype=float)
        plain = np.abs(bg - 255).max() < 40 or bg.max() < 40
        self.holes.blockSignals(True)
        self.holes.setChecked(not plain)
        self.holes.blockSignals(False)
        self.holes.setToolTip("背景が白・黒の画像では、服や白目まで消えないように最初は切ってあります。\n"
                              "すき間が残ったら、手直しブラシで消してください。" if plain else "")

    def _choose_color(self):
        c = QColorDialog.getColor(QColor(*(self._bg or (255, 255, 255))), self, "背景色")
        if c.isValid():
            self._bg = (c.red(), c.green(), c.blue())
            self._auto_bg = False
            self._schedule()

    def _auto_color(self):
        if self._rgb is not None:
            self._bg = detect_background_color(self._rgb)
            self._auto_bg = True
            self._auto_holes()
            self._schedule()

    # ---------- 計算 ----------
    def _settings(self):
        return CutoutSettings(tolerance=float(self.tol.value()), clear_holes=self.holes.isChecked())

    def _schedule(self, *_):
        self._timer.start()

    def _recompute(self, reset=False):
        self._update_swatch()
        if self._rgb is None:
            return
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            self._auto, self._bg, objs = cutout(self._rgb, self._bg, self._settings())
            self._rgba = self._auto
            if self._force.any():   # 手直しを重ねて、もう一度キャラを探す
                self._rgba = apply_force(self._rgb, self._auto, self._force)
                objs = find_objects(self._rgba[:, :, 3].astype(np.float32) / 255.0)
        finally:
            QApplication.restoreOverrideCursor()
        manual = [it for it in self._items if it["manual"]]
        # 前の選び方をできるだけ引きつぐ
        old = {it["box"]: it["on"] for it in self._items if not it["manual"]}
        self._items = []
        for o in objs:
            box = (o.x, o.y, o.w, o.h)
            on = o.likely_character if reset or box not in old else old[box]
            self._items.append({"box": box, "on": on, "manual": False, "obj": o})
        self._items += manual
        self._refresh()

    def _crop(self, it):
        return crop_rgba(self._rgba, it["box"], self.margin.value(), it.get("obj"))

    def _refresh(self):
        self._update_swatch()
        boxes = []
        n = 0
        for it in self._items:
            n += 1
            label = f"{n}" + ("（手）" if it["manual"] else "")
            boxes.append((QRect(*it["box"]), it["on"], label))
        self.view.set_image(rgba_to_qimage(self._rgba) if self._rgba is not None else None, boxes)

        self.list.blockSignals(True)
        self.list.clear()
        for i, it in enumerate(self._items, 1):
            qi = rgba_to_qimage(self._crop(it))
            x, y, w, h = it["box"]
            kind = "ドラッグで足した範囲" if it["manual"] else ("キャラ" if it["on"] else "文字・小物？")
            item = QListWidgetItem(QIcon(QPixmap.fromImage(qi)), f"{i}. {kind}\n{w}×{h}")
            item.setFlags(item.flags() | Qt.ItemIsUserCheckable)
            item.setCheckState(Qt.Checked if it["on"] else Qt.Unchecked)
            self.list.addItem(item)
        self.list.blockSignals(False)
        cnt = sum(it["on"] for it in self._items)
        self.use_btn.setText(f"切り出してサムネに置く（{cnt}体）")

    # ---------- 選ぶ ----------
    def _toggle_box(self, i):
        self._items[i]["on"] = not self._items[i]["on"]
        self._refresh()

    def _list_changed(self, item):
        i = self.list.row(item)
        self._items[i]["on"] = item.checkState() == Qt.Checked
        self._refresh()

    def _add_manual_box(self, r: QRect):
        if self._rgba is None or r.width() < 4 or r.height() < 4:
            return
        self._items.append({"box": (r.x(), r.y(), r.width(), r.height()), "on": True, "manual": True})
        self._refresh()

    def _refine(self):
        if self._rgba is None:
            return
        row = self.list.currentRow()
        if row < 0:
            on = [i for i, it in enumerate(self._items) if it["on"]]
            if not on:
                QMessageBox.information(self, "キャラを選んでください", "一覧で、手直ししたいキャラをクリックしてください。")
                return
            row = on[0]
        box = self._items[row]["box"]
        dlg = RefineDialog(self._rgb, self._auto, self._force, box, self)
        if dlg.exec():
            self._recompute()

    def _clear_manual(self):
        self._items = [it for it in self._items if not it["manual"]]
        self._refresh()

    # ---------- 保存 ----------
    def _write_pngs(self, folder: Path) -> list[str]:
        folder.mkdir(parents=True, exist_ok=True)
        paths = []
        n = 0
        for it in self._items:
            if not it["on"]:
                continue
            n += 1
            path = folder / f"{self._name}_{n}.png"
            k = 2
            while path.exists():
                path = folder / f"{self._name}_{n}_{k}.png"
                k += 1
            rgba_to_qimage(self._crop(it)).save(str(path), "PNG")
            paths.append(str(path))
        return paths

    def _save_only(self):
        if not self._has_selection():
            return
        d = QFileDialog.getExistingDirectory(self, "保存するフォルダ", str(self.save_dir))
        if d:
            paths = self._write_pngs(Path(d))
            QMessageBox.information(self, "保存しました", f"{len(paths)}枚のPNGを保存しました。\n{d}")

    def _use(self):
        if not self._has_selection():
            return
        self._saved = self._write_pngs(self.save_dir)
        self.accept()

    def _has_selection(self):
        if self._rgba is None or not any(it["on"] for it in self._items):
            QMessageBox.information(self, "キャラが選ばれていません", "使うキャラにチェックを入れてください。")
            return False
        return True

    # ---------- かざり窓へ渡す ----------
    def saved_paths(self) -> list[str]:
        """「切り出してサムネに置く」で保存したPNGのパス"""
        return list(self._saved)

    def selected_images(self) -> list[QImage]:
        """選んだキャラを QImage（透明つき）で返す"""
        return [rgba_to_qimage(self._crop(it)) for it in self._items if it["on"]]


if __name__ == "__main__":
    app = QApplication(sys.argv)
    dlg = CutoutDialog(image_path=sys.argv[1] if len(sys.argv) > 1 else None)
    if dlg.exec():
        print("\n".join(dlg.saved_paths()))
