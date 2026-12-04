"""動画から好きな場面を1枚取り出して背景にする（ffmpeg を使う）"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QImage, QPixmap
from PySide6.QtWidgets import (
    QDialog, QFileDialog, QHBoxLayout, QLabel, QMessageBox, QPushButton, QSlider, QVBoxLayout,
)


def video_duration(path: str) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=30)
    try:
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        return 0.0


def grab_frame(path: str, t: float, width: int | None = None) -> QImage:
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1"]
    if width:
        cmd += ["-vf", f"scale={width}:-2"]
    cmd += ["-f", "image2pipe", "-vcodec", "png", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    img = QImage()
    img.loadFromData(r.stdout, "PNG")
    return img


def fmt(t: float) -> str:
    m, s = divmod(t, 60)
    return f"{int(m)}:{s:04.1f}"


class VideoFrameDialog(QDialog):
    def __init__(self, parent=None, start_dir: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("動画から背景を取る")
        self.resize(820, 600)
        self.path = ""
        self.duration = 0.0
        self.result_image: QImage | None = None
        self._start_dir = start_dir or str(Path.home() / "ビデオ")

        self.preview = QLabel("「動画を開く」で、きりはり窓やそらみ窓の動画を選んでください")
        self.preview.setAlignment(Qt.AlignCenter)
        self.preview.setMinimumSize(640, 360)
        self.preview.setStyleSheet("background:#222; color:#ddd;")

        self.slider = QSlider(Qt.Horizontal)
        self.slider.setEnabled(False)
        self.slider.valueChanged.connect(self._moved)
        self.time_label = QLabel("0:00.0")

        open_btn = QPushButton("動画を開く…")
        open_btn.clicked.connect(self._open)
        prev_btn = QPushButton("◀ 0.1秒")
        prev_btn.clicked.connect(lambda: self.slider.setValue(self.slider.value() - 1))
        next_btn = QPushButton("0.1秒 ▶")
        next_btn.clicked.connect(lambda: self.slider.setValue(self.slider.value() + 1))
        self.ok_btn = QPushButton("この場面を背景にする")
        self.ok_btn.setEnabled(False)
        self.ok_btn.setStyleSheet("font-weight:bold; padding:6px;")
        self.ok_btn.clicked.connect(self._accept)
        cancel = QPushButton("やめる")
        cancel.clicked.connect(self.reject)

        row = QHBoxLayout()
        row.addWidget(prev_btn)
        row.addWidget(self.slider, 1)
        row.addWidget(next_btn)
        row.addWidget(self.time_label)
        btns = QHBoxLayout()
        btns.addWidget(open_btn)
        btns.addStretch()
        btns.addWidget(cancel)
        btns.addWidget(self.ok_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.preview, 1)
        lay.addLayout(row)
        lay.addLayout(btns)

        self._timer = QTimer(self, singleShot=True, interval=200)
        self._timer.timeout.connect(self._show_frame)

    def _open(self):
        if not shutil.which("ffmpeg") or not shutil.which("ffprobe"):
            QMessageBox.warning(self, "ffmpeg がありません",
                                "動画を読むには ffmpeg が必要です。\n端末で次を実行してください:\n\nsudo apt install ffmpeg")
            return
        path, _ = QFileDialog.getOpenFileName(self, "動画を開く", self._start_dir,
                                              "動画 (*.mp4 *.mkv *.mov *.webm *.avi)")
        if path:
            self.load(path)

    def load(self, path: str):
        self.path = path
        self.duration = video_duration(path)
        if self.duration <= 0:
            QMessageBox.warning(self, "読めません", "この動画の長さが分かりませんでした。")
            return
        self.slider.setRange(0, max(1, int(self.duration * 10) - 1))
        self.slider.setEnabled(True)
        self.ok_btn.setEnabled(True)
        self.slider.setValue(int(self.duration * 10 / 3))
        self._show_frame()

    def _moved(self, v):
        self.time_label.setText(fmt(v / 10))
        self._timer.start()

    def _show_frame(self):
        if not self.path:
            return
        img = grab_frame(self.path, self.slider.value() / 10, 640)
        if not img.isNull():
            self.preview.setPixmap(QPixmap.fromImage(img).scaled(
                self.preview.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    def _accept(self):
        img = grab_frame(self.path, self.slider.value() / 10)
        if img.isNull():
            QMessageBox.warning(self, "取り出せません", "この場面を取り出せませんでした。")
            return
        self.result_image = img
        self.accept()
