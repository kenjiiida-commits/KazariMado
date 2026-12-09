"""PSD の立ち絵から、表情を選んで1枚の絵にする画面

ずんだもん・四国めたんなどの PSD 立ち絵（PSDTool 対応のもの）は、
目・口・眉・腕などがレイヤーに分かれている。
・右の「かんたん表情」で、目や口をえらぶ（「*」付きのフォルダが並びます）
・左の「レイヤー」で、細かく表示・非表示を選ぶこともできる
・できた絵は、背景が透明の PNG として、サムネに置く（素材棚にも入れられる）
PSD を読む部分（psd.py）は、きりはり窓と同じものです。
"""
from __future__ import annotations

import json
import os
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QColor, QImage, QPainter, QPixmap
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QComboBox, QDialog, QFormLayout, QGroupBox, QHBoxLayout, QLabel,
    QMessageBox, QPushButton, QScrollArea, QSplitter, QTreeWidget, QTreeWidgetItem, QVBoxLayout,
    QWidget,
)

from .psd import Psd, PsdError, fix_state, set_visible

# かんたん表情で、上に並べたいフォルダの名前
_PRIORITY = ("目", "口", "眉", "まゆ", "顔", "腕", "手", "eye", "mouth", "brow")


def is_psd(path: str) -> bool:
    return bool(path) and path.lower().endswith(".psd")


def load_psd(parent, path: str) -> Psd | None:
    QApplication.setOverrideCursor(Qt.WaitCursor)
    try:
        return Psd(path)
    except PsdError as ex:
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "PSD の立ち絵", f"この PSD は読めませんでした：\n{ex}")
    except Exception as ex:  # noqa: BLE001
        QApplication.restoreOverrideCursor()
        QMessageBox.warning(parent, "PSD の立ち絵", f"この PSD は読めませんでした：\n{ex}")
    else:
        QApplication.restoreOverrideCursor()
    return None


def _checker(w, h, size=12) -> QPixmap:
    pm = QPixmap(w, h)
    pm.fill(QColor(235, 235, 235))
    p = QPainter(pm)
    for y in range(0, h, size):
        for x in range(0, w, size):
            if (x // size + y // size) % 2:
                p.fillRect(x, y, size, size, QColor(205, 205, 205))
    p.end()
    return pm


class PsdPoseDialog(QDialog):
    """結果: self.image（透明つき QImage）, self.state（{id: 表示するか}）"""

    def __init__(self, parent, psd: Psd, state: dict | None = None, replacing=False):
        super().__init__(parent)
        self.psd = psd
        self.image: QImage | None = None
        self.setWindowTitle("PSD の立ち絵から表情を選ぶ — " + os.path.basename(psd.path))
        self.resize(1180, 760)
        base = psd.default_state()
        if state:
            base.update({int(k): bool(v) for k, v in state.items()})
        self.state = fix_state(psd.root, base)

        # ---- 左：レイヤーの木
        left = QWidget()
        ll = QVBoxLayout(left)
        ll.setContentsMargins(0, 0, 0, 0)
        t = QLabel("<b>レイヤー</b><br><span style='color:#888'>表示するものにチェック。"
                   "◉ は同じフォルダの中で1つだけ選べます</span>")
        t.setWordWrap(True)
        ll.addWidget(t)
        self.tree = QTreeWidget()
        self.tree.setHeaderHidden(True)
        self.items: dict[int, QTreeWidgetItem] = {}
        self._fill(psd.root, self.tree.invisibleRootItem())
        self.tree.itemChanged.connect(self._tree_changed)
        ll.addWidget(self.tree, 1)
        reset = QPushButton("PSD のはじめの表示にもどす")
        reset.clicked.connect(self._reset)
        ll.addWidget(reset)

        # ---- まん中：見本
        self.preview = QLabel()
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(380, 480)
        self.preview.setStyleSheet("background:#3c3f46;")

        # ---- 右：かんたん表情
        right = QWidget()
        rl = QVBoxLayout(right)
        rl.setContentsMargins(0, 0, 0, 0)
        t2 = QLabel("<b>かんたん表情</b><br><span style='color:#888'>目や口などを選ぶだけで表情が変わります</span>")
        t2.setWordWrap(True)
        rl.addWidget(t2)
        box = QGroupBox()
        self.form = QFormLayout(box)
        self.combos: list[tuple[object, QComboBox]] = []
        groups = [g for g in psd.layers() if g.group and any(c.radio for c in g.children)]
        groups.sort(key=lambda g: (0 if any(k in g.label.lower() for k in _PRIORITY) else 1))
        for g in groups:
            cb = QComboBox()
            for c in reversed([c for c in g.children if c.radio]):
                cb.addItem(c.label, c.id)
            cb.currentIndexChanged.connect(lambda _i, cb=cb: self._combo_changed(cb))
            self.form.addRow(g.path(), cb)
            self.combos.append((g, cb))
        if not groups:
            none = QLabel("この PSD には「*」の付いたフォルダがありません。\n左のレイヤーで選んでください。")
            none.setStyleSheet("color:#888;")
            self.form.addRow(none)
        sc = QScrollArea()
        sc.setWidget(box)
        sc.setWidgetResizable(True)
        rl.addWidget(sc, 1)
        self.to_tana = QCheckBox("素材棚にも入れる")
        self.to_tana.setChecked(not replacing)
        rl.addWidget(self.to_tana)
        ok = QPushButton("この表情に変える" if replacing else "この表情でサムネに置く")
        ok.setStyleSheet("font-weight:bold; padding:8px;")
        ok.clicked.connect(self._accept)
        cancel = QPushButton("やめる")
        cancel.clicked.connect(self.reject)
        rl.addWidget(ok)
        rl.addWidget(cancel)

        sp = QSplitter()
        sp.addWidget(left)
        sp.addWidget(self.preview)
        sp.addWidget(right)
        sp.setSizes([330, 480, 370])
        lay = QHBoxLayout(self)
        lay.addWidget(sp)

        # 見本は間引いた小さな絵で作る（速い）
        self.pstep = max(1, -(-max(psd.width, int(psd.height * 0.75)) // 700))
        self.later = QTimer(self, singleShot=True, interval=120)
        self.later.timeout.connect(self._render_preview)
        self._sync_all()
        self._render_preview()

    # ---------------- 木
    def _fill(self, g, parent_item):
        for L in reversed(g.children):      # 上のレイヤーを上に
            it = QTreeWidgetItem(parent_item)
            mark = "📁 " if L.group else ""
            it.setText(0, ("◉ " if L.radio else "") + mark + L.label + ("（いつも表示）" if L.forced else ""))
            it.setData(0, Qt.UserRole, L.id)
            it.setFlags(it.flags() | Qt.ItemIsUserCheckable)
            if L.forced:
                it.setForeground(0, Qt.darkGray)
            self.items[L.id] = it
            if L.group:
                self._fill(L, it)
                it.setExpanded(True)

    def _sync_all(self):
        self.tree.blockSignals(True)
        for i, it in self.items.items():
            it.setCheckState(0, Qt.Checked if self.state.get(i, True) else Qt.Unchecked)
        self.tree.blockSignals(False)
        for g, cb in self.combos:
            on = next((c for c in g.children if c.radio and self.state.get(c.id)), None)
            if on is not None:
                cb.blockSignals(True)
                cb.setCurrentIndex(max(0, cb.findData(on.id)))
                cb.blockSignals(False)

    def _tree_changed(self, it, _col):
        L = self.psd.by_id(it.data(0, Qt.UserRole))
        if L is None:
            return
        self.state = set_visible(self.psd.root, self.state, L, it.checkState(0) == Qt.Checked)
        self._sync_all()
        self.later.start()

    def _combo_changed(self, cb):
        L = self.psd.by_id(cb.currentData())
        if L is None:
            return
        self.state = set_visible(self.psd.root, self.state, L, True)
        self._sync_all()
        self.later.start()

    def _reset(self):
        self.state = self.psd.default_state()
        self._sync_all()
        self.later.start()

    # ---------------- 見本
    def _render_preview(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            crop = self.psd.bbox([self.state])
            img = self.psd.composite(self.state, crop, step=self.pstep)
        except Exception as ex:  # noqa: BLE001
            self.preview.setText(f"重ねられませんでした：{ex}")
            return
        finally:
            QApplication.restoreOverrideCursor()
        pm = QPixmap.fromImage(img).scaled(self.preview.width() - 20, self.preview.height() - 20,
                                           Qt.KeepAspectRatio, Qt.SmoothTransformation)
        bg = _checker(pm.width(), pm.height())
        p = QPainter(bg)
        p.drawPixmap(0, 0, pm)
        p.end()
        self.preview.setPixmap(bg)

    def resizeEvent(self, e):
        super().resizeEvent(e)
        self.later.start()

    # ---------------- 決定
    def _accept(self):
        QApplication.setOverrideCursor(Qt.WaitCursor)
        try:
            crop = self.psd.bbox([self.state])
            self.image = self.psd.composite(self.state, crop)   # 元の大きさで重ねる
        except Exception as ex:  # noqa: BLE001
            QApplication.restoreOverrideCursor()
            QMessageBox.warning(self, "PSD の立ち絵", f"絵を作れませんでした：\n{ex}")
            return
        QApplication.restoreOverrideCursor()
        self.accept()

    def done(self, r):
        self.later.stop()
        super().done(r)


# ---------------- 前に選んだ表情をおぼえておく（PSD ごと）
def _memo_path(data_dir: Path) -> Path:
    return data_dir / "psd_states.json"


def last_state(data_dir: Path, psd_path: str) -> dict | None:
    try:
        return json.loads(_memo_path(data_dir).read_text(encoding="utf-8")).get(psd_path)
    except Exception:
        return None


def remember_state(data_dir: Path, psd_path: str, state: dict):
    p = _memo_path(data_dir)
    try:
        memo = json.loads(p.read_text(encoding="utf-8"))
    except Exception:
        memo = {}
    memo[psd_path] = {str(k): bool(v) for k, v in state.items()}
    try:
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(json.dumps(memo, ensure_ascii=False), encoding="utf-8")
    except OSError:
        pass
