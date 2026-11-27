"""可走区域感知：单目地面颜色分割（Ulrich & Nourbakhsh 2000 的自适应版本）+ 地面几何。

1. 地面模型：画面底部中间一块（车正前方约 25~35 cm，开局时车前要空着）的色调 / 亮度直方图；
   之后只在这块区域看起来仍像地面时慢慢更新（换房间、灯光变化也能跟上，不用预设地面颜色）。
2. 每一列从下往上找第一段「连续不像地面」的像素 → 那一行就是障碍物的底边。
3. 地面几何：摄像头离地 h、水平朝前，画面第 v 行在地平线下 (v − v₀) 像素，
   对应的地面距离 d = h · f / (v − v₀)（f 是焦距像素数）；第 u 列的方位 = atan((u − cx) / f)。
已知局限：和地面同色的东西（灰色桌腿 vs 灰色地毯）看不出来；悬空的东西（桌面）不算障碍。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import FreeSpace


@dataclass(frozen=True)
class FloorConfig:
    hfov_deg: float = 61.3  # 真车标定值
    cam_height_m: float = 0.10
    horizon_row: float | None = None  # 地平线在第几行；None = 画面正中（摄像头水平）
    max_range_m: float = 2.0
    bearings: int = 31  # 输出多少个方向
    col_step: int = 2  # 每隔几列算一次
    run_px: int = 4  # 连续这么多像素不像地面才算障碍（抗噪）
    ref_rows: tuple[float, float] = (0.85, 0.98)  # 地面参考区：画面这几行（车前约 0.25~0.32 m）
    ref_cols: tuple[float, float] = (0.35, 0.65)  # 和这一段宽度
    bins: int = 32
    smooth_bins: int = 3  # 直方图两边各抹开几格（Ulrich：低通滤波），容忍远近亮度渐变
    hue_thresh: float = 0.004  # 某个色调在地面直方图里占比低于它就不像地面
    val_thresh: float = 0.004
    min_sat: int = 40  # 饱和度低于它色调没意义（灰色地毯大多如此），只看亮度
    learn_rate: float = 0.1  # 地面模型更新速度
    match_min: float = 0.6  # 参考区本身有这么多像素像地面，才用它更新模型（否则车前可能有东西）


class FloorModel:
    """可走区域估计器：``estimate(frame_bgr) -> FreeSpace``（方位相对摄像头朝向）。"""

    def __init__(self, cfg: FloorConfig = FloorConfig()):
        self.cfg = cfg
        self.hue = None  # 地面色调直方图（归一化）
        self.val = None  # 地面亮度直方图
        self.last_mask = None  # 最近一帧「像地面」的掩码（调试 / 画图用）

    # ---------------- 地面模型 ----------------
    def _hists(self, hsv, mask=None):
        import cv2

        c = self.cfg
        valid_h = (hsv[..., 1] >= c.min_sat).astype("uint8") * 255
        if mask is not None:
            valid_h = cv2.bitwise_and(valid_h, mask)
        import numpy as np

        h = cv2.calcHist([hsv], [0], valid_h, [c.bins], [0, 180]).ravel()
        v = cv2.calcHist([hsv], [2], mask, [c.bins], [0, 256]).ravel()
        k = np.ones(2 * c.smooth_bins + 1) / (2 * c.smooth_bins + 1)
        h, v = np.convolve(h, k, "same"), np.convolve(v, k, "same")
        return h / max(h.sum(), 1.0), v / max(v.sum(), 1.0)

    def _ref_mask(self, shape):
        import numpy as np

        hh, ww = shape[:2]
        c = self.cfg
        m = np.zeros((hh, ww), "uint8")
        r0, r1 = int(c.ref_rows[0] * hh), int(c.ref_rows[1] * hh)
        q0, q1 = int(c.ref_cols[0] * ww), int(c.ref_cols[1] * ww)
        m[r0:r1, q0:q1] = 255
        return m

    def _floor_mask(self, hsv):
        import numpy as np

        c = self.cfg
        hb = (hsv[..., 0].astype("int32") * c.bins // 180).clip(0, c.bins - 1)
        vb = (hsv[..., 2].astype("int32") * c.bins // 256).clip(0, c.bins - 1)
        val_ok = self.val[vb] >= c.val_thresh
        hue_ok = (hsv[..., 1] < c.min_sat) | (self.hue[hb] >= c.hue_thresh)
        return np.logical_and(val_ok, hue_ok)

    def learn(self, frame_bgr) -> None:
        """用参考区学地面（开局时调用一次；之后 estimate 会自己慢慢更新）。"""
        import cv2

        hsv = cv2.cvtColor(cv2.GaussianBlur(frame_bgr, (5, 5), 0), cv2.COLOR_BGR2HSV)
        self.hue, self.val = self._hists(hsv, self._ref_mask(hsv.shape))

    # ---------------- 可走区域 ----------------
    def estimate(self, frame_bgr) -> FreeSpace:
        import cv2
        import numpy as np

        c = self.cfg
        hsv = cv2.cvtColor(cv2.GaussianBlur(frame_bgr, (5, 5), 0), cv2.COLOR_BGR2HSV)
        if self.hue is None:
            self.hue, self.val = self._hists(hsv, self._ref_mask(hsv.shape))
        floor = self._floor_mask(hsv).astype("uint8")
        kernel = np.ones((5, 5), "uint8")  # 去掉零星噪点：开运算再闭运算
        floor = (
            cv2.morphologyEx(
                cv2.morphologyEx(floor, cv2.MORPH_OPEN, kernel), cv2.MORPH_CLOSE, kernel
            )
            > 0
        )
        self.last_mask = floor
        ref = self._ref_mask(hsv.shape) > 0
        if floor[ref].mean() >= c.match_min:  # 车前看起来仍是地面：慢慢跟上光照 / 地面变化
            h, v = self._hists(hsv, self._ref_mask(hsv.shape))
            a = c.learn_rate
            self.hue, self.val = (1 - a) * self.hue + a * h, (1 - a) * self.val + a * v

        hh, ww = floor.shape
        f = (ww / 2) / math.tan(math.radians(c.hfov_deg / 2))
        v0 = hh / 2 if c.horizon_row is None else c.horizon_row
        cols = range(0, ww, c.col_step)
        per_col = []
        for u in cols:
            col = ~floor[:, u]
            hit = None
            run = 0
            for v in range(hh - 1, int(v0), -1):  # 从下往上
                run = run + 1 if col[v] else 0
                if run >= c.run_px:
                    hit = v + run - 1  # 障碍物底边（这一段的最下面一行）
                    break
            dist = (
                c.max_range_m
                if hit is None
                else min(c.max_range_m, c.cam_height_m * f / max(hit - v0, 1))
            )
            per_col.append((math.degrees(math.atan2(u - ww / 2, f)), dist))
        return _group(per_col, c.hfov_deg, c.bearings, c.max_range_m)


def _group(per_col, hfov: float, n: int, max_range: float) -> FreeSpace:
    """把每一列的距离合并成 n 个方向，每个方向取最近的。"""
    step = hfov / (n - 1)
    out = []
    for k in range(n):
        b = -hfov / 2 + k * step
        ds = [d for cb, d in per_col if abs(cb - b) <= step / 2]
        out.append(min(ds) if ds else max_range)
    return FreeSpace(tuple(-hfov / 2 + k * step for k in range(n)), tuple(out), max_range)
