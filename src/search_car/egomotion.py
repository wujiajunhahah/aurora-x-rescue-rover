"""从两帧画面估计车自身的运动（纯函数，不碰硬件）。

- image_shift：整体水平平移（相位相关）→ 舵机转角、原地转角
- image_change：缩略图平均灰度差 → 车到底动没动
- focus_of_expansion：前进时景物从一点向外散开，这一点就是车真正前进的方向 → 舵机中心
输入都是灰度图（uint8 或 float32，0~255）。
"""

from __future__ import annotations

from dataclasses import dataclass


def image_shift(a, b) -> tuple[float, float]:
    """b 相对 a 的水平平移（像素）和置信度。"""
    import cv2
    import numpy as np  # 用到时才导入：控制台其他部分和 CI 不依赖 numpy

    win = cv2.createHanningWindow(a.shape[::-1], cv2.CV_32F)
    # OpenCV 5 的 phaseCorrelate 会把窗函数原地乘进输入图像，必须传副本
    (dx, _), resp = cv2.phaseCorrelate(np.float32(a).copy(), np.float32(b).copy(), win)
    return dx, resp


def image_change(a, b) -> float:
    """两帧 32×24 缩略图的平均灰度差（0~1）：车动了就大，静止时只有噪声。"""
    import cv2
    import numpy as np  # 用到时才导入：控制台其他部分和 CI 不依赖 numpy

    sa, sb = (
        cv2.resize(np.float32(x), (32, 24), interpolation=cv2.INTER_AREA) / 255 for x in (a, b)
    )
    return float(np.abs(sa - sb).mean())


@dataclass
class Expansion:
    x: float  # 扩展焦点的横坐标（像素）
    y: float
    expanding: bool  # True：景物向外散开（在前进）；False：向内收拢（在后退）
    tracks: int  # 参与估计的特征点数
    spread_deg: float  # 光流方向与「焦点→特征点」方向夹角的中位数；纯前进时接近 0


def focus_of_expansion(a, b, min_tracks: int = 12) -> Expansion | None:
    """前进时每个特征点的光流都沿着「扩展焦点 → 该点」的方向。

    每条光流定义一条直线，扩展焦点是这些直线的最小二乘交点；
    迭代两次剔除离群的光流（地面反光、运动物体）。特征点或位移不够时返回 None。
    """
    import cv2
    import numpy as np  # 用到时才导入：控制台其他部分和 CI 不依赖 numpy

    g0, g1 = np.uint8(np.clip(a, 0, 255)), np.uint8(np.clip(b, 0, 255))
    p0 = cv2.goodFeaturesToTrack(g0, maxCorners=300, qualityLevel=0.01, minDistance=6)
    if p0 is None:
        return None
    lk = {"winSize": (31, 31), "maxLevel": 4}  # 大窗口 + 多层金字塔：前进冲得远也跟得住
    p1, ok, _ = cv2.calcOpticalFlowPyrLK(g0, g1, p0, None, **lk)
    back, ok2, _ = cv2.calcOpticalFlowPyrLK(g1, g0, p1, None, **lk)
    good = (
        (ok.ravel() == 1) & (ok2.ravel() == 1) & (np.linalg.norm(back - p0, axis=2).ravel() < 2.0)
    )
    p0, d = p0.reshape(-1, 2)[good], (p1 - p0).reshape(-1, 2)[good]
    moving = np.linalg.norm(d, axis=1) > 0.3
    p0, d = p0[moving], d[moving]
    if len(p0) < min_tracks:
        return None
    for _ in range(3):
        n = np.stack([-d[:, 1], d[:, 0]], axis=1)  # 光流方向的法向
        n /= np.linalg.norm(n, axis=1, keepdims=True)
        foe, *_ = np.linalg.lstsq(n, (n * p0).sum(axis=1), rcond=None)
        dist = np.abs(((p0 - foe) * n).sum(axis=1))  # 每条光流直线到焦点的距离
        keep = dist <= np.percentile(dist, 75) + 1.0
        if keep.all() or keep.sum() < min_tracks:
            break
        p0, d = p0[keep], d[keep]
    radial = p0 - foe
    expanding = float((radial * d).sum()) > 0
    cos = np.abs((radial * d).sum(axis=1)) / (
        np.linalg.norm(radial, axis=1) * np.linalg.norm(d, axis=1) + 1e-9
    )
    spread = float(np.degrees(np.arccos(np.clip(np.median(cos), 0, 1))))
    return Expansion(float(foe[0]), float(foe[1]), expanding, len(p0), spread)
