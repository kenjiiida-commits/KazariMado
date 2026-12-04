"""かざり窓：キャラ切り出しの計算部分（画面なし）

複数のキャラが並んだ画像から
  1. 背景色を見つける
  2. 背景を透明にする（ふちを なめらかに、背景色のにじみも取る）
  3. キャラを1体ずつ見つけて切り出す
を行います。必要なもの: numpy（scipy があれば速くなります）
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass

import numpy as np

try:
    from scipy import ndimage as _ndi
except Exception:  # scipy が無くても動くようにする
    _ndi = None


# ------------------------------------------------------------
# 小さな道具
# ------------------------------------------------------------
def _label(mask: np.ndarray):
    """つながった領域に番号をふる（4近傍）。戻り値: (番号の配列, 個数)"""
    if _ndi is not None:
        return _ndi.label(mask)
    h, w = mask.shape
    labels = np.zeros((h, w), dtype=np.int32)
    n = 0
    for y0, x0 in zip(*np.nonzero(mask)):
        if labels[y0, x0]:
            continue
        n += 1
        labels[y0, x0] = n
        q = deque([(y0, x0)])
        while q:
            y, x = q.popleft()
            for yy, xx in ((y - 1, x), (y + 1, x), (y, x - 1), (y, x + 1)):
                if 0 <= yy < h and 0 <= xx < w and mask[yy, xx] and not labels[yy, xx]:
                    labels[yy, xx] = n
                    q.append((yy, xx))
    return labels, n


def _dilate(mask: np.ndarray, r: int) -> np.ndarray:
    if r <= 0:
        return mask.copy()
    if _ndi is not None:
        return _ndi.binary_dilation(mask, iterations=r)
    out = mask.copy()
    for _ in range(r):
        m = out.copy()
        m[1:, :] |= out[:-1, :]
        m[:-1, :] |= out[1:, :]
        m[:, 1:] |= out[:, :-1]
        m[:, :-1] |= out[:, 1:]
        out = m
    return out


# ------------------------------------------------------------
# 1. 背景色
# ------------------------------------------------------------
def detect_background_color(rgb: np.ndarray) -> tuple[int, int, int]:
    """画像のふち（外周）で一番多い色を背景色とする"""
    border = np.concatenate([rgb[0], rgb[-1], rgb[:, 0], rgb[:, -1]]).astype(np.int32)
    q = border // 8  # 少しまとめて数える
    keys = q[:, 0] * 1024 + q[:, 1] * 32 + q[:, 2]
    vals, counts = np.unique(keys, return_counts=True)
    top = vals[np.argmax(counts)]
    sel = border[keys == top]
    return tuple(int(v) for v in np.median(sel, axis=0))


# ------------------------------------------------------------
# 2. 背景を透明にする
# ------------------------------------------------------------
@dataclass
class CutoutSettings:
    tolerance: float = 40.0      # 背景色とみなす色の近さ（0〜150くらい）
    clear_holes: bool = True     # 腕と体のすき間など、囲まれた背景も透明にする
    min_hole: int = 30           # これより小さいすき間はそのまま（目のハイライト等を守る）
    hole_strict: float = 12.0    # すき間は「ほぼ背景色そのもの」（平均の色差がこれ以下）だけ消す。肌や白シャツを守る
    edge_width: int = 2          # ふちをなめらかにする幅（px）


def make_alpha(rgb: np.ndarray, bg, s: CutoutSettings):
    """RGB画像から (アルファ 0..1, 色をにじみ補正した RGB) を返す"""
    img = rgb.astype(np.float32)
    bgv = np.array(bg, dtype=np.float32)
    dist = np.sqrt(((img - bgv) ** 2).sum(axis=2))
    bglike = dist < s.tolerance

    labels, n = _label(bglike)
    if n == 0:
        return np.ones(dist.shape, np.float32), rgb.copy()

    sizes = np.bincount(labels.ravel(), minlength=n + 1)
    edge_ids = np.unique(np.concatenate([labels[0], labels[-1], labels[:, 0], labels[:, -1]]))
    is_bg = np.zeros(n + 1, dtype=bool)
    is_bg[edge_ids] = True                      # 外周につながる背景
    if s.clear_holes:
        # 囲まれたすき間: 大きくて、平均すると背景色とほぼ同じ色のものだけ
        dsum = np.bincount(labels.ravel(), weights=dist.ravel(), minlength=n + 1)
        mean_d = dsum / np.maximum(sizes, 1)
        is_bg |= (sizes >= s.min_hole) & (mean_d <= s.hole_strict)
    is_bg[0] = False
    background = is_bg[labels]

    alpha = np.where(background, 0.0, 1.0).astype(np.float32)

    # ふちの帯：背景に接している前景ピクセル
    band = _dilate(background, max(1, s.edge_width)) & ~background
    soft = np.clip((dist - s.tolerance * 0.5) / (s.tolerance * 2.0), 0.0, 1.0)
    alpha[band] = soft[band]

    # 背景色のにじみを取る: 見た目の色 = a*本当の色 + (1-a)*背景色
    out = img.copy()
    a = alpha[band][:, None]
    safe = np.maximum(a, 0.05)
    out[band] = np.clip((img[band] - (1.0 - a) * bgv) / safe, 0, 255)
    return alpha, out.astype(np.uint8)


# ------------------------------------------------------------
# 3. 1体ずつ見つける
# ------------------------------------------------------------
@dataclass
class FoundObject:
    x: int
    y: int
    w: int
    h: int
    area: int
    likely_character: bool  # 文字や小さなゴミではなさそうか


def find_objects(alpha: np.ndarray, join: int = 6, min_ratio: float = 0.25):
    """見えている部分のかたまりを探す。join px 以内のパーツ（髪の先など）は同じキャラとしてまとめる"""
    visible = alpha > 0.5
    grouped = _dilate(visible, join)
    labels, n = _label(grouped)
    objs: list[FoundObject] = []
    if n == 0:
        return objs
    areas = np.bincount(labels[visible], minlength=n + 1)
    slices = _ndi.find_objects(labels) if _ndi is not None else None
    for i in range(1, n + 1):
        if slices is not None:
            sl = slices[i - 1]
            ys, xs = sl[0], sl[1]
            y0, y1, x0, x1 = ys.start, ys.stop, xs.start, xs.stop
        else:
            yy, xx = np.nonzero(labels == i)
            y0, y1, x0, x1 = yy.min(), yy.max() + 1, xx.min(), xx.max() + 1
        objs.append(FoundObject(int(x0), int(y0), int(x1 - x0), int(y1 - y0), int(areas[i]), False))
    if not objs:
        return objs
    biggest = max(o.area for o in objs)
    for o in objs:
        tall_enough = o.h >= o.w * 0.6  # 横長の帯（タイトル文字）は外す
        o.likely_character = o.area >= biggest * min_ratio and tall_enough
    objs = [o for o in objs if o.area >= 50]
    objs.sort(key=lambda o: (o.x, o.y))
    return objs


def crop_rgba(rgba: np.ndarray, box, margin: int = 8) -> np.ndarray:
    """箱の範囲を切り出し、余白をつけた RGBA を返す。
    箱の中の『ほかのキャラのはみ出し』は消すため、いちばん大きなかたまりだけ残す。"""
    x, y, w, h = box
    H, W = rgba.shape[:2]
    x0, y0 = max(0, x), max(0, y)
    x1, y1 = min(W, x + w), min(H, y + h)
    part = rgba[y0:y1, x0:x1].copy()
    vis = part[:, :, 3] > 0
    labels, n = _label(_dilate(vis, 6))
    if n > 1:
        areas = np.bincount(labels[vis], minlength=n + 1)
        keep = labels == int(np.argmax(areas))
        part[~keep, 3] = 0
    # 透明なふちを詰めてから余白をつける
    ys, xs = np.nonzero(part[:, :, 3] > 0)
    if len(ys):
        part = part[ys.min():ys.max() + 1, xs.min():xs.max() + 1]
    ph, pw = part.shape[:2]
    out = np.zeros((ph + margin * 2, pw + margin * 2, 4), dtype=np.uint8)
    out[margin:margin + ph, margin:margin + pw] = part
    return out


def cutout(rgb: np.ndarray, bg=None, settings: CutoutSettings | None = None):
    """まとめて実行: (RGBA全体, 背景色, 見つかったもの一覧)"""
    s = settings or CutoutSettings()
    if bg is None:
        bg = detect_background_color(rgb)
    alpha, color = make_alpha(rgb, bg, s)
    rgba = np.dstack([color, (alpha * 255).round().astype(np.uint8)])
    rgba[alpha == 0, :3] = 0
    return rgba, bg, find_objects(alpha)
