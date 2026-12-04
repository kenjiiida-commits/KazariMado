"""動画を再生しながら、サムネに使う場面を選ぶ

・再生／一時停止（スペースキー）、コマ送り（← →）、速さの切り替え
・気に入った場面で「★ 候補に入れる」（S キー）→ 下に並ぶ
・候補をクリックすると その場面へ戻り、「この場面を使う」で背景にする
再生には QtMultimedia を使い、無いときは ffmpeg で1枚ずつ表示する方式になります。
"""
from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

from PySide6.QtCore import QRect, QSize, Qt, QTimer, QUrl
from PySide6.QtGui import QColor, QIcon, QImage, QKeySequence, QPainter, QPixmap, QShortcut
from PySide6.QtWidgets import (
    QComboBox, QDialog, QFileDialog, QHBoxLayout, QLabel, QListWidget, QListWidgetItem,
    QMessageBox, QPushButton, QSlider, QStackedWidget, QVBoxLayout, QWidget,
)

try:
    from PySide6.QtMultimedia import QAudioOutput, QMediaPlayer, QVideoSink
    HAVE_PLAYER = True
except Exception:  # 再生の部品が無い環境
    HAVE_PLAYER = False


class FrameView(QWidget):
    """届いたコマを、縦横比を保って描くだけの画面"""

    def __init__(self, parent=None):
        super().__init__(parent)
        self.img = QImage()
        self.setMinimumSize(640, 360)

    def set_image(self, img: QImage):
        self.img = img
        self.update()

    def paintEvent(self, _):
        p = QPainter(self)
        p.fillRect(self.rect(), QColor(0, 0, 0))
        if self.img.isNull():
            return
        s = self.img.size().scaled(self.size(), Qt.KeepAspectRatio)
        r = QRect((self.width() - s.width()) // 2, (self.height() - s.height()) // 2, s.width(), s.height())
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.drawImage(r, self.img)


def video_duration(path: str) -> float:
    r = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "json", path],
        capture_output=True, text=True, timeout=30)
    try:
        return float(json.loads(r.stdout)["format"]["duration"])
    except Exception:
        return 0.0


def grab_frame(path: str, t: float, width: int | None = None) -> QImage:
    """ffmpeg で t 秒の1コマを取り出す（いちばん正確・元の大きさ）"""
    if not shutil.which("ffmpeg"):
        return QImage()
    cmd = ["ffmpeg", "-v", "error", "-ss", f"{t:.3f}", "-i", path, "-frames:v", "1"]
    if width:
        cmd += ["-vf", f"scale={width}:-2"]
    cmd += ["-f", "image2pipe", "-vcodec", "png", "-"]
    r = subprocess.run(cmd, capture_output=True, timeout=60)
    img = QImage()
    img.loadFromData(r.stdout, "PNG")
    return img


def fmt(t: float) -> str:
    m, s = divmod(max(0.0, t), 60)
    return f"{int(m)}:{s:04.1f}"


class VideoFrameDialog(QDialog):
    FRAME = 1 / 30  # コマ送りの1回分（秒）

    def __init__(self, parent=None, start_dir: str | None = None, path: str | None = None):
        super().__init__(parent)
        self.setWindowTitle("動画から場面を選ぶ")
        self.resize(980, 760)
        self.path = ""
        self.duration = 0.0
        self.result_image: QImage | None = None
        self._start_dir = start_dir or str(Path.home() / "ビデオ")
        self._last_frame = None  # 再生中の最新コマ（QVideoFrame）
        self._seeking = False

        # --- 映像 ---
        self.stack = QStackedWidget()
        self.still = QLabel("「動画を開く」で、きりはり窓やそらみ窓の動画を選んでください")
        self.still.setAlignment(Qt.AlignCenter)
        self.still.setStyleSheet("background:#222; color:#ddd;")
        self.still.setMinimumSize(640, 360)
        self.stack.addWidget(self.still)
        self.player = None
        if HAVE_PLAYER:
            self.video = FrameView()
            self.stack.addWidget(self.video)
            self.player = QMediaPlayer(self)
            self.audio = QAudioOutput(self)
            self.audio.setVolume(0.6)
            self.player.setAudioOutput(self.audio)
            self.sink = QVideoSink(self)
            self.player.setVideoOutput(self.sink)
            self.sink.videoFrameChanged.connect(self._on_frame)
            self.player.positionChanged.connect(self._on_position)
            self.player.durationChanged.connect(self._on_duration)
            self.player.playbackStateChanged.connect(self._on_state)
            self.player.errorOccurred.connect(self._on_error)

        # --- 操作 ---
        self.slider = QSlider(Qt.Horizontal)
        self.slider.setEnabled(False)
        self.slider.sliderMoved.connect(self._slider_moved)
        self.slider.sliderPressed.connect(lambda: setattr(self, "_seeking", True))
        self.slider.sliderReleased.connect(self._slider_released)
        self.time_label = QLabel("0:00.0 / 0:00.0")

        self.play_btn = QPushButton("▶ 再生")
        self.play_btn.setMinimumWidth(96)
        self.play_btn.clicked.connect(self.toggle_play)
        prev_btn = QPushButton("◀ 1コマ")
        prev_btn.clicked.connect(lambda: self.step(-1))
        next_btn = QPushButton("1コマ ▶")
        next_btn.clicked.connect(lambda: self.step(1))
        back_btn = QPushButton("◀◀ 1秒")
        back_btn.clicked.connect(lambda: self.seek(self.position() - 1))
        fwd_btn = QPushButton("1秒 ▶▶")
        fwd_btn.clicked.connect(lambda: self.seek(self.position() + 1))
        self.speed = QComboBox()
        for label, v in (("ゆっくり 0.25倍", 0.25), ("ゆっくり 0.5倍", 0.5), ("ふつう 1倍", 1.0), ("はやく 2倍", 2.0)):
            self.speed.addItem(label, v)
        self.speed.setCurrentIndex(2)
        self.speed.currentIndexChanged.connect(
            lambda i: self.player and self.player.setPlaybackRate(self.speed.itemData(i)))
        self.mute = QPushButton("🔊 音あり")
        self.mute.setCheckable(True)
        self.mute.toggled.connect(self._toggle_mute)
        if not HAVE_PLAYER:
            for w in (self.play_btn, self.speed, self.mute):
                w.setEnabled(False)
            self.play_btn.setToolTip("再生には python3-pyside6.qtmultimedia が必要です")

        self.mark_btn = QPushButton("★ 候補に入れる（S）")
        self.mark_btn.setStyleSheet("font-weight:bold; padding:6px; background:#fff3c4;")
        self.mark_btn.clicked.connect(self.add_candidate)

        # --- 候補 ---
        self.cands = QListWidget()
        self.cands.setViewMode(QListWidget.IconMode)
        self.cands.setFlow(QListWidget.LeftToRight)
        self.cands.setWrapping(False)
        self.cands.setIconSize(QSize(160, 90))
        self.cands.setFixedHeight(140)
        self.cands.setMovement(QListWidget.Static)
        self.cands.setSpacing(6)
        self.cands.itemClicked.connect(self._cand_clicked)
        self.cands.itemDoubleClicked.connect(lambda _: self._accept())
        rm_btn = QPushButton("候補から外す")
        rm_btn.clicked.connect(self._remove_cand)

        open_btn = QPushButton("動画を開く…")
        open_btn.clicked.connect(self._open)
        self.ok_btn = QPushButton("この場面を使う")
        self.ok_btn.setEnabled(False)
        self.ok_btn.setStyleSheet("font-weight:bold; padding:6px;")
        self.ok_btn.clicked.connect(self._accept)
        cancel = QPushButton("やめる")
        cancel.clicked.connect(self.reject)

        r1 = QHBoxLayout()
        r1.addWidget(self.slider, 1)
        r1.addWidget(self.time_label)
        r2 = QHBoxLayout()
        for w in (self.play_btn, back_btn, prev_btn, next_btn, fwd_btn, self.speed, self.mute):
            r2.addWidget(w)
        r2.addStretch()
        r2.addWidget(self.mark_btn)
        r3 = QHBoxLayout()
        r3.addWidget(QLabel("候補（クリックでその場面へ・ダブルクリックで決定）"))
        r3.addStretch()
        r3.addWidget(rm_btn)
        r4 = QHBoxLayout()
        r4.addWidget(open_btn)
        hint = QLabel("スペース: 再生/一時停止　← →: 1コマ　S: 候補に入れる")
        hint.setStyleSheet("color: gray;")
        r4.addWidget(hint)
        r4.addStretch()
        r4.addWidget(cancel)
        r4.addWidget(self.ok_btn)
        lay = QVBoxLayout(self)
        lay.addWidget(self.stack, 1)
        lay.addLayout(r1)
        lay.addLayout(r2)
        lay.addLayout(r3)
        lay.addWidget(self.cands)
        lay.addLayout(r4)

        for key, fn in ((Qt.Key_Space, self.toggle_play), (Qt.Key_Left, lambda: self.step(-1)),
                        (Qt.Key_Right, lambda: self.step(1)), (Qt.Key_S, self.add_candidate)):
            sc = QShortcut(QKeySequence(key), self)
            sc.activated.connect(fn)

        # ffmpeg方式（再生部品なし）のときのプレビュー更新
        self._still_timer = QTimer(self, singleShot=True, interval=200)
        self._still_timer.timeout.connect(self._show_still)
        self._pos_fallback = 0.0

        if path:
            QTimer.singleShot(0, lambda: self.load(path))

    # ---------------- 読み込み ----------------
    def _open(self):
        if not shutil.which("ffmpeg"):
            QMessageBox.warning(self, "ffmpeg がありません",
                                "場面を取り出すには ffmpeg が必要です。\n端末で次を実行してください:\n\nsudo apt install ffmpeg")
            return
        path, _ = QFileDialog.getOpenFileName(self, "動画を開く", self._start_dir,
                                              "動画 (*.mp4 *.mkv *.mov *.webm *.avi)")
        if path:
            self.load(path)

    def load(self, path: str):
        self.path = path
        self.cands.clear()
        self.duration = video_duration(path) if shutil.which("ffprobe") else 0.0
        self.ok_btn.setEnabled(True)
        self.slider.setEnabled(True)
        if self.player:
            self.stack.setCurrentIndex(1)
            self.player.setSource(QUrl.fromLocalFile(path))
            self.player.pause()  # 最初のコマを出す
        else:
            if self.duration <= 0:
                QMessageBox.warning(self, "読めません", "この動画の長さが分かりませんでした。")
                return
            self.slider.setRange(0, int(self.duration * 1000))
            self.seek(self.duration / 3)
        self._update_time()

    # ---------------- 再生 ----------------
    def position(self) -> float:
        if self.player:
            return self.player.position() / 1000
        return self._pos_fallback

    def seek(self, t: float):
        if not self.path:
            return
        dur = self.duration or (self.player.duration() / 1000 if self.player else 0)
        t = max(0.0, min(t, max(0.0, dur - 0.01)))
        if self.player:
            self.player.setPosition(int(t * 1000))
        else:
            self._pos_fallback = t
            self.slider.blockSignals(True)
            self.slider.setValue(int(t * 1000))
            self.slider.blockSignals(False)
            self._still_timer.start()
        self._update_time()

    def step(self, n: int):
        if self.player and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        self.seek(self.position() + n * self.FRAME)

    def toggle_play(self):
        if not self.player or not self.path:
            return
        if self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        else:
            self.player.play()

    def _toggle_mute(self, on):
        if self.player:
            self.audio.setMuted(on)
        self.mute.setText("🔇 音なし" if on else "🔊 音あり")

    def _on_frame(self, frame):
        self._last_frame = frame
        try:
            img = frame.toImage()
        except Exception:
            return
        if not img.isNull():
            self.video.set_image(img)

    def _on_position(self, ms):
        if not self._seeking:
            self.slider.blockSignals(True)
            self.slider.setValue(ms)
            self.slider.blockSignals(False)
        self._update_time()

    def _on_duration(self, ms):
        self.slider.setRange(0, max(1, ms))
        if ms > 0:
            self.duration = ms / 1000
            if self.player.position() == 0:
                self.seek(self.duration / 3)
        self._update_time()

    def _on_state(self, st):
        playing = st == QMediaPlayer.PlaybackState.PlayingState
        self.play_btn.setText("⏸ 一時停止" if playing else "▶ 再生")

    def _on_error(self, *_):
        # 再生できない形式でも、ffmpeg方式で選べるようにする
        if self.player and self.path:
            self.player.stop()
            self.player = None
            self.stack.setCurrentIndex(0)
            self.play_btn.setEnabled(False)
            self.play_btn.setToolTip("この動画は再生できませんでした。スライダーで場面を選んでください")
            if self.duration > 0:
                self.slider.setRange(0, int(self.duration * 1000))
                self.seek(self.duration / 3)

    def _slider_moved(self, v):
        if self.player:
            self.player.setPosition(v)
        else:
            self._pos_fallback = v / 1000
            self._still_timer.start()
        self._update_time()

    def _slider_released(self):
        self._seeking = False
        self._slider_moved(self.slider.value())

    def _update_time(self):
        self.time_label.setText(f"{fmt(self.position())} / {fmt(self.duration)}")

    def _show_still(self):
        img = grab_frame(self.path, self._pos_fallback, 960)
        if not img.isNull():
            self.still.setPixmap(QPixmap.fromImage(img).scaled(
                self.still.size(), Qt.KeepAspectRatio, Qt.SmoothTransformation))

    # ---------------- 候補 ----------------
    def current_image(self, full=True) -> QImage:
        """いま映っている場面の画像。正確さのため ffmpeg で元の大きさで取り出す（無理なら画面のコマ）"""
        t = self.position()
        img = grab_frame(self.path, t) if full else QImage()
        if img.isNull() and self._last_frame is not None:
            try:
                img = self._last_frame.toImage()
            except Exception:
                img = QImage()
        if img.isNull():
            img = grab_frame(self.path, t, 320)
        return img

    def add_candidate(self):
        if not self.path:
            return
        t = self.position()
        img = None
        if self._last_frame is not None:
            try:
                img = self._last_frame.toImage()
            except Exception:
                img = None
        if img is None or img.isNull():
            img = grab_frame(self.path, t, 320)
        if img.isNull():
            return
        icon = QIcon(QPixmap.fromImage(img).scaled(160, 90, Qt.KeepAspectRatio, Qt.SmoothTransformation))
        it = QListWidgetItem(icon, fmt(t))
        it.setData(Qt.UserRole, t)
        self.cands.addItem(it)
        self.cands.setCurrentItem(it)
        self.cands.scrollToItem(it)

    def _cand_clicked(self, it):
        if self.player and self.player.playbackState() == QMediaPlayer.PlaybackState.PlayingState:
            self.player.pause()
        self.seek(it.data(Qt.UserRole))

    def _remove_cand(self):
        row = self.cands.currentRow()
        if row >= 0:
            self.cands.takeItem(row)

    def _accept(self):
        if not self.path:
            return
        if self.player:
            self.player.pause()
        img = self.current_image(full=True)
        if img.isNull():
            QMessageBox.warning(self, "取り出せません", "この場面を取り出せませんでした。")
            return
        self.result_image = img
        self.accept()

    def done(self, r):
        if self.player:
            self.player.stop()
        super().done(r)
