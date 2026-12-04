"""サムネの上に置くもの：文字・画像（キャラ）・効果パーツ"""
from __future__ import annotations

import math
import random

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import (
    QBrush, QColor, QFont, QFontMetricsF, QImage, QPainter, QPainterPath, QPen, QPixmap,
    QPolygonF,
)
from PySide6.QtWidgets import QGraphicsDropShadowEffect, QGraphicsItem

from .imagefx import add_outline, mirrored

CANVAS_W, CANVAS_H = 1280, 720
DEFAULT_FONT = "Noto Sans CJK JP"


def _sel_pen():
    p = QPen(QColor(0, 150, 255), 2, Qt.DashLine)
    p.setCosmetic(True)
    return p


class KazariItem(QGraphicsItem):
    """共通：中心が原点。移動・選択・大きさ・回転・影"""
    kind = "base"

    def __init__(self):
        super().__init__()
        self.setFlags(QGraphicsItem.ItemIsMovable | QGraphicsItem.ItemIsSelectable)
        self.shadow = False

    # 影（ぼかし付き）
    def set_shadow(self, on: bool):
        self.shadow = on
        if on:
            e = QGraphicsDropShadowEffect()
            e.setBlurRadius(24)
            e.setOffset(8, 8)
            e.setColor(QColor(0, 0, 0, 170))
            self.setGraphicsEffect(e)
        else:
            self.setGraphicsEffect(None)

    def base_dict(self):
        return {"kind": self.kind, "x": self.x(), "y": self.y(), "rot": self.rotation(),
                "scale": self.scale(), "z": self.zValue(), "shadow": self.shadow}

    def apply_base(self, d):
        self.setPos(d.get("x", CANVAS_W / 2), d.get("y", CANVAS_H / 2))
        self.setRotation(d.get("rot", 0))
        self.setScale(d.get("scale", 1))
        self.setZValue(d.get("z", 0))
        self.set_shadow(d.get("shadow", False))

    def paint_selection(self, p: QPainter):
        if self.isSelected():
            p.setBrush(Qt.NoBrush)
            p.setPen(_sel_pen())
            p.drawRect(self.boundingRect())


# ------------------------------------------------------------
# 文字（縁取り2重）
# ------------------------------------------------------------
class TextItem(KazariItem):
    kind = "text"

    def __init__(self, text="ここに文字"):
        super().__init__()
        self.text = text
        self.family = DEFAULT_FONT
        self.size = 110
        self.bold = True
        self.fill = QColor("#ffeb3b")
        self.line1 = QColor("#000000")
        self.width1 = 10
        self.line2 = QColor("#ffffff")
        self.width2 = 0
        self._path = QPainterPath()
        self.rebuild()

    def font(self):
        f = QFont(self.family)
        f.setPixelSize(int(self.size))
        f.setBold(self.bold)
        f.setWeight(QFont.Black if self.bold else QFont.Normal)
        return f

    def rebuild(self):
        self.prepareGeometryChange()
        f = self.font()
        fm = QFontMetricsF(f)
        lines = self.text.split("\n") or [""]
        path = QPainterPath()
        lh = fm.height() * 1.05
        for i, line in enumerate(lines):
            w = fm.horizontalAdvance(line)
            path.addText(-w / 2, i * lh + fm.ascent(), f, line)
        r = path.boundingRect()
        path.translate(-r.center())
        self._path = path
        self.update()

    def boundingRect(self):
        m = self.width1 + self.width2 + 4
        return self._path.boundingRect().adjusted(-m, -m, m, m)

    def shape(self):
        p = QPainterPath()
        p.addRect(self.boundingRect())
        return p

    def paint(self, p: QPainter, *_):
        p.setRenderHint(QPainter.Antialiasing)
        for color, width in ((self.line2, self.width1 + self.width2), (self.line1, self.width1)):
            if width > 0 and color.alpha() > 0:
                pen = QPen(color, width * 2, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)
                p.strokePath(self._path, pen)
        p.fillPath(self._path, self.fill)
        self.paint_selection(p)

    def to_dict(self):
        d = self.base_dict()
        d.update(text=self.text, family=self.family, size=self.size, bold=self.bold,
                 fill=self.fill.name(QColor.HexArgb), line1=self.line1.name(QColor.HexArgb),
                 width1=self.width1, line2=self.line2.name(QColor.HexArgb), width2=self.width2)
        return d

    @classmethod
    def from_dict(cls, d):
        it = cls(d.get("text", ""))
        it.family = d.get("family", DEFAULT_FONT)
        it.size = d.get("size", 110)
        it.bold = d.get("bold", True)
        it.fill = QColor(d.get("fill", "#ffeb3b"))
        it.line1 = QColor(d.get("line1", "#000000"))
        it.width1 = d.get("width1", 10)
        it.line2 = QColor(d.get("line2", "#ffffff"))
        it.width2 = d.get("width2", 0)
        it.rebuild()
        it.apply_base(d)
        return it


# ------------------------------------------------------------
# 画像（キャラなど）：縁取り・左右反転
# ------------------------------------------------------------
class ImageItem(KazariItem):
    kind = "image"

    def __init__(self, path: str):
        super().__init__()
        self.path = path
        self.src = QImage(path)
        self.outline = 0
        self.outline_color = QColor("#ffffff")
        self.flip = False
        self._pix = QPixmap()
        self.rebuild()

    def rebuild(self):
        self.prepareGeometryChange()
        img = self.src
        if img.isNull():
            img = QImage(200, 200, QImage.Format_ARGB32)
            img.fill(QColor(200, 0, 0, 120))
        if self.flip:
            img = mirrored(img)
        img = add_outline(img, int(self.outline), self.outline_color)
        self._pix = QPixmap.fromImage(img)
        self.update()

    def boundingRect(self):
        w, h = self._pix.width(), self._pix.height()
        return QRectF(-w / 2, -h / 2, w, h)

    def paint(self, p: QPainter, *_):
        p.setRenderHint(QPainter.SmoothPixmapTransform)
        r = self.boundingRect()
        p.drawPixmap(r.topLeft(), self._pix)
        self.paint_selection(p)

    def to_dict(self):
        d = self.base_dict()
        d.update(path=self.path, outline=self.outline,
                 outline_color=self.outline_color.name(QColor.HexArgb), flip=self.flip)
        return d

    @classmethod
    def from_dict(cls, d):
        it = cls(d["path"])
        it.outline = d.get("outline", 0)
        it.outline_color = QColor(d.get("outline_color", "#ffffff"))
        it.flip = d.get("flip", False)
        it.rebuild()
        it.apply_base(d)
        return it


# ------------------------------------------------------------
# 効果パーツ
# ------------------------------------------------------------
EFFECTS = {
    "shuchusen": "集中線",
    "ase": "汗マーク",
    "bikkuri": "！マーク",
    "yajirushi": "矢印",
    "maru": "丸囲み",
}

EFFECT_DEFAULTS = {
    "shuchusen": dict(color="#000000", w=CANVAS_W, h=CANVAS_H, amount=90, inner=55),
    "ase": dict(color="#6ec6ff", w=80, h=120),
    "bikkuri": dict(color="#ff3030", w=90, h=220),
    "yajirushi": dict(color="#ff3030", w=300, h=130),
    "maru": dict(color="#ff2020", w=360, h=240, amount=14),
}


class EffectItem(KazariItem):
    kind = "effect"

    def __init__(self, effect: str):
        super().__init__()
        self.effect = effect
        d = EFFECT_DEFAULTS[effect]
        self.color = QColor(d["color"])
        self.w = d["w"]
        self.h = d["h"]
        self.amount = d.get("amount", 0)   # 集中線: 線の数 / 丸囲み: 線の太さ
        self.inner = d.get("inner", 0)     # 集中線: 中心の空き（%）
        self.seed = random.randint(1, 10_000)

    def boundingRect(self):
        m = 12 + (self.amount if self.effect == "maru" else 0)
        return QRectF(-self.w / 2 - m, -self.h / 2 - m, self.w + m * 2, self.h + m * 2)

    def paint(self, p: QPainter, *_):
        p.setRenderHint(QPainter.Antialiasing)
        getattr(self, "_paint_" + self.effect)(p)
        self.paint_selection(p)

    def _outline_pen(self, w=6, color=Qt.white):
        return QPen(QColor(color), w, Qt.SolidLine, Qt.RoundCap, Qt.RoundJoin)

    def _paint_shuchusen(self, p):
        rnd = random.Random(self.seed)
        rx, ry = self.w / 2, self.h / 2
        ix, iy = rx * self.inner / 100, ry * self.inner / 100
        far = math.hypot(rx, ry) * 1.1
        p.setPen(Qt.NoPen)
        p.setBrush(self.color)
        n = max(10, int(self.amount))
        p.save()
        clip = QPainterPath()
        clip.addRect(QRectF(-rx, -ry, self.w, self.h))
        p.setClipPath(clip)
        for i in range(n):
            a = (i + rnd.random() * 0.8) / n * math.tau
            start = 1.0 + rnd.random() * 0.35        # 中心の空きから少し外で始まる
            spread = 0.004 + rnd.random() * 0.012     # 線の太さ（角度）
            tip = QPointF(math.cos(a) * ix * start, math.sin(a) * iy * start)
            b1 = QPointF(math.cos(a - spread) * far, math.sin(a - spread) * far)
            b2 = QPointF(math.cos(a + spread) * far, math.sin(a + spread) * far)
            p.drawPolygon(QPolygonF([tip, b1, b2]))
        p.restore()

    def _paint_ase(self, p):
        w, h = self.w, self.h
        path = QPainterPath(QPointF(0, -h / 2))
        path.cubicTo(w * 0.15, -h * 0.15, w / 2, h * 0.05, w / 2, h * 0.22)
        path.arcTo(QRectF(-w / 2, h / 2 - w, w, w), 0, -180)
        path.cubicTo(-w / 2, h * 0.05, -w * 0.15, -h * 0.15, 0, -h / 2)
        p.setPen(self._outline_pen(5, "#1b4f80"))
        p.setBrush(self.color)
        p.drawPath(path)
        p.setPen(Qt.NoPen)
        p.setBrush(QColor(255, 255, 255, 200))
        p.drawEllipse(QRectF(-w * 0.28, h * 0.05, w * 0.18, w * 0.3))

    def _paint_bikkuri(self, p):
        w, h = self.w, self.h
        bar = QPainterPath()
        bar.moveTo(-w / 2, -h / 2 + w / 2)
        bar.arcTo(QRectF(-w / 2, -h / 2, w, w), 180, -180)
        bar.lineTo(w * 0.18, h / 2 - w * 0.95)
        bar.lineTo(-w * 0.18, h / 2 - w * 0.95)
        bar.closeSubpath()
        bar.addEllipse(QRectF(-w * 0.3, h / 2 - w * 0.6, w * 0.6, w * 0.6))
        p.setPen(self._outline_pen(max(4, w * 0.12), "#ffffff"))
        p.setBrush(self.color)
        p.drawPath(bar)

    def _paint_yajirushi(self, p):
        w, h = self.w, self.h
        head = min(w * 0.45, h)
        t = h * 0.42
        pts = [QPointF(-w / 2, -t / 2), QPointF(w / 2 - head, -t / 2), QPointF(w / 2 - head, -h / 2),
               QPointF(w / 2, 0), QPointF(w / 2 - head, h / 2), QPointF(w / 2 - head, t / 2),
               QPointF(-w / 2, t / 2)]
        p.setPen(self._outline_pen(8, "#ffffff"))
        p.setBrush(self.color)
        p.drawPolygon(QPolygonF(pts))

    def _paint_maru(self, p):
        p.setBrush(Qt.NoBrush)
        p.setPen(QPen(QColor("#ffffff"), self.amount + 8))
        p.drawEllipse(QRectF(-self.w / 2, -self.h / 2, self.w, self.h))
        p.setPen(QPen(self.color, self.amount))
        p.drawEllipse(QRectF(-self.w / 2, -self.h / 2, self.w, self.h))

    def set_size(self, w, h):
        self.prepareGeometryChange()
        self.w, self.h = w, h
        self.update()

    def to_dict(self):
        d = self.base_dict()
        d.update(effect=self.effect, color=self.color.name(QColor.HexArgb), w=self.w, h=self.h,
                 amount=self.amount, inner=self.inner, seed=self.seed)
        return d

    @classmethod
    def from_dict(cls, d):
        it = cls(d["effect"])
        it.color = QColor(d.get("color", it.color.name()))
        it.w, it.h = d.get("w", it.w), d.get("h", it.h)
        it.amount = d.get("amount", it.amount)
        it.inner = d.get("inner", it.inner)
        it.seed = d.get("seed", it.seed)
        it.apply_base(d)
        return it


def item_from_dict(d):
    return {"text": TextItem, "image": ImageItem, "effect": EffectItem}[d["kind"]].from_dict(d)
