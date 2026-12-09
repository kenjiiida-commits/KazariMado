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
    QAction, QBrush, QColor, QDesktopServices, QFont, QIcon, QImage, QKeySequence, QPainter, QPen,
    QPixmap,
)
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QColorDialog, QDockWidget, QFileDialog, QFontComboBox, QFormLayout,
    QGraphicsLineItem, QGraphicsPixmapItem, QGraphicsRectItem, QGraphicsSimpleTextItem, QGraphicsScene, QGraphicsView, QGridLayout, QGroupBox,
    QHBoxLayout, QInputDialog, QLabel, QListWidget, QListWidgetItem, QMainWindow, QMenu,
    QMessageBox, QPlainTextEdit, QPushButton, QSlider, QSpinBox, QStackedWidget, QToolBar,
    QToolButton, QVBoxLayout, QWidget, QComboBox, QDialog, QScrollArea, QTreeWidget, QTreeWidgetItem,
    QHeaderView,
)

from . import __version__
from .cutout_dialog import CutoutDialog
from .items import (
    CANVAS_H, CANVAS_W, EFFECTS, EffectItem, ImageItem, KazariItem, TextItem, item_from_dict,
)
from .phone_preview import PhonePreviewDialog
from .psd_dialog import PsdPoseDialog, is_psd, last_state, load_psd, remember_state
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
        self.fitInView(QRectF(-10, -10, self.win.cw + 20, self.win.ch + 20), Qt.KeepAspectRatio)

    def mousePressEvent(self, e):
        if self.win.bg_drag and e.button() == Qt.LeftButton:
            self._bg_last = self.mapToScene(e.position().toPoint())
            return
        self.win.begin_drag()
        super().mousePressEvent(e)

    def mouseMoveEvent(self, e):
        if self.win.bg_drag and getattr(self, "_bg_last", None) is not None:
            p = self.mapToScene(e.position().toPoint())
            self.win.drag_background(p.x() - self._bg_last.x(), p.y() - self._bg_last.y())
            self._bg_last = p
            return
        super().mouseMoveEvent(e)

    def mouseReleaseEvent(self, e):
        if getattr(self, "_bg_last", None) is not None:
            self._bg_last = None
            self.win.mark_changed()
            return
        super().mouseReleaseEvent(e)
        self.win.end_drag()
        self.win.mark_changed()

    def keyPressEvent(self, e):
        moves = {Qt.Key_Left: (-1, 0), Qt.Key_Right: (1, 0), Qt.Key_Up: (0, -1), Qt.Key_Down: (0, 1)}
        sel = [i for i in self.win.items() if i.isSelected() and not i.locked]
        if e.key() in moves and sel:
            step = 10 if e.modifiers() & Qt.ShiftModifier else 1
            dx, dy = moves[e.key()]
            for it in sel:
                it.moveBy(dx * step, dy * step)
            self.win.mark_changed(delay=True)
            return
        super().keyPressEvent(e)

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
            elif is_psd(p):
                self.win.open_psd(p)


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
        self.cw, self.ch = CANVAS_W, CANVAS_H     # サムネの大きさ（横長 1280×720 / ショート 1080×1920）
        self.scene = QGraphicsScene(0, 0, self.cw, self.ch)
        self._live: list[KazariItem] = []   # 置いた部品（Python側でも持っておく。消えないように）
        self.bg_color = QColor("#2b6cb0")
        self.bg_path = ""
        self.bg_dim = 0
        self.bg_fit = "cover"      # cover: 枠いっぱい（はみ出しは切る） / contain: 全体を入れる（余白はぼかし）
        self.bg_px = 0.5           # 切り取る位置（0=左端・上端、0.5=真ん中、1=右端・下端）
        self.bg_py = 0.5
        self.bg_drag = False       # 背景をドラッグで動かす モード
        self._bg_src: QPixmap | None = None
        self.bg_rect = QGraphicsRectItem(0, 0, self.cw, self.ch)
        self.bg_rect.setZValue(-3000)
        self.bg_rect.setPen(Qt.NoPen)
        self.bg_pix = QGraphicsPixmapItem()
        self.bg_pix.setZValue(-2999)
        self.bg_pix.setTransformationMode(Qt.SmoothTransformation)
        self.dim_rect = QGraphicsRectItem(0, 0, self.cw, self.ch)
        self.dim_rect.setZValue(-2998)
        self.dim_rect.setPen(Qt.NoPen)
        for it in (self.bg_rect, self.bg_pix, self.dim_rect):
            self.scene.addItem(it)
        guide_pen = QPen(QColor(255, 0, 200), 1, Qt.DashLine)
        guide_pen.setCosmetic(True)
        self.guide_v = QGraphicsLineItem(0, 0, 0, self.ch)
        self.guide_h = QGraphicsLineItem(0, 0, self.cw, 0)
        for g in (self.guide_v, self.guide_h):
            g.setPen(guide_pen)
            g.setZValue(100000)
            g.setVisible(False)
            self.scene.addItem(g)
        self.scene.snapper = None
        # YouTubeで隠れる場所の目印（横長: 右下の再生時間 / ショート: 下のタイトル）
        self.badge = QGraphicsRectItem(0, 0, 180, 88)
        self.badge.setBrush(QColor(0, 0, 0, 170))
        self.badge.setPen(QPen(QColor(255, 255, 255, 120), 2, Qt.DashLine))
        self.badge.setZValue(99999)
        self._badge_text = QGraphicsSimpleTextItem("12:34", self.badge)
        bf = QFont("Noto Sans CJK JP")
        bf.setPixelSize(44)
        bf.setBold(True)
        self._badge_text.setFont(bf)
        self._badge_text.setBrush(Qt.white)
        self.scene.addItem(self.badge)
        self._place_cover_marks()
        self.view = CanvasView(self.scene, self)
        self.setCentralWidget(self.view)
        self.scene.selectionChanged.connect(self.load_props)
        self.scene.selectionChanged.connect(self._sync_layer_selection)

        self._build_toolbar()
        self._build_props()
        self._build_tana()
        self._build_layers()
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

        self.format_box = QComboBox()
        self.format_box.addItem("横長（普通の動画）1280×720", (1280, 720))
        self.format_box.addItem("ショート（縦長）1080×1920", (1080, 1920))
        self.format_box.setToolTip("サムネの形を選びます。切り替えると、置いた部品も新しい形に合わせて並べ直します")
        self.format_box.currentIndexChanged.connect(self._format_chosen)
        tb.addWidget(QLabel(" 形: "))
        tb.addWidget(self.format_box)
        tb.addSeparator()
        act("新規", self.new_canvas)
        act("テンプレートから", self.open_template)
        act("テンプレート保存", self.save_template, "今のサムネを型として保存（Ctrl+S）")
        tb.addSeparator()
        act("文字", self.add_text)
        act("キャラ画像", self.pick_image)
        act("PSD立ち絵", self.pick_psd, "目や口がレイヤーに分かれたPSDの立ち絵から、表情を選んで置きます")
        act("キャラ切り出し", self.open_cutout, "キャラが並んだ画像から1体ずつ切り出して背景を透明に")
        act("動画から場面", self.background_from_video, "動画を再生しながら、背景にする場面を選びます")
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
        self.bg_fit_box = QComboBox()
        self.bg_fit_box.addItem("枠いっぱい（はみ出しは切る）")
        self.bg_fit_box.addItem("全体を入れる（余白はぼかし）")
        self.bg_fit_box.currentIndexChanged.connect(self._bg_fit_changed)
        f.addRow("収め方", self.bg_fit_box)
        self.bg_x = slider(0, 100, 50)
        self.bg_y = slider(0, 100, 50)
        self.bg_x.valueChanged.connect(self._bg_pos_changed)
        self.bg_y.valueChanged.connect(self._bg_pos_changed)
        f.addRow("見せる所（横）", self.bg_x)
        f.addRow("見せる所（縦）", self.bg_y)
        self.bg_drag_btn = QPushButton("背景をドラッグで動かす")
        self.bg_drag_btn.setCheckable(True)
        self.bg_drag_btn.setToolTip("押している間は、サムネの上をドラッグすると背景の見える所が動きます")
        self.bg_drag_btn.toggled.connect(lambda on: setattr(self, "bg_drag", on))
        f.addRow("", self.bg_drag_btn)
        self.badge_c = QCheckBox("YouTubeで隠れる場所を表示")
        self.badge_c.setChecked(True)
        self.badge_c.toggled.connect(lambda on: self.badge.setVisible(on))
        f.addRow("", self.badge_c)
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
        self.t_vertical = QCheckBox("縦書き")
        self.t_vertical.toggled.connect(self._text_changed)
        srow.addWidget(self.t_vertical)
        self.t_fill = ColorButton("#ffeb3b", lambda _: self._text_changed())
        self.t_grad = QCheckBox("グラデーション")
        self.t_grad.toggled.connect(self._text_changed)
        self.t_fill2 = ColorButton("#ff9800", lambda _: self._text_changed())
        frow = QHBoxLayout(); frow.addWidget(self.t_fill); frow.addWidget(self.t_grad); frow.addWidget(self.t_fill2); frow.addStretch()
        self.t_accent = ColorButton("#ff1744", lambda _: self._text_changed())
        arow = QHBoxLayout(); arow.addWidget(self.t_accent)
        ahint = QLabel("{ } で囲んだ文字の色")
        ahint.setStyleSheet("color: gray;")
        arow.addWidget(ahint); arow.addStretch()
        self.t_l1 = ColorButton("#000000", lambda _: self._text_changed())
        self.t_w1 = slider(0, 40, 10)
        self.t_w1.valueChanged.connect(self._text_changed)
        self.t_l2 = ColorButton("#ffffff", lambda _: self._text_changed())
        self.t_w2 = slider(0, 40, 0)
        self.t_w2.valueChanged.connect(self._text_changed)
        r1 = QHBoxLayout(); r1.addWidget(self.t_l1); r1.addWidget(self.t_w1)
        r2 = QHBoxLayout(); r2.addWidget(self.t_l2); r2.addWidget(self.t_w2)
        f.addRow("文字", self.t_text)
        thint = QLabel("例: 背景が{一瞬}で消える！ → 「一瞬」だけ強調色")
        thint.setStyleSheet("color: gray;")
        thint.setWordWrap(True)
        f.addRow("", thint)
        f.addRow("書体", self.t_font)
        f.addRow("大きさ", srow)
        f.addRow("文字の色", frow)
        f.addRow("強調色", arow)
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
        self.i_expr = QPushButton("表情を変える…（PSD）")
        self.i_expr.setToolTip("PSDの立ち絵から置いたキャラは、あとから目や口を選び直せます")
        self.i_expr.clicked.connect(self.change_expression)
        f.addRow("", self.i_expr)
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
        self.e_h = slider(20, 2600, 200)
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
        self.tana_dock = dock
        self.refresh_tana()

    # ---------------- 左：部品の一覧 ----------------
    def _build_layers(self):
        dock = QDockWidget("部品の一覧", self)
        dock.setFeatures(QDockWidget.NoDockWidgetFeatures)
        w = QWidget()
        lay = QVBoxLayout(w)
        self.layers = QTreeWidget()
        self.layers.setHeaderLabels(["部品（上ほど手前）", "表示", "固定"])
        self.layers.setRootIsDecorated(False)
        self.layers.header().setStretchLastSection(False)
        self.layers.header().setSectionResizeMode(0, QHeaderView.Stretch)
        self.layers.header().setSectionResizeMode(1, QHeaderView.ResizeToContents)
        self.layers.header().setSectionResizeMode(2, QHeaderView.ResizeToContents)
        self.layers.itemSelectionChanged.connect(self._layer_selected)
        self.layers.itemChanged.connect(self._layer_changed)
        up = QPushButton("▲ 手前へ")
        up.clicked.connect(lambda: self.step_z(1))
        down = QPushButton("▼ 奥へ")
        down.clicked.connect(lambda: self.step_z(-1))
        note = QLabel("「表示」を外すと隠れます（書き出しにも出ません）。\n「固定」すると、ドラッグで動かなくなります。")
        note.setStyleSheet("color: gray;")
        note.setWordWrap(True)
        r = QHBoxLayout(); r.addWidget(up); r.addWidget(down)
        lay.addWidget(self.layers, 1)
        lay.addLayout(r)
        lay.addWidget(note)
        dock.setWidget(w)
        self.addDockWidget(Qt.LeftDockWidgetArea, dock)
        self.tabifyDockWidget(self.tana_dock, dock)
        self.tana_dock.raise_()
        self._layer_busy = False

    def refresh_layers(self):
        if not hasattr(self, "layers"):
            return
        self._layer_busy = True
        try:
            self.layers.clear()
            for it in sorted(self._live, key=lambda i: i.zValue(), reverse=True):
                row = QTreeWidgetItem([it.label(), "", ""])
                row.setFlags(row.flags() | Qt.ItemIsUserCheckable)
                row.setCheckState(1, Qt.Checked if it.isVisible() else Qt.Unchecked)
                row.setCheckState(2, Qt.Checked if it.locked else Qt.Unchecked)
                row.setData(0, Qt.UserRole, id(it))
                if not it.isVisible():
                    row.setForeground(0, QColor("gray"))
                self.layers.addTopLevelItem(row)
                if it.isSelected():
                    row.setSelected(True)
        finally:
            self._layer_busy = False

    def _item_of(self, row):
        key = row.data(0, Qt.UserRole)
        return next((i for i in self._live if id(i) == key), None)

    def _layer_selected(self):
        if self._layer_busy:
            return
        self._layer_busy = True
        try:
            chosen = [self._item_of(r) for r in self.layers.selectedItems()]
            self.scene.clearSelection()
            for it in chosen:
                if it and it.isVisible():
                    it.setSelected(True)
        finally:
            self._layer_busy = False
        self.load_props()

    def _sync_layer_selection(self):
        if self._layer_busy or not hasattr(self, "layers"):
            return
        self._layer_busy = True
        try:
            for i in range(self.layers.topLevelItemCount()):
                row = self.layers.topLevelItem(i)
                it = self._item_of(row)
                row.setSelected(bool(it and it.isSelected()))
        except RuntimeError:
            pass
        finally:
            self._layer_busy = False

    def _layer_changed(self, row, col):
        if self._layer_busy:
            return
        it = self._item_of(row)
        if not it:
            return
        if col == 1:
            on = row.checkState(1) == Qt.Checked
            if not on:
                it.setSelected(False)
            it.setVisible(on)
        elif col == 2:
            it.set_locked(row.checkState(2) == Qt.Checked)
            it.update()
        self.mark_changed()

    def step_z(self, direction):
        it = self.current()
        if not it:
            return
        order = sorted(self._live, key=lambda i: i.zValue())
        i = order.index(it)
        j = i + direction
        if 0 <= j < len(order):
            other = order[j]
            a, b = it.zValue(), other.zValue()
            if a == b:
                b = a + direction
            it.setZValue(b)
            other.setZValue(a)
            self.mark_changed()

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
                self.t_vertical.setChecked(it.vertical)
                self.t_grad.setChecked(it.gradient)
                self.t_fill2.set_color(it.fill2)
                self.t_fill2.setEnabled(it.gradient)
                self.t_accent.set_color(it.accent)
                self.t_l1.set_color(it.line1)
                self.t_w1.setValue(int(it.width1))
                self.t_l2.set_color(it.line2)
                self.t_w2.setValue(int(it.width2))
            elif isinstance(it, ImageItem):
                self.stack.setCurrentIndex(2)
                self.i_w.setValue(int(it.outline))
                self.i_color.set_color(it.outline_color)
                self.i_flip.setChecked(it.flip)
                self.i_expr.setVisible(bool(it.psd))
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
        it.vertical = self.t_vertical.isChecked()
        it.gradient = self.t_grad.isChecked()
        it.fill2 = self.t_fill2.color
        self.t_fill2.setEnabled(it.gradient)
        it.accent = self.t_accent.color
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

    # ---------------- サムネの形（横長 / ショート） ----------------
    def is_shorts(self):
        return self.ch > self.cw

    def _place_cover_marks(self):
        t = self._badge_text
        if self.is_shorts():
            # ショート棚では、下の方にタイトルが重なる
            h = int(self.ch * 0.2)
            self.badge.setRect(0, self.ch - h, self.cw, h)
            self.badge.setBrush(QColor(0, 0, 0, 120))
            t.setText("ここにタイトルが重なります\n（ショート棚）")
            self.badge.setToolTip("ホームのショート棚では、下の方に動画のタイトルが重なります。大事な文字は上の方に。")
        else:
            self.badge.setRect(self.cw - 196, self.ch - 104, 180, 88)
            self.badge.setBrush(QColor(0, 0, 0, 170))
            t.setText("12:34")
            self.badge.setToolTip("YouTubeでは、ここに動画の長さが重なります。大事な文字は置かないように。")
        r = self.badge.rect()
        br = t.boundingRect()
        t.setPos(r.x() + (r.width() - br.width()) / 2, r.y() + (r.height() - br.height()) / 2)

    def _format_chosen(self, idx):
        w, h = self.format_box.itemData(idx)
        if (w, h) != (self.cw, self.ch):
            self.set_canvas_size(w, h, rearrange=True)
            self.mark_changed()

    def set_canvas_size(self, w, h, rearrange=False):
        ow, oh = self.cw, self.ch
        self.cw, self.ch = w, h
        self.scene.setSceneRect(0, 0, w, h)
        self.bg_rect.setRect(0, 0, w, h)
        self.dim_rect.setRect(0, 0, w, h)
        self.guide_v.setLine(0, 0, 0, h)
        self.guide_h.setLine(0, 0, w, 0)
        if rearrange:
            fit = min(w / ow, h / oh)   # はみ出さないように少し小さく
            for it in self._live:
                if isinstance(it, EffectItem) and it.effect == "shuchusen":
                    it.set_size(w, h)
                    it.setPos(w / 2, h / 2)
                    continue
                it.setPos(it.x() * w / ow, it.y() * h / oh)
                it.setScale(it.scale() * max(fit, min(1.0, w / ow)))
        self._place_cover_marks()
        self.apply_background()
        self.format_box.blockSignals(True)
        self.format_box.setCurrentIndex(1 if h > w else 0)
        self.format_box.blockSignals(False)
        self.view.fitInView(QRectF(-10, -10, w + 20, h + 20), Qt.KeepAspectRatio)
        self.statusBar().showMessage(f"サムネの形: {'ショート（縦長）' if h > w else '横長'} {w}×{h}", 5000)

    # ---------------- 位置合わせ ----------------
    SNAP = 10

    def begin_drag(self):
        self.scene.snapper = self.snap

    def end_drag(self):
        self.scene.snapper = None
        self.guide_v.setVisible(False)
        self.guide_h.setVisible(False)

    def snap(self, item, value):
        """ドラッグ中、中央・端・ほかの部品の中心に吸い付ける（Shiftを押している間は吸い付かない）"""
        if QApplication.keyboardModifiers() & Qt.ShiftModifier or len(self.scene.selectedItems()) > 1:
            self.guide_v.setVisible(False)
            self.guide_h.setVisible(False)
            return value
        d = value - item.pos()
        r = item.sceneBoundingRect().translated(d)
        others = [o for o in self._live if o is not item and o.isVisible()]
        tx = [0, 40, self.cw / 2, self.cw - 40, self.cw] + [o.sceneBoundingRect().center().x() for o in others]
        ty = [0, 40, self.ch / 2, self.ch - 40, self.ch] + [o.sceneBoundingRect().center().y() for o in others]

        def best(cands, targets):
            res = None
            for c in cands:
                for t in targets:
                    diff = t - c
                    if abs(diff) <= self.SNAP and (res is None or abs(diff) < abs(res[0])):
                        res = (diff, t)
            return res

        bx = best((r.left(), r.center().x(), r.right()), tx)
        by = best((r.top(), r.center().y(), r.bottom()), ty)
        if bx:
            value.setX(value.x() + bx[0])
            self.guide_v.setLine(bx[1], 0, bx[1], self.ch)
        if by:
            value.setY(value.y() + by[0])
            self.guide_h.setLine(0, by[1], self.cw, by[1])
        self.guide_v.setVisible(bool(bx))
        self.guide_h.setVisible(bool(by))
        return value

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
        it.setPos(self.cw / 2, self.ch * 0.2)
        self._place(it)
        self.t_text.setFocus()
        self.t_text.selectAll()

    def pick_image(self):
        path, _ = QFileDialog.getOpenFileName(self, "キャラ画像を選ぶ", str(TANA),
                                              "画像・PSD (*.png *.webp *.jpg *.jpeg *.bmp *.psd)")
        if path:
            if is_psd(path):
                self.open_psd(path)
            else:
                self.add_image(path)

    # ---------------- PSD の立ち絵 ----------------
    def pick_psd(self):
        path, _ = QFileDialog.getOpenFileName(self, "PSD の立ち絵を選ぶ", str(Path.home()), "PSD (*.psd)")
        if path:
            self.open_psd(path)

    def _psd_to_tana(self, img: QImage, psd_path: str):
        d = TANA / "PSD立ち絵"
        d.mkdir(parents=True, exist_ok=True)
        img.save(str(d / f"{Path(psd_path).stem}_{time.strftime('%m%d_%H%M%S')}.png"), "PNG")
        self.refresh_tana()

    def open_psd(self, path: str, item: "ImageItem | None" = None):
        """PSD から表情を選ぶ。item があれば、その立ち絵の表情を変える（位置や大きさはそのまま）"""
        if not Path(path).exists():
            QMessageBox.warning(self, "PSD の立ち絵", f"PSD が見つかりません：\n{path}")
            return None
        psd = load_psd(self, path)
        if psd is None:
            return None
        state = (item.psd_state if item is not None and item.psd_state else last_state(DATA, path))
        dlg = PsdPoseDialog(self, psd, state, replacing=item is not None)
        if not dlg.exec() or dlg.image is None:
            return None
        remember_state(DATA, path, dlg.state)
        if dlg.to_tana.isChecked():
            self._psd_to_tana(dlg.image, path)
        if item is not None:
            item.path = import_asset(dlg.image)
            item.src = QImage(item.path)
            item.psd_state = dict(dlg.state)
            item.rebuild()
            self.mark_changed()
            return item
        it = self.add_image_qimage(dlg.image)
        if it is not None:
            it.psd, it.psd_state = path, dict(dlg.state)
            self.mark_changed()
        return it

    def place_psd_quietly(self, path: str):
        """ほかの窓から PSD を受け取ったとき：画面を出さず、前に選んだ表情（なければ PSD のまま）で置く"""
        psd = load_psd(self, path)
        if psd is None:
            return None
        from .psd import fix_state
        st = psd.default_state()
        memo = last_state(DATA, path)
        if memo:
            st.update({int(k): bool(v) for k, v in memo.items()})
            st = fix_state(psd.root, st)
        img = psd.composite(st, psd.bbox([st]))
        it = self.add_image_qimage(img)
        if it is not None:
            it.psd, it.psd_state = path, st
            self.mark_changed()
        return it

    def change_expression(self):
        it = self.current()
        if isinstance(it, ImageItem) and it.psd:
            self.open_psd(it.psd, it)

    def add_image(self, path: str, pos=None):
        if is_psd(path):
            return self.open_psd(path)
        img = QImage(path)
        if img.isNull():
            QMessageBox.warning(self, "開けません", f"画像を開けませんでした:\n{path}")
            return
        return self.add_image_qimage(img, pos)

    def add_image_qimage(self, img: QImage, pos=None):
        it = ImageItem(import_asset(img))
        h = it.boundingRect().height()
        if h > self.ch * 0.85:
            it.setScale(self.ch * 0.85 / h)
        it.setPos(*(pos or ((self.cw * 0.5, self.ch * 0.6) if self.is_shorts() else (self.cw * 0.75, self.ch * 0.55))))
        self._place(it)
        return it

    def add_effect(self, key):
        it = EffectItem(key)
        it.setPos(self.cw / 2, self.ch / 2)
        if key == "shuchusen":
            it.set_size(self.cw, self.ch)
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
            it.setPos(self.cw / 2, self.ch / 2)
            self.mark_changed()

    # ---------------- 背景 ----------------
    def _bg_pixmap(self):
        if self._bg_src is None or getattr(self, "_bg_src_path", None) != self.bg_path:
            self._bg_src = QPixmap(self.bg_path)
            self._bg_src_path = self.bg_path
        return self._bg_src

    def apply_background(self):
        self.bg_rect.setBrush(self.bg_color)
        if self.bg_path and Path(self.bg_path).exists():
            src = self._bg_pixmap()
            cw, ch = self.cw, self.ch
            cover = max(cw / src.width(), ch / src.height())
            if self.bg_fit == "contain":
                # 全体を入れる。余白は同じ画像を大きくぼかして埋める
                out = QPixmap(cw, ch)
                out.fill(Qt.black)
                p = QPainter(out)
                p.setRenderHint(QPainter.SmoothPixmapTransform)
                small = src.scaled(max(1, src.width() // 24), max(1, src.height() // 24),
                                   Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                bw, bh = src.width() * cover, src.height() * cover
                p.setOpacity(0.85)
                p.drawPixmap(QRectF((cw - bw) / 2, (ch - bh) / 2, bw, bh), small, QRectF(small.rect()))
                p.setOpacity(1.0)
                fit = min(cw / src.width(), ch / src.height())
                fw, fh = src.width() * fit, src.height() * fit
                p.drawPixmap(QRectF((cw - fw) / 2, (ch - fh) / 2, fw, fh), src, QRectF(src.rect()))
                p.end()
                self.bg_pix.setPixmap(out)
                self.bg_pix.setPos(0, 0)
            else:
                # 枠いっぱい。はみ出した分は bg_px / bg_py の位置で切る
                pm = src.scaled(int(src.width() * cover + 0.5), int(src.height() * cover + 0.5),
                                Qt.IgnoreAspectRatio, Qt.SmoothTransformation)
                self.bg_pix.setPixmap(pm)
                self.bg_pix.setPos((cw - pm.width()) * self.bg_px, (ch - pm.height()) * self.bg_py)
            self.bg_pix.setVisible(True)
        else:
            self.bg_pix.setVisible(False)
        self.dim_rect.setBrush(QColor(0, 0, 0, int(self.bg_dim * 2.55)))
        self.bg_color_btn.set_color(self.bg_color)
        self._sync_bg_controls()

    def _sync_bg_controls(self):
        if not hasattr(self, "bg_fit_box"):
            return
        has = bool(self.bg_path)
        for w_ in (self.dim, self.bg_fit_box, self.bg_x, self.bg_y, self.bg_drag_btn):
            w_.blockSignals(True)
        self.dim.setValue(self.bg_dim)
        self.bg_fit_box.setCurrentIndex(1 if self.bg_fit == "contain" else 0)
        self.bg_x.setValue(int(round(self.bg_px * 100)))
        self.bg_y.setValue(int(round(self.bg_py * 100)))
        # はみ出す向きだけ動かせる
        over_x = over_y = False
        if has and self._bg_src is not None and not self._bg_src.isNull():
            r_img = self._bg_src.width() / self._bg_src.height()
            r_cv = self.cw / self.ch
            over_x, over_y = r_img > r_cv + 0.01, r_img < r_cv - 0.01
        cover = self.bg_fit == "cover"
        self.bg_fit_box.setEnabled(has)
        self.bg_x.setEnabled(has and cover and over_x)
        self.bg_y.setEnabled(has and cover and over_y)
        self.bg_drag_btn.setEnabled(has and cover and (over_x or over_y))
        if not self.bg_drag_btn.isEnabled():
            self.bg_drag = False
        self.bg_drag_btn.setChecked(self.bg_drag)
        for w_ in (self.dim, self.bg_fit_box, self.bg_x, self.bg_y, self.bg_drag_btn):
            w_.blockSignals(False)

    def set_background_image(self, img: QImage):
        """背景の画像を決める。縦長の画像は、頭が残るように上寄りで切る"""
        self.bg_path = import_asset(img)
        self.bg_fit = "cover"
        self.bg_px = 0.5
        r_img, r_cv = img.width() / max(1, img.height()), self.cw / self.ch
        self.bg_py = 0.5
        if r_img < r_cv - 0.01:
            # 縦にはみ出す画像: 画像の上から4%の所が枠の上に来るように切る（頭が残りやすい）
            h = img.height() * self.cw / img.width()
            self.bg_py = min(0.5, 0.04 * h / (h - self.ch))
        self.apply_background()

    def _bg_fit_changed(self, idx):
        self.bg_fit = "contain" if idx == 1 else "cover"
        self.apply_background()
        self.mark_changed()

    def _bg_pos_changed(self, *_):
        self.bg_px = self.bg_x.value() / 100
        self.bg_py = self.bg_y.value() / 100
        self.apply_background()
        self.mark_changed(delay=True)

    def drag_background(self, dx, dy):
        """背景をドラッグで動かす（画面上の移動量 → 切り取る位置）"""
        pm = self.bg_pix.pixmap()
        ox, oy = self.cw - pm.width(), self.ch - pm.height()
        if ox < -1:
            self.bg_px = min(1.0, max(0.0, self.bg_px + dx / ox))
        if oy < -1:
            self.bg_py = min(1.0, max(0.0, self.bg_py + dy / oy))
        self.apply_background()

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
            self.set_background_image(img)
            self.mark_changed()

    def background_from_video(self):
        dlg = VideoFrameDialog(self, path=getattr(self, "_last_video", None))
        ok = dlg.exec()
        if dlg.path:
            self._last_video = dlg.path   # 次に開いたとき、同じ動画から始める
        if ok and dlg.result_image is not None:
            self.set_background_image(dlg.result_image)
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
                x = self.cw * (i + 1) / (len(paths) + 1)
                self.add_image(p, (x, self.ch * 0.55))
            self.refresh_tana()
            self.statusBar().showMessage(f"{len(paths)}体を切り出して置きました（素材棚にも入っています）", 6000)

    # ---------------- 保存・書き出し ----------------
    def state(self) -> dict:
        items = sorted(self.items(), key=lambda i: i.zValue())
        return {"app": "kazari-mado", "version": 1, "canvas": {"w": self.cw, "h": self.ch},
                "bg": {"color": self.bg_color.name(), "path": self.bg_path, "dim": self.bg_dim,
                       "fit": self.bg_fit, "px": self.bg_px, "py": self.bg_py},
                "items": [i.to_dict() for i in items]}

    def set_state(self, d: dict):
        self.scene.clearSelection()
        for it in self.items():
            self._remove_from_scene(it)
        cv = d.get("canvas", {})
        cw, ch = cv.get("w", CANVAS_W), cv.get("h", CANVAS_H)
        if (cw, ch) != (self.cw, self.ch):
            self.set_canvas_size(cw, ch)
        bg = d.get("bg", {})
        self.bg_color = QColor(bg.get("color", "#2b6cb0"))
        self.bg_path = bg.get("path", "")
        self.bg_dim = bg.get("dim", 0)
        self.bg_fit = bg.get("fit", "cover")
        self.bg_px = bg.get("px", 0.5)
        self.bg_py = bg.get("py", 0.5)
        self.apply_background()
        for idata in d.get("items", []):
            try:
                self._add_to_scene(item_from_dict(idata))
            except Exception as e:  # 1つ壊れていても他は読む
                print("読めなかった部品:", e, file=sys.stderr)
        self.load_props()

    def render(self, size=None) -> QImage:
        size = size or (self.cw, self.ch)
        sel = [i for i in self._live if i.isSelected()]
        self.scene.clearSelection()
        badge_on = self.badge.isVisible()
        self.badge.setVisible(False)
        img = QImage(size[0], size[1], QImage.Format_ARGB32)
        img.fill(Qt.black)
        p = QPainter(img)
        p.setRenderHints(QPainter.Antialiasing | QPainter.SmoothPixmapTransform | QPainter.TextAntialiasing)
        self.scene.render(p, QRectF(0, 0, size[0], size[1]), QRectF(0, 0, self.cw, self.ch))
        p.end()
        for s in sel:
            s.setSelected(True)
        self.badge.setVisible(badge_on)
        return img

    def render_item(self, item: KazariItem) -> QImage:
        """1つの部品だけを透明背景で画像にする"""
        hidden = [i for i in self._live + [self.bg_rect, self.bg_pix, self.dim_rect, self.badge] if i is not item and i.isVisible()]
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

    def apply_handoff(self, o: dict):
        """ほかの窓から渡された背景・文字・キャラを、キャンバスに並べる。"""
        if o.get("format") in ("shorts", "short", "ショート"):
            self.set_canvas_size(1080, 1920)
        if o.get("background"):
            img = QImage(o["background"])
            if not img.isNull():
                self.set_background_image(img)
        if o.get("chara"):
            if is_psd(o["chara"]):
                self.place_psd_quietly(o["chara"])
            else:
                self.add_image(o["chara"])
        title = (o.get("title") or "").strip()
        if title:
            it = TextItem(title)
            longest = max(len(line) for line in title.splitlines())
            it.size = max(60, min(130, int(820 / max(1, longest))))   # 長い文字は小さめに（左側に収まるように）
            it.rebuild()
            it.setPos(*((self.cw * 0.5, self.ch * 0.26) if self.is_shorts() else (self.cw * 0.4, self.ch * 0.78)))
            self._place(it)
        sub = (o.get("subtitle") or "").strip()
        if sub:
            it = TextItem(sub)
            _, fill, l1, w1, l2, w2 = TEXT_PRESETS[1]                   # 白＋赤ふち
            it.fill, it.line1, it.width1, it.line2, it.width2 = QColor(fill), QColor(l1), w1, QColor(l2), w2
            it.size = 56
            it.rebuild()
            it.setPos(*((self.cw * 0.5, self.ch * 0.12) if self.is_shorts() else (self.cw * 0.4, self.ch * 0.14)))
            self._place(it)
        if o.get("save_dir"):
            self.export_dir = Path(o["save_dir"]).expanduser()
        if o.get("name"):
            self.export_name = "".join(c for c in o["name"] if c not in '/\\:*?"<>|')
        self.mark_changed()
        self.statusBar().showMessage("渡された背景・文字・キャラを並べました。自由に飾ってください", 8000)

    def export_png(self):
        folder = getattr(self, "export_dir", None) or PICS
        folder.mkdir(parents=True, exist_ok=True)
        name = getattr(self, "export_name", "") or f"サムネ_{time.strftime('%Y%m%d_%H%M')}"
        default = folder / f"{name}.png"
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
        self.set_state({"canvas": {"w": self.cw, "h": self.ch}})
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
        self.refresh_layers()

    def _restore(self):
        self.set_state(json.loads(self.history[self.hidx]))
        self.refresh_layers()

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
            "0. 上の「形」で、横長（普通の動画）かショート（縦長）を選ぶ\n"
            "1. 右の「背景」で色・画像を選ぶ。画像が枠からはみ出す時は「見せる所」や\n"
            "   「背景をドラッグで動かす」で位置を調整。「全体を入れる」なら切らずに全部入ります\n"
            "   「動画から場面」なら、再生しながら\n"
            "   気に入った場面で「★候補に入れる」→ 候補から選んで背景に\n"
            "2. 「文字」で文字を置き、右の「おすすめ」で色を選ぶ\n"
            "   縦書き・グラデーションもOK。{ } で囲んだ文字は強調色になります\n"
            "3. 「キャラ切り出し」で、ずんだもん等が並んだ画像から1体ずつ切り出す\n"
            "   うまく切れない所は「手直し」のブラシで消す・戻す\n"
            "   PSDの立ち絵（目や口がレイヤーに分かれたもの）は「PSD立ち絵」から。\n"
            "   目や口を選んで置き、あとで「表情を変える」で選び直せます\n"
            "4. キャラを選んで「縁取り」と「影をつける」で目立たせる\n"
            "5. 「効果パーツ」で集中線や！マークを足す\n"
            "6. 「スマホで確認」で小さくても読めるか見る\n"
            "7. 「PNGで書き出し」で完成（横長 1280×720／ショート 1080×1920）\n\n"
            "■ 操作\n"
            "・ドラッグで移動（中央や端にピタッと吸い付きます。Shiftを押すと吸い付きません）\n"
            "・矢印キーで1pxずつ、Shift＋矢印で10pxずつ移動\n"
            "・Ctrl＋ホイールで大きさ\n"
            "・Delete で削除、Ctrl+Z で元に戻す、Ctrl+D で複製\n"
            "・画像ファイルをサムネの上へドラッグしても置けます\n"
            "・左の「部品の一覧」で、隠す・固定する・重なり順を変える\n"
            "・右下の黒い四角は、YouTubeで再生時間が重なる場所です（書き出しには出ません）\n\n"
            "■ 保存場所\n"
            f"・書き出し: {PICS}\n"
            f"・素材棚: {TANA}"))


HANDOFF_KEYS = ("--format", "--background", "--title", "--subtitle", "--chara", "--save-dir", "--name")


def parse_handoff(argv):
    """ほかの窓（きりはり窓など）から渡された指定を読む。
    例: kazari-mado --background 場面.png --title "土星へ行くのだ" --chara ずんだもん.png --save-dir ~/動画/今月の星空
    → ({"background": …, "title": …}, [そのほかのファイル])"""
    opts, files = {}, []
    i = 0
    while i < len(argv):
        a = argv[i]
        key = next((k for k in HANDOFF_KEYS if a == k or a.startswith(k + "=")), None)
        if key is None:
            files.append(a)
            i += 1
            continue
        if a.startswith(key + "="):
            val = a[len(key) + 1:]
        elif i + 1 < len(argv):
            val = argv[i + 1]
            i += 1
        else:
            val = ""
        if val:
            opts[key[2:].replace("-", "_")] = val
        i += 1
    return opts, files


def main():
    app = QApplication(sys.argv)
    app.setApplicationName(APP)
    app.setDesktopFileName(APP)
    app.setWindowIcon(QIcon.fromTheme(APP))
    w = MainWindow()
    opts, files = parse_handoff(sys.argv[1:])
    for a in files:
        if a.endswith(".kazari"):
            w.load_file(a)
        elif a.lower().endswith((".png", ".jpg", ".jpeg", ".webp")):
            w.add_image(a)
        elif is_psd(a):
            QTimer.singleShot(300, lambda a=a: w.open_psd(a))
    if opts:
        w.apply_handoff(opts)
    w.show()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()
