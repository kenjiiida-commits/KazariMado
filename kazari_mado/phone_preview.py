"""スマホのYouTubeで見たときの大きさで確認する"""
from __future__ import annotations

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QImage, QPainter, QPainterPath, QPixmap
from PySide6.QtWidgets import (
    QCheckBox, QDialog, QHBoxLayout, QLabel, QLineEdit, QPushButton, QScrollArea, QVBoxLayout,
)


class PhonePreviewDialog(QDialog):
    def __init__(self, thumb: QImage, title: str = "", channel: str = "いいだけんじ", parent=None):
        super().__init__(parent)
        self.setWindowTitle("スマホで確認")
        self.resize(900, 760)
        self.thumb = thumb
        self.channel = channel

        self.title_edit = QLineEdit(title or "動画のタイトル（ここに入れると一緒に確認できます）")
        self.title_edit.textChanged.connect(self._draw)
        self.dark = QCheckBox("ダークモード")
        self.dark.setChecked(True)
        self.dark.toggled.connect(self._draw)
        top = QHBoxLayout()
        top.addWidget(QLabel("タイトル"))
        top.addWidget(self.title_edit, 1)
        top.addWidget(self.dark)

        self.canvas = QLabel()
        self.canvas.setAlignment(Qt.AlignTop | Qt.AlignHCenter)
        area = QScrollArea()
        area.setWidget(self.canvas)
        area.setWidgetResizable(True)

        note = QLabel("実際のスマホ画面と同じくらいの大きさです。いちばん小さい「関連動画」でも文字が読めるか見てください。")
        note.setWordWrap(True)
        close = QPushButton("閉じる")
        close.clicked.connect(self.accept)
        lay = QVBoxLayout(self)
        lay.addLayout(top)
        lay.addWidget(note)
        lay.addWidget(area, 1)
        lay.addWidget(close, 0, Qt.AlignRight)
        self._draw()

    def _draw(self, *_):
        dark = self.dark.isChecked()
        bg = QColor("#0f0f0f") if dark else QColor("#ffffff")
        fg = QColor("#f1f1f1") if dark else QColor("#0f0f0f")
        sub = QColor("#aaaaaa") if dark else QColor("#606060")
        title = self.title_edit.text()
        W = 840
        pm = QPixmap(W, 820)
        pm.fill(bg)
        p = QPainter(pm)
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        p.setRenderHint(QPainter.Antialiasing)
        f = QFont("Noto Sans CJK JP")

        def thumb(r: QRectF):
            path = QPainterPath()
            path.addRoundedRect(r, 8, 8)
            p.save()
            p.setClipPath(path)
            p.drawImage(r, self.thumb)
            p.restore()
            # YouTubeの再生時間の表示
            bw, bh = max(30, r.width() * 0.13), max(15, r.height() * 0.11)
            br = QRectF(r.right() - bw - 4, r.bottom() - bh - 4, bw, bh)
            p.setPen(Qt.NoPen)
            p.setBrush(QColor(0, 0, 0, 200))
            p.drawRoundedRect(br, 3, 3)
            bf = QFont("Noto Sans CJK JP")
            bf.setPixelSize(int(bh * 0.7))
            bf.setBold(True)
            p.setFont(bf)
            p.setPen(Qt.white)
            p.drawText(br, Qt.AlignCenter, "12:34")

        def label(x, y, text):
            p.setPen(sub)
            f.setPixelSize(13)
            p.setFont(f)
            p.drawText(x, y, text)

        # 1. ホーム画面（大きい）
        label(20, 24, "ホーム画面（いちばん大きい）")
        thumb(QRectF(20, 34, 390, 219))
        f.setPixelSize(15)
        f.setBold(True)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(20, 260, 390, 42), Qt.TextWordWrap, title)
        f.setBold(False)
        label(20, 320, f"{self.channel}・1万 回視聴・1日前")

        # 2. 検索結果
        label(440, 24, "検索結果")
        thumb(QRectF(440, 34, 240, 135))
        f.setPixelSize(13)
        p.setFont(f)
        p.setPen(fg)
        p.drawText(QRectF(440, 175, 240, 38), Qt.TextWordWrap, title)

        # 3. 関連動画（いちばん小さい）を3つ並べる
        label(20, 370, "関連動画（いちばん小さい・ほかの動画と並んだとき）")
        y = 384
        for i in range(3):
            r = QRectF(20, y, 168, 94)
            if i == 1:
                thumb(r)
                p.setPen(fg)
                f.setPixelSize(13)
                p.setFont(f)
                p.drawText(QRectF(198, y, 360, 40), Qt.TextWordWrap, title)
                label(198, y + 58, self.channel)
            else:
                p.fillRect(r, QColor("#3a3a3a") if dark else QColor("#d8d8d8"))
                p.setPen(sub)
                p.drawText(r, Qt.AlignCenter, "ほかの動画")
                p.fillRect(QRectF(198, y + 8, 300, 12), QColor("#333") if dark else QColor("#e5e5e5"))
                p.fillRect(QRectF(198, y + 28, 200, 12), QColor("#333") if dark else QColor("#e5e5e5"))
            y += 108
        p.end()
        self.canvas.setPixmap(pm)
