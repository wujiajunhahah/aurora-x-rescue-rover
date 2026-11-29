"""可走区域感知：单目深度（Depth-Anything-V2-Small，相对深度）+ 地面平面。

颜色分割在办公室里不可靠（灰桌腿、白柜子和灰地毯分不开，2026-11-27 真车素材）。深度不看颜色：
1. 模型输出相对「近度」（越大越近，只差一个缩放和偏移，不是米）。
2. 平地上，近度随行数线性变化（地面距离 d = h·f/(v − v₀)，近度 ∝ 1/d ∝ v − v₀）。
   用画面底部（车正前方，基本是地面）每一行的中位近度拟合这条直线。
3. 某个像素比「同一行的地面」明显更近 → 是从地上竖起来的东西（桌腿、柜子、椅子脚）。
4. 每一列从下往上找第一段连续的「更近」像素 → 障碍物底边 → 按地面几何换算成距离。
模型 Apache-2.0，权重不入库（首次运行从 Hugging Face 下载到本机缓存，约 99 MB）。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

from .types import FreeSpace, group_by_bearing

MODEL_ID = "depth-anything/Depth-Anything-V2-Small-hf"


@dataclass(frozen=True)
class DepthConfig:
    hfov_deg: float = 61.3
    cam_height_m: float = 0.10
    horizon_row: float | None = None  # None = 画面正中（摄像头水平）
    max_range_m: float = (
        1.2  # 只看这么远：更远的地面被模型压扁，变化率也小，会误报（3 m 范围、0.3 m 一步够用）
    )
    bearings: int = 31
    col_step: int = 2
    run_px: int = 4  # 连续这么多像素「比地面近」才算障碍
    ref_rows: tuple[float, float] = (0.70, 0.98)  # 拟合地面直线用的行（画面高度比例）
    ref_cols: tuple[float, float] = (0.30, 0.70)
    nearer: float = 1.15  # （旧方法，保留作对照）比同行地面近这么多倍才算障碍
    flat: float = 0.35  # 竖直方向近度变化率不到地面的这么多倍 = 竖着的东西（障碍物）
    grad_px: int = 6  # 算竖直变化率用的行距
    input_size: int = 252  # 模型输入短边（14 的倍数）；越小越快
    device: str = "cpu"


class DepthModel:
    """可走区域估计器：``estimate(frame_bgr) -> FreeSpace``（方位相对摄像头朝向）。"""

    def __init__(self, cfg: DepthConfig = DepthConfig()):
        self.cfg = cfg
        self._pipe = None
        self.last_near = None  # 最近一帧的近度图（调试 / 画图用）
        self.last_obstacle = None  # 最近一帧「比地面近」的掩码

    def _model(self):
        if self._pipe is None:
            from transformers import pipeline

            self._pipe = pipeline("depth-estimation", model=MODEL_ID, device=self.cfg.device)
        return self._pipe

    def nearness(self, frame_bgr):
        """相对近度图（和输入同大小，越大越近）。"""
        import cv2
        import numpy as np
        from PIL import Image

        c = self.cfg
        hh, ww = frame_bgr.shape[:2]
        scale = c.input_size / min(hh, ww)
        size = (int(round(ww * scale / 14)) * 14, int(round(hh * scale / 14)) * 14)
        rgb = cv2.cvtColor(cv2.resize(frame_bgr, size), cv2.COLOR_BGR2RGB)
        out = self._model()(Image.fromarray(rgb))["predicted_depth"]
        near = out.squeeze().float().cpu().numpy()
        return cv2.resize(near, (ww, hh), interpolation=cv2.INTER_LINEAR).astype(np.float32)

    def floor_line(self, near):
        """地面近度随行数的直线：用参考区每行的中位数做最小二乘。返回 (斜率, 截距)。"""
        import numpy as np

        c = self.cfg
        hh, ww = near.shape
        r0, r1 = int(c.ref_rows[0] * hh), int(c.ref_rows[1] * hh)
        q0, q1 = int(c.ref_cols[0] * ww), int(c.ref_cols[1] * ww)
        rows = np.arange(r0, r1)
        med = np.median(near[r0:r1, q0:q1], axis=1)
        a, b = np.polyfit(rows, med, 1)
        return float(a), float(b)

    def estimate(self, frame_bgr) -> FreeSpace:
        import numpy as np

        c = self.cfg
        near = self.nearness(frame_bgr)
        a, b = self.floor_line(near)
        hh, ww = near.shape
        # 地面上越往下越近：近度对行数的变化率约等于斜率 a（> 0）。竖着的东西（柜子面、桌腿）
        # 往上走近度几乎不变 → 变化率远小于 a。看变化率不看绝对值：模型的缩放/偏移、
        # 画面底部的非线性（镜头畸变）都不影响。
        import cv2

        k = c.grad_px
        sm = cv2.GaussianBlur(near, (5, 5), 0)
        grad = np.zeros_like(sm)
        grad[k:-k] = (sm[2 * k :] - sm[: -2 * k]) / (2 * k)
        # 地面的变化率随距离变小（模型把远处压扁），所以每一行只和「这一行的地面」比：
        # 每行变化率的 75 分位数当作这一行地面的变化率（每行总能看到一些地面，地面变化率最大）
        row_floor = np.percentile(grad, 75, axis=1)[:, None]
        obstacle = grad < c.flat * np.maximum(row_floor, 0.2 * max(a, 1e-6))
        f = (ww / 2) / math.tan(math.radians(c.hfov_deg / 2))
        v0 = hh / 2 if c.horizon_row is None else c.horizon_row
        top = int(v0 + c.cam_height_m * f / c.max_range_m)  # max_range 之外的行不判断
        obstacle[:top] = False
        obstacle[hh - k :] = False  # 最底下几行算不了变化率
        self.last_near, self.last_obstacle = near, obstacle

        per_col = []
        for u in range(0, ww, c.col_step):
            col = obstacle[:, u]
            hit, run = None, 0
            for v in range(hh - 1, int(v0), -1):
                run = run + 1 if col[v] else 0
                if run >= c.run_px:
                    hit = v + run - 1
                    break
            dist = c.max_range_m
            if hit is not None:
                dist = min(c.max_range_m, c.cam_height_m * f / max(hit - v0, 1))
            per_col.append((math.degrees(math.atan2(u - ww / 2, f)), dist))
        return group_by_bearing(per_col, c.hfov_deg, c.bearings, c.max_range_m)
