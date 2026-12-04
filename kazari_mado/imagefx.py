"""画像の加工（キャラの縁取りなど）"""
from __future__ import annotations

import numpy as np
from PySide6.QtCore import Qt
from PySide6.QtGui import QColor, QImage

try:
    from scipy import ndimage as _ndi
except Exception:
    _ndi = None


def qimage_to_rgba(img: QImage) -> np.ndarray:
    img = img.convertToFormat(QImage.Format_RGBA8888)
    w, h, bpl = img.width(), img.height(), img.bytesPerLine()
    buf = np.frombuffer(img.constBits(), dtype=np.uint8, count=bpl * h)
    return buf.reshape(h, bpl)[:, : w * 4].reshape(h, w, 4).copy()


def rgba_to_qimage(arr: np.ndarray) -> QImage:
    arr = np.ascontiguousarray(arr)
    h, w = arr.shape[:2]
    return QImage(arr.data, w, h, w * 4, QImage.Format_RGBA8888).copy()


def mirrored(img: QImage) -> QImage:
    try:
        return img.flipped(Qt.Horizontal)
    except AttributeError:
        return img.mirrored(True, False)


def add_outline(img: QImage, width: int, color: QColor) -> QImage:
    """透明部分のまわりに縁取りをつける（ふちは なめらか）"""
    if width <= 0:
        return img
    src = qimage_to_rgba(img)
    pad = width + 2
    h, w = src.shape[:2]
    big = np.zeros((h + pad * 2, w + pad * 2, 4), np.uint8)
    big[pad:pad + h, pad:pad + w] = src
    solid = big[:, :, 3] > 100
    if _ndi is not None:
        dist = _ndi.distance_transform_edt(~solid)
        ring = np.clip(width + 0.5 - dist, 0.0, 1.0)
    else:  # scipy なし: 少しずつ広げる
        ring = solid.astype(np.float32)
        m = solid.copy()
        for _ in range(width):
            n = m.copy()
            n[1:] |= m[:-1]; n[:-1] |= m[1:]; n[:, 1:] |= m[:, :-1]; n[:, :-1] |= m[:, 1:]
            m = n
        ring = m.astype(np.float32)
    out = np.zeros_like(big, dtype=np.float32)
    out[:, :, 0], out[:, :, 1], out[:, :, 2] = color.red(), color.green(), color.blue()
    out[:, :, 3] = ring * 255.0
    # 元の画像を上に重ねる
    fa = big[:, :, 3:4].astype(np.float32) / 255.0
    ba = out[:, :, 3:4] / 255.0
    oa = fa + ba * (1 - fa)
    rgb = (big[:, :, :3] * fa + out[:, :, :3] * ba * (1 - fa)) / np.maximum(oa, 1e-6)
    res = np.dstack([rgb, oa * 255.0]).clip(0, 255).astype(np.uint8)
    return rgba_to_qimage(res)
