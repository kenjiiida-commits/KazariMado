"""かざり窓（KazariMado）：YouTubeサムネイル作成ソフト"""
from __future__ import annotations

import copy
import hashlib
import json
import sys
import time
from pathlib import Path

from PySide6.QtCore import QRectF, QSize, QStandardPaths, Qt, QTimer, QUrl
from PySide6.QtGui import (
    QAction, QBrush, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QDockWidget, QFileDialog, QFontComboBox, QFormLayout,
    QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsScene, QGraphicsView, QGridLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QStackedWidget, QToolBar,
    QToolButton, QVBoxLayout, QWidget, QDialog, QScrollArea,
)

from . import __version__
from .cutout_dialog import CutoutDialog
from .items import (
    CANVAS_H, CANVAS_W, EFFECTS, EffectItem, ImageItem, KazariItem, TextItem, item_from_dict,
)
from .phone_preview import PhonePreviewDialog
from .video_frame import VideoFrameDialog

APP = "kazari-mado"
DATA = Path.home() / ".local" / "share" / APP
ASSETS = DATA / "assets"
TEMPLATES = DATA / "templates"
PICS = Path(QStandardPaths.writableLocation(QStandardPaths.PicturesLocation) or Path.home() / "Pictures") / "かざり窓"
TANA = PICS / "素材棚"

TEXT_PRESETS = [
    ("黄＋黒ふち", "#ffeb3b", "#000000", 10, "#ffffff", 0),
    ("白＋赤ふち", "#ffffff", "#e53935", 10, "#ffffff", 0),
    ("赤＋白＋黒", "#ff1744", "#ffffff", 9, "#000000", 6),
    ("白＋黒＋黄", "#ffffff", "#000000", 9, "#ffd600", 7),
    ("水色＋紺ふち", "#80d8ff", "#0d2b6b", 10, "#ffffff", 0),
    ("黒＋白ふち", "#111111", "#ffffff", 10, "#000000", 0),
]


def import_asset(img: QImage) -> str:
    """画像を かざり窓の保管場所にコピー（テンプレートが元ファイルに左右されないように）"""
    ASSETS.mkdir(parents=True, exist_ok=True)
    img = img.convertToFormat(QImage.Format_ARGB32)
    h = hashlib.sha1(bytes(img.constBits())[: 4 * 1024 * 1024] + f"{img.width()}x{img.height()}".encode()).hexdigest()[:16]
    path = ASSETS / f"{h}.png"
    if not path.exists():
        img.save(str(path), "PNG")
    return str(path)


# ------------------------------------------------------------
# 小さな部品
# ------------------------------------------------------------
class ColorButton(QPushButton):
    def __init__(self, color="#ffffff", on_change=None):
        super().__init__()
        self.setFixedSize(56, 26)
        self.on_change = on_change
        self.set_color(QColor(color))
        self.clicked.connect(self._pick)

    def set_color(self, c: QColor):
        self.color = QColor(c)
        self.setStyleSheet(f"background:{self.color.name()}; border:1px solid #555; border-radius:4px;")

    def _pick(self):
        c = QColorDialog.getColor(self.color, self, "色を選ぶ")
        if c.isValid():
            self.set_color(c)
            if self.on_change:
                self.on_change(c)


def slider(lo, hi, val):
    s = QSlider(Qt.Horizontal)
    s.setRange(lo, hi)
    s.setValue(val)
    return s


class CanvasView(QGraphicsView):
    def __init__(self, scene, win):
        super().__init__(scene)
        self.win = win
        self.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.setBackgroundBrush(QColor(55, 58, 64))
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setAcceptDrops(True)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.fitInView(QRectF(-10, -10, CANVAS_W + 20, CANVAS_H + 20), Qt.KeepAspectRatio)

    def mouseReleaseEvent(self, e):
        super().mouseReleaseEvent(e)
        self.win.mark_changed()

    def wheelEvent(self, e):
        it = self.win.current()
        if it and e.modifiers() & Qt.ControlModifier:
            f = 1.06 if e.angleDelta().y() > 0 else 1 / 1.06
            it.setScale(max(0.05, min(5, it.scale() * f)))
            self.win.load_props()
            self.win.mark_changed(delay=True)
        else:
            super().wheelEvent(e)

    def dragEnterEvent(self, e):
        if e.mimeData().hasUrls():
            e.acceptProposedAction()

    dragMoveEvent = dragEnterEvent

    def dropEvent(self, e):
        for url in e.mimeData().urls():
            p = url.toLocalFile()
            if p.lower().endswith((".png", ".jpg", ".jpeg", ".webp", ".bmp")):
                self.win.add_image(p)


class TemplateDialog(QDialog):
    def __init__(self, parent=None):
        super().__init__(parent)
        self.setWindowTitle("テンプレートから作る")
        self.resize(760, 520)
        self.chosen = None
        self.list = QListWidget()
        self.list.setViewMode(QListWidget.IconMode)
        self.list.setIconSize(QSize(224, 126))
        self.list.setResizeMode(QListWidget.Adjust)
        self.list.setSpacing(8)
        self.list.itemDoubleClicked.connect(lambda _: self._ok())
        ok = QPushButton("これを使う")
        ok.clicked.connect(self._ok)
        rm = QPushButton("削除")
        rm.clicked.connect(self._remove)
        cancel = QPushButton("やめる")
        cancel.clicked.connect(self.reject)
        row = QHBoxLayout()
        row.addWidget(rm)
        row.addStretch()
        row.addWidget(cancel)
        row.addWidget(ok)
        lay = QVBoxLayout(self)
        lay.addWidget(self.list)
        lay.addLayout(row)
        self._fill()

    def _fill(self):
        self.list.clear()
        files = sorted(TEMPLATES.glob("*.kazari"), key=lambda p: p.stat().st_mtime, reverse=True)
        for f in files:
            icon = QIcon(str(f.with_suffix(".png"))) if f.with_suffix(".png").exists() else QIcon()
            it = QListWidgetItem(icon, f.stem)
            it.setData(Qt.UserRole, str(f))
            self.list.addItem(it)
        if not files:
            self.list.addItem("（まだテンプレートがありません。作ったサムネを「テンプレート保存」で残せます）")

    def _ok(self):
        it = self.list.currentItem()
        if it and it.data(Qt.UserRole):
            self.chosen = it.data(Qt.UserRole)
            self.accept()

    def _remove(self):
        it = self.list.currentItem()
        if it and it.data(Qt.UserRole):
            if QMessageBox.question(self, "削除", f"テンプレート「{it.text()}」を消しますか？") == QMessageBox.Yes:
                p = Path(it.data(Qt.UserRole))
                p.unlink(missing_ok=True)
                p.with_suffix(".png").unlink(missing_ok=True)
                self._fill()


# ------------------------------------------------------------
# メイン画面
# ------------------------------------------------------------
class MainWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle(f"かざり窓 v{__version__}")
        self.resize(1500, 900)
        for d in (ASSETS, TEMPLATES, TANA):
            d.mkdir(parents=True, exist_ok=True)

        # キャンバス
        self.scene = QGraphicsScene(0, 0, CANVAS_W, CANVAS_H)
        self._live: list[KazariItem] = []   # 置いた部品（Python側でも持っておく。消えないように）
        self.bg_color = QColor("#2b6cb0")
        self.bg_path = ""
        self.bg_dim = 0
        self.bg_rect = QGraphicsRectItem(0, 0, CANVAS_W, CANVAS_H)
        self.bg_rect.setZValue(-3000)
        self.bg_rect.setPen(Qt.NoPen)
        self.bg_pix = QGraphicsPixmapItem()
        self.bg_pix.setZValue(-2999)
        self.bg_pix.setTransformationMode(Qt.SmoothTransformation)
        self.dim_rect = QGraphicsRectItem(0, 0, CANVAS_W, CANVAS_H)
        self.dim_rect.setZValue(-2998)
        self.dim_rect.setPen(Qt.NoPen)
        for it in (self.bg_rect, self.bg_pix, self.dim_rect):
            self.scene.addItem(it)
        self.view = CanvasView(self.scene, self)
        self.setCentralWidget(self.view)
        self.scene.selectionChanged.connect(self.load_props)

        self._build_toolbar()
        self._build_props()
        self._build_tana()
        self._build_shortcuts()

        self.history: list[str] = []
        self.hidx = -1
        self._change_timer = QTimer(self, singleShot=True, interval=500)
        self._change_timer.timeout.connect(self.snapshot)
        self._img_timer = QTimer(self, singleShot=True, interval=150)
        self._img_timer.timeout.connect(self._apply_image_props)

        self.apply_background()
        self.statusBar().showMessage("「文字」「キャラ画像」「キャラ切り出し」から始めましょう。Ctrl+ホイールで大きさ、Deleteで削除。")
        self.snapshot()

    # ---------------- ツールバー ----------------
    def _build_toolbar(self):
        tb = QToolBar("道具")
        tb.setToolButtonStyle(Qt.ToolButtonTextOnly)
        tb.setMovable(False)
        tb.setStyleSheet("QToolButton { padding: 6px 10px; font-size: 14px; }")
        self.addToolBar(tb)

        def act(text, fn, tip=""):
            a = QAction(text, self)
            a.triggered.connect(fn)
            a.setToolTip(tip or text)
            tb.addAction(a)
            return a

        act("新規", self.new_canvas)
        act("テンプレートから", self.open_template)
        act("テンプレート保存", self.save_template, "今のサムネを型として保存（Ctrl+S）")
        tb.addSeparator()
        act("文字", self.add_text)
        act("キャラ画像", self.pick_image)
        act("キャラ切り出し", self.open_cutout, "キャラが並んだ画像から1体ずつ切り出して背景を透明に")
        eff = QToolButton()
        eff.setText("効果パーツ ▾")
        eff.setPopupMode(QToolButton.InstantPopup)
        m = QMenu(eff)
        for key, name in EFFECTS.items():
            m.addAction(name, lambda k=key: self.add_effect(k))
        eff.setMenu(m)
        tb.addWidget(eff)
        tb.addSeparator()
        act("スマホで確認", self.phone_preview)
        act("PNGで書き出し", self.export_png, "1280×720で保存（Ctrl+E）")
        tb.addSeparator()
        act("使い方", self.show_help)

    def _build_shortcuts(self):
        for keys, fn in (
            (QKeySequence.Delete, self.delete_selected),
            (QKeySequence.Undo, self.undo),
            (QKeySequence.Redo, self.redo),
            ("Ctrl+Shift+Z", self.redo),
            ("Ctrl+D", self.duplicate),
            ("Ctrl+S", self.save_template),
            ("Ctrl+E", self.export_png),
        ):
            a = QAction(self)
            a.setShortcut(QKeySequence(keys))
            a.triggered.connect(fn)
            self.addAction(a)

    # ---------------- 右：設定パネル ----------------
    def _build_props(self):
        dock = QDockWidget("設定", self)
        dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        w = QWidget()
        lay = QVBoxLayout(w)

        # 背景
        bg = QGroupBox("背景")
        f = QFormLayout(bg)
        self.bg_color_btn = ColorButton(self.bg_color.name(), self._bg_color_changed)
        b1 = QPushButton("画像…")
        b1.clicked.connect(self.pick_background)
        b2 = QPushButton("動画から…")
        b2.clicked.connect(self.background_from_video)
        b3 = QPushButton("画像を外す")
        b3.clicked.connect(self.clear_background_image)
        row = QHBoxLayout()
        row.addWidget(self.bg_color_btn)
        row.addWidget(b1)
        row.addWidget(b2)
        f.addRow("色・画像", row)
        f.addRow("", b3)
        self.dim = slider(0, 80, 0)
        self.dim.valueChanged.connect(self._bg_dim_changed)
        f.addRow("背景を暗く", self.dim)
        lay.addWidget(bg)

        # 選んだもの
        self.stack = QStackedWidget()
        hint = QLabel("サムネの上の文字・キャラ・効果パーツを\nクリックすると、ここで設定できます。")
        hint.setStyleSheet("color: gray;")
        hint.setAlignment(Qt.AlignCenter)
        self.stack.addWidget(hint)
        self.stack.addWidget(self._text_page())
        self.stack.addWidget(self._image_page())
        self.stack.addWidget(self._effect_page())
        lay.addWidget(self.stack)

        # 共通
        self.common = QGroupBox("配置")
        g = QFormLayout(self.common)
        self.scale_s = slider(5, 400, 100)
        self.scale_s.valueChanged.connect(self._common_changed)
        self.rot_s = slider(-180, 180, 0)
        self.rot_s.valueChanged.connect(self._common_changed)
        self.shadow_c = QCheckBox("影をつける")
        self.shadow_c.toggled.connect(self._common_changed)
        g.addRow("大きさ", self.scale_s)
        g.addRow("回転", self.rot_s)
        g.addRow("", self.shadow_c)
        grid = QGridLayout()
        for i, (t, fn) in enumerate((("前へ", lambda: self.raise_lower(1)), ("後ろへ", lambda: self.raise_lower(-1)),
                                      ("複製", self.duplicate), ("削除", self.delete_selected),
                                      ("素材棚に入れる", self.put_to_tana), ("中央へ", self.center_selected))):
            b = QPushButton(t)
            b.clicked.connect(fn)
            grid.addWidget(b, i // 2, i % 2)
        g.addRow(grid)
        lay.addWidget(self.common)
        lay.addStretch()

        sc = QScrollArea()
        sc.setWidget(w)
        sc.setWidgetResizable(True)
        sc.setMinimumWidth(360)
        dock.setWidget(sc)
        self.addDockWidget(Qt.RightDockWidgetArea, dock)

    def _text_page(self):
        box = QGroupBox("文字")
        f = QFormLayout(box)
        self.t_text = QPlainTextEdit()
        self.t_text.setFixedHeight(70)
        self.t_text.textChanged.connect(self._text_changed)
        self.t_font = QFontComboBox()
        self.t_font.currentFontChanged.connect(self._text_changed)
        self.t_size = QSpinBox()
        self.t_size.setRange(10, 500)
        self.t_size.valueChanged.connect(self._text_changed)
        self.t_bold = QCheckBox("太字")
        self.t_bold.toggled.connect(self._text_changed)
        srow = QHBoxLayout()
        srow.addWidget(self.t_size)
        srow.addWidget(self.t_bold)
        self.t_fill = ColorButton("#ffeb3b", lambda _: self._text_changed())
        self.t_l1 = ColorButton("#000000", lambda _: self._text_changed())
        self.t_w1 = slider(0, 40, 10)
        self.t_w1.valueChanged.connect(self._text_changed)
        self.t_l2 = ColorButton("#ffffff", lambda _: self._text_changed())
        self.t_w2 = slider(0, 40, 0)
        self.t_w2.valueChanged.connect(self._text_changed)
        r1 = QHBoxLayout(); r1.addWidget(self.t_l1); r1.addWidget(self.t_w1)
        r2 = QHBoxLayout(); r2.addWidget(self.t_l2); r2.addWidget(self.t_w2)
        f.addRow("文字", self.t_text)
        f.addRow("書体", self.t_font)
        f.addRow("大きさ", srow)
        f.addRow("文字の色", self.t_fill)
        f.addRow("ふち（内）", r1)
        f.addRow("ふち（外）", r2)
        pre = QGridLayout()
        for i, p in enumerate(TEXT_PRESETS):
            b = QPushButton(p[0])
            b.setStyleSheet(f"background:{p[1]}; color:{p[2] if p[1] != '#ffffff' else '#000'}; font-weight:bold;")
            b.clicked.connect(lambda _=False, p=p: self._text_preset(p))
            pre.addWidget(b, i // 3, i % 3)
        f.addRow("おすすめ", pre)
        return box

    def _image_page(self):
        box = QGroupBox("キャラ画像")
        f = QFormLayout(box)
        self.i_w = slider(0, 40, 0)
        self.i_w.valueChanged.connect(lambda _: self._img_timer.start())
        self.i_color = ColorButton("#ffffff", lambda _: self._img_timer.start())
        self.i_flip = QCheckBox("左右反転")
        self.i_flip.toggled.connect(lambda _: self._img_timer.start())
        r = QHBoxLayout(); r.addWidget(self.i_color); r.addWidget(self.i_w)
        f.addRow("縁取り", r)
        f.addRow("", self.i_flip)
        tip = QLabel("白い太めの縁＋影で、キャラがぐっと目立ちます")
        tip.setStyleSheet("color: gray;")
        tip.setWordWrap(True)
        f.addRow(tip)
        return box

    def _effect_page(self):
        box = QGroupBox("効果パーツ")
        f = QFormLayout(box)
        self.e_color = ColorButton("#000000", lambda _: self._effect_changed())
        self.e_w = slider(20, 2600, 300)
        self.e_w.valueChanged.connect(self._effect_changed)
        self.e_h = slider(20, 1500, 200)
        self.e_h.valueChanged.connect(self._effect_changed)
        self.e_amount = slider(1, 300, 90)
        self.e_amount.valueChanged.connect(self._effect_changed)
        self.e_inner = slider(5, 95, 55)
        self.e_inner.valueChanged.connect(self._effect_changed)
        self.e_amount_label = QLabel("線の数")
        self.e_inner_label = QLabel("中心の空き")
        self.e_reseed = QPushButton("線をばらけ直す")
        self.e_reseed.clicked.connect(self._reseed)
        f.addRow("色", self.e_color)
        f.addRow("横", self.e_w)
        f.addRow("縦", self.e_h)
        f.addRow(self.e_amount_label, self.e_amount)
        f.addRow(self.e_inner_label, self.e_inner)
        f.addRow("", self.e_reseed)
        return box

    # ---------------- 左：素材棚 ----------------
    def _build_tana(self):
        dock = QDockWidget("素材棚", self)
        dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        w = QWidget()
        lay = QVBoxLayout(w)
        self.tana = QListWidget()
        self.tana.setViewMode(QListWidget.IconMode)
        self.tana.setIconSize(QSize(96, 96))
        self.tana.setResizeMode(QListWidget.Adjust)
        self.tana.setSpacing(4)
        self.tana.setMovement(QListWidget.Static)
        self.tana.itemDoubleClicked.connect(self._tana_use)
        put = QPushButton("サムネに置く")
        put.clicked.connect(lambda: self._tana_use(self.tana.currentItem()))
        rm = QPushButton("棚から消す")
        rm.clicked.connect(self._tana_remove)
        op = QPushButton("フォルダを開く")
        op.clicked.connect(lambda: QDesktopServices.openUrl(QUrl.fromLocalFile(str(TANA))))
        note = QLabel("切り出したキャラはここに自動で入ります。\nダブルクリックでサムネに置けます。")
        note.setStyleSheet("color: gray;")
        lay.addWidget(self.tana, 1)
        lay.addWidget(note)
        r = QHBoxLayout(); r.addWidget(put); r.addWidget(rm)
        lay.addLayout(r)
        lay.addWidget(op)
        w.setMinimumWidth(250)
        dock.setWidget(w)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.refresh_tana()

    def refresh_tana(self):
        self.tana.clear()
        files = sorted((p for p in TANA.rglob("*") if p.suffix.lower() in (".png", ".webp", ".jpg", ".jpeg")),
                       key=lambda p: p.stat().st_mtime, reverse=True)
        for p in files:
            pm = QPixmap(str(p)).scaled(96, 96, Qt.KeepAspectRatio, Qt.SmoothTransformation)
            it = QListWidgetItem(QIcon(pm), p.stem[:12])
            it.setData(Qt.UserRole, str(p))
            it.setToolTip(str(p.relative_to(TANA)))
            self.tana.addItem(it)

    def _tana_use(self, it):
        if it:
            self.add_image(it.data(Qt.UserRole))

    def _tana_remove(self):
        it = self.tana.currentItem()
        if not it:
            return
        p = Path(it.data(Qt.UserRole))
        if QMessageBox.question(self, "棚から消す", f"「{p.name}」を素材棚から消しますか？\n（ゴミ箱に移します）") == QMessageBox.Yes:
            from PySide6.QtCore import QFile
            if not QFile.moveToTrash(str(p)):
                p.unlink(missing_ok=True)
            self.refresh_tana()

    def put_to_tana(self):
        it = self.current()
        if not it:
            return
        img = self.render_item(it)
        sub = {"text": "文字", "image": "キャラ", "effect": "効果"}[it.kind]
        name, ok = QInputDialog.getText(self, "素材棚に入れる", "名前", text=f"{sub}_{time.strftime('%m%d_%H%M%S')}")
        if not ok or not name.strip():
            return
        d = TANA / sub
        d.mkdir(parents=True, exist_ok=True)
        img.save(str(d / f"{name.strip()}.png"), "PNG")
        self.refresh_tana()
        self.statusBar().showMessage(f"素材棚に入れました: {name}", 4000)

    # ---------------- 選択と設定の読み書き ----------------
    def current(self) -> KazariItem | None:
        try:
            sel = [i for i in self._live if i.isSelected()]
        except RuntimeError:  # 終了中
            return None
        return sel[0] if sel else None

    def closeEvent(self, e):
        try:
            self.scene.selectionChanged.disconnect(self.load_props)
        except Exception:
            pass
        super().closeEvent(e)

    def load_props(self):
        it = self.current()
        self._loading = True
        try:
            self.common.setEnabled(it is not None)
            if it is None:
                self.stack.setCurrentIndex(0)
                return
            self.scale_s.setValue(int(round(it.scale() * 100)))
            r = it.rotation()
            self.rot_s.setValue(int(((r + 180) % 360) - 180))
            self.shadow_c.setChecked(it.shadow)
            if isinstance(it, TextItem):
                self.stack.setCurrentIndex(1)
                if self.t_text.toPlainText() != it.text:
                    self.t_text.setPlainText(it.text)
                self.t_font.setCurrentFont(QFont(it.family))
                self.t_size.setValue(int(it.size))
                self.t_bold.setChecked(it.bold)
                self.t_fill.set_color(it.fill)
                self.t_l1.set_color(it.line1)
                self.t_w1.setValue(int(it.width1))
                self.t_l2.set_color(it.line2)
                self.t_w2.setValue(int(it.width2))
            elif isinstance(it, ImageItem):
                self.stack.setCurrentIndex(2)
                self.i_w.setValue(int(it.outline))
                self.i_color.set_color(it.outline_color)
                self.i_flip.setChecked(it.flip)
            elif isinstance(it, EffectItem):
                self.stack.setCurrentIndex(3)
                self.e_color.set_color(it.color)
                self.e_w.setValue(int(it.w))
                self.e_h.setValue(int(it.h))
                self.e_amount.setValue(int(it.amount))
                self.e_inner.setValue(int(it.inner))
                shu = it.effect == "shuchusen"
                self.e_amount.setVisible(it.effect in ("shuchusen", "maru"))
                self.e_amount_label.setVisible(it.effect in ("shuchusen", "maru"))
                self.e_amount_label.setText("線の数" if shu else "線の太さ")
                for wdg in (self.e_inner, self.e_inner_label, self.e_reseed):
                    wdg.setVisible(shu)
        finally:
            self._loading = False

    def _common_changed(self, *_):
        it = self.current()
        if getattr(self, "_loading", False) or not it:
            return
        it.setTransformOriginPoint(0, 0)
        it.setScale(self.scale_s.value() / 100)
        it.setRotation(self.rot_s.value())
        if it.shadow != self.shadow_c.isChecked():
            it.set_shadow(self.shadow_c.isChecked())
        self.mark_changed(delay=True)

    def _text_changed(self, *_):
        it = self.current()
        if getattr(self, "_loading", False) or not isinstance(it, TextItem):
            return
        it.text = self.t_text.toPlainText()
        it.family = self.t_font.currentFont().family()
        it.size = self.t_size.value()
        it.bold = self.t_bold.isChecked()
        it.fill = self.t_fill.color
        it.line1, it.width1 = self.t_l1.color, self.t_w1.value()
        it.line2, it.width2 = self.t_l2.color, self.t_w2.value()
        it.rebuild()
        self.mark_changed(delay=True)

    def _text_preset(self, p):
        it = self.current()
        if not isinstance(it, TextItem):
            return
        _, fill, l1, w1, l2, w2 = p
        it.fill, it.line1, it.width1, it.line2, it.width2 = QColor(fill), QColor(l1), w1, QColor(l2), w2
        it.rebuild()
        self.load_props()
        self.mark_changed()

    def _apply_image_props(self):
        it = self.current()
        if getattr(self, "_loading", False) or not isinstance(it, ImageItem):
            return
        it.outline = self.i_w.value()
        it.outline_color = self.i_color.color
        it.flip = self.i_flip.isChecked()
        it.rebuild()
        self.mark_changed(delay=True)

    def _effect_changed(self, *_):
        it = self.current()
        if getattr(self, "_loading", False) or not isinstance(it, EffectItem):
            return
        it.color = self.e_color.color
        it.amount = self.e_amount.value()
        it.inner = self.e_inner.value()
        it.set_size(self.e_w.value(), self.e_h.value())
        self.mark_changed(delay=True)

    def _reseed(self):
        it = self.current()
        if isinstance(it, EffectItem):
            import random
            it.seed = random.randint(1, 10_000)
            it.update()
            self.mark_changed()

    # ---------------- 追加・削除 ----------------
    def _place(self, it: KazariItem, select=True):
        top = max([i.zValue() for i in self.items()] + [0])
        if it.zValue() == 0:
            it.setZValue(top + 1)
        self._add_to_scene(it)
        if select:
            self.scene.clearSelection()
            it.setSelected(True)
        self.mark_changed()

    def items(self) -> list[KazariItem]:
        return list(self._live)

    def _add_to_scene(self, it: KazariItem):
        self._live.append(it)
        self.scene.addItem(it)

    def _remove_from_scene(self, it: KazariItem):
        self.scene.removeItem(it)
        if it in self._live:
            self._live.remove(it)

    def add_text(self):
        it = TextItem("ここに文字")
        it.setPos(CANVAS_W / 2, CANVAS_H * 0.2)
        self._place(it)
        self.t_text.setFocus()
        self.t_text.selectAll()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "キャラ画像を選ぶ", str(TANA),
                                              "画像 (*.png *.webp *.jpg *.jpeg *.bmp)")
        if path:
            self.add_image(path)

    def add_image(self, path: str, pos=None):
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "開けません", f"画像を開けませんでした:\n{path}")
            return
        it = ImageItem(import_asset(img))
        h = it.boundingRect().height()
        if h > CANVAS_H * 0.85:
            it.setScale(CANVAS_H * 0.85 / h)
        it.setPos(*(pos or (CANVAS_W * 0.75, CANVAS_H * 0.55)))
        self._place(it)
        return it

    def add_effect(self, key):
        it = EffectItem(key)
        it.setPos(CANVAS_W / 2, CANVAS_H / 2)
        if key == "shuchusen":
            it.setZValue(0.5)  # 集中線はキャラや文字の後ろ
            self._add_to_scene(it)
            self.scene.clearSelection()
            it.setSelected(True)
            self.mark_changed()
        else:
            self._place(it)

    def delete_selected(self):
        if self.focusWidget() in (self.t_text,):
            return
        for it in [i for i in self._live if i.isSelected()]:
            self._remove_from_scene(it)
        self.mark_changed()

    def duplicate(self):
        it = self.current()
        if not it:
            return
        d = it.to_dict()
        d["x"] += 30
        d["y"] += 30
        d["z"] = 0
        new = item_from_dict(d)
        self._place(new)

    def raise_lower(self, direction):
        it = self.current()
        if not it:
            return
        others = sorted((i for i in self.items() if i is not it), key=lambda i: i.zValue())
        if direction > 0:
            it.setZValue((others[-1].zValue() + 1) if others else 1)
        else:
            it.setZValue((others[0].zValue() - 1) if others else -1)
        self.mark_changed()

    def center_selected(self):
        it = self.current()
        if it:
            it.setPos(CANVAS_W / 2, CANVAS_H / 2)
            self.mark_changed()

    # ---------------- 背景 ----------------
    def apply_background(self):
        self.bg_rect.setBrush(self.bg_color)
        if self.bg_path and Path(self.bg_path).exists():
            pm = QPixmap(self.bg_path)
            # 1280×720 をすき間なく覆う（はみ出しは中央で切る）
            s = max(CANVAS_W / pm.width(), CANVAS_H / pm.height())
            pm = pm.scaled(int(pm.width() * s + 0.5), int(pm.height() * s + 0.5),
                           Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
            self.bg_pix.setPixmap(pm)
            self.bg_pix.setPos((CANVAS_W - pm.width()) / 2, (CANVAS_H - pm.height()) / 2)
            self.bg_pix.setVisible(True)
        else:
            self.bg_pix.setVisible(False)
        self.dim_rect.setBrush(QColor(0, 0, 0, int(self.bg_dim * 2.55)))
        self.bg_color_btn.set_color(self.bg_color)
        self.dim.blockSignals(True)
        self.dim.setValue(self.bg_dim)
        self.dim.blockSignals(False)

    def _bg_color_changed(self, c):
        self.bg_color = QColor(c)
        self.apply_background()
        self.mark_changed()

    def _bg_dim_changed(self, v):
        self.bg_dim = v
        self.apply_background()
        self.mark_changed(delay=True)

    def pick_background(self):
        path, _ = QFileDialog.getOpenFileName(self, "背景画像を選ぶ", str(Path.home()),
                                              "画像 (*.png *.jpg *.jpeg *.webp *.bmp)")
        if path:
            img = QImage(path)
            if img.isNull():
                return
            self.bg_path = import_asset(img)
            self.apply_background()
            self.mark_changed()

    def background_from_video(self):
        dlg = VideoFrameDialog(self)
        if dlg.exec() and dlg.result_image is not None:
            self.bg_path = import_asset(dlg.result_image)
            self.apply_background()
            self.mark_changed()

    def clear_background_image(self):
        self.bg_path = ""
        self.apply_background()
        self.mark_changed()

    # ---------------- 切り出し ----------------
    def open_cutout(self):
        dlg = CutoutDialog(self, save_dir=TANA / "キャラ")
        if dlg.exec():
            paths = dlg.saved_paths()
            for i, p in enumerate(paths):
                x = CANVAS_W * (i + 1) / (len(paths) + 1)
                self.add_image(p, (x, CANVAS_H * 0.55))
            self.refresh_tana()
            self.statusBar().showMessage(f"{len(paths)}体を切り出して置きました（素材棚にも入っています）", 6000)

    # ---------------- 保存・書き出し ----------------
    def state(self) -> dict:
        items = sorted(self.items(), key=lambda i: i.zValue())
        return {"app": "kazari-mado", "version": 1,
                "bg": {"color": self.bg_color.name(), "path": self.bg_path, "dim": self.bg_dim},
                "items": [i.to_dict() for i in items]}

    def set_state(self, d: dict):
        self.scene.clearSelection()
        for it in self.items():
            self._remove_from_scene(it)
        bg = d.get("bg", {})
        self.bg_color = QColor(bg.get("color", "#2b6cb0"))
        self.bg_path = bg.get("path", "")
        self.bg_dim = bg.get("dim", 0)
        self.apply_background()
        for idata in d.get("items", []):
            try:
                self._add_to_scene(item_from_dict(idata))
            except Exception as e:  # 1つ壊れていても他は読む
                print("読めなかった部品:", e, file=sys.stderr)
        self.load_props()

    def render(self, size=(CANVAS_W, CANVAS_H)) -> QImage:
        sel = [i for i in self._live if i.isSelected()]
        self.scene.clearSelection()
        img = QImage(size[0], size[1], QImage.Format_ARGB32)
        img.fill(Qt.black)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.scene.render(p, QRectF(0, 0, size[0], size[1]), QRectF(0, 0, CANVAS_W, CANVAS_H))
        p.end()
        for s in sel:
            s.setSelected(True)
        return img

    def render_item(self, item: KazariItem) -> QImage:
        """1つの部品だけを透明背景で画像にする"""
        hidden = [i for i in self._live + [self.bg_rect, self.bg_pix, self.dim_rect] if i is not item and i.isVisible()]
        for i in hidden:
            i.setVisible(False)
        was = item.isSelected()
        item.setSelected(False)
        r = item.sceneBoundingRect().adjusted(-30, -30, 30, 30)
        img = QImage(max(1, int(r.width())), max(1, int(r.height())), QImage.Format_ARGB32)
        img.fill(Qt.transparent)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform)
        self.scene.render(p, QRectF(img.rect()), r)
        p.end()
        for i in hidden:
            i.setVisible(True)
        item.setSelected(was)
        return img

    def export_png(self):
        PICS.mkdir(parents=True, exist_ok=True)
        default = PICS / f"サムネ_{time.strftime('%Y%m%d_%H%M')}.png"
        path, _ = QFileDialog.getSaveFileName(self, "サムネを書き出す", str(default), "PNG (*.png);;JPEG (*.jpg)")
        if not path:
            return
        img = self.render()
        if path.lower().endswith((".jpg", ".jpeg")):
            img.convertToFormat(QImage.Format_RGB888).save(path, "JPG", 92)
        else:
            if not path.lower().endswith(".png"):
                path += ".png"
            img.save(path, "PNG")
        self.statusBar().showMessage(f"書き出しました: {path}", 6000)

    def save_template(self):
        name, ok = QInputDialog.getText(self, "テンプレート保存", "テンプレートの名前（例: 窓シリーズ紹介）")
        if not ok or not name.strip():
            return
        safe = "".join(c for c in name.strip() if c not in '/\\:*?"<>|')
        path = TEMPLATES / f"{safe}.kazari"
        if path.exists() and QMessageBox.question(self, "上書き", f"「{safe}」はもうあります。上書きしますか？") != QMessageBox.Yes:
            return
        path.write_text(json.dumps(self.state(), ensure_ascii=False, indent=1), encoding="utf-8")
        self.render((480, 270)).save(str(path.with_suffix(".png")), "PNG")
        self.statusBar().showMessage(f"テンプレート「{safe}」を保存しました", 5000)

    def open_template(self):
        dlg = TemplateDialog(self)
        if dlg.exec() and dlg.chosen:
            self.load_file(dlg.chosen)

    def load_file(self, path):
        try:
            d = json.loads(Path(path).read_text(encoding="utf-8"))
        except Exception as e:
            QMessageBox.warning(self, "開けません", f"読み込めませんでした:\n{e}")
            return
        self.set_state(d)
        self.mark_changed()

    def new_canvas(self):
        if self.items() and QMessageBox.question(self, "新規", "今のサムネを消して、新しく始めますか？") != QMessageBox.Yes:
            return
        self.set_state({})
        self.mark_changed()

    def phone_preview(self):
        PhonePreviewDialog(self.render(), parent=self).exec()

    # ---------------- 元に戻す ----------------
    def mark_changed(self, delay=False):
        if delay:
            self._change_timer.start()
        else:
            self.snapshot()

    def snapshot(self):
        s = json.dumps(self.state(), ensure_ascii=False, sort_keys=True)
        if self.hidx >= 0 and self.history[self.hidx] == s:
            return
        del self.history[self.hidx + 1:]
        self.history.append(s)
        self.history = self.history[-100:]
        self.hidx = len(self.history) - 1

    def _restore(self):
        self.set_state(json.loads(self.history[self.hidx]))

    def undo(self):
        if self.focusWidget() is self.t_text:
            self.t_text.undo()
            return
        self.snapshot()
        if self.hidx > 0:
            self.hidx -= 1
            self._restore()

    def redo(self):
        if self.hidx < len(self.history) - 1:
            self.hidx += 1
            self._restore()

    # ---------------- 使い方 ----------------
    def show_help(self):
        QMessageBox.information(self, "かざり窓の使い方", (
            "■ サムネを作る流れ\n"
            "1. 右の「背景」で色・画像・動画の1場面を選ぶ\n"
            "2. 「文字」で文字を置き、右の「おすすめ」で色を選ぶ\n"
            "3. 「キャラ切り出し」で、ずんだもん等が並んだ画像から1体ずつ切り出す\n"
            "4. キャラを選んで「縁取り」と「影をつける」で目立たせる\n"
            "5. 「効果パーツ」で集中線や！マークを足す\n"
            "6. 「スマホで確認」で小さくても読めるか見る\n"
            "7. 「PNGで書き出し」で完成（1280×720）\n\n"
            "■ 操作\n"
            "・ドラッグで移動、Ctrl＋ホイールで大きさ\n"
            "・Delete で削除、Ctrl+Z で元に戻す、Ctrl+D で複製\n"
            "・画像ファイルをサムネの上へドラッグしても置けます\n\n"
            "■ 保存場所\n"
            f"・書き出し: {PICS}\n"
            f"・素材棚: {TANA}"))


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setDesktopFileName(APP)
    app.setWindowIcon(QIcon.fromTheme(APP))
    w = MainWindow()
    for a in sys.argv[1:]:
        if a.endswith(".kazari"):
            w.load_file(a)
        elif a.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            w.add_image(a)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
