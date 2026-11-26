"""视觉罗盘：把扇区拼成全景、与世界全景整体比对，测出车身实际转了多少度（纯 Python）。

小车没有编码器和 IMU，转身只能按「转速 × 时长」推算；转速一偏，朝向、覆盖图、扫描范围全跟着错。
每帧取一条亮度剖面（地平线附近一带、每列平均亮度，左 → 右）。车身不动时一个扇区扫 5 个舵机角度，
按舵机方位拼成约 170° 的「扇区全景」；世界全景是一圈 720 格（每格 0.5°），由朝向已确认的扇区拼成。
扇区结束时，在一系列候选校正量里找扇区全景与世界全景重叠部分最吻合的那个（思路同 Labrosse 2006 的
visual compass）。

为什么整体比对：单个视角只有 60° 宽，信息太少，偶然的相似就能以假乱真（模拟器实测：不重叠视角的
最佳匹配度最高 0.99，和真重叠一样高）。扇区全景与世界全景通常重叠 50° 以上、跨好几个视角，
偶然在整段上都吻合的概率小得多；再加上「常识范围」先验和与次优候选的差距，宁可测不出也不测错。
"""

from __future__ import annotations

import math
from dataclasses import dataclass

RES = 0.5  # 世界全景每格 0.5°（每格 1° 会把细节抹掉，真匹配也掉分）
N_BINS = round(360 / RES)


@dataclass(frozen=True)
class ViewSig:
    """一帧的签名。small：16×12 灰度缩略图（0~1），判断车有没有动；profile：亮度剖面，罗盘用。"""

    small: tuple[float, ...]
    profile: tuple[float, ...] | None = None


def small_of(sig) -> tuple[float, ...] | None:
    """兼容旧接口：sig 可以是 ViewSig，也可以直接是缩略图列表。"""
    return sig.small if isinstance(sig, ViewSig) else sig


def profile_of(sig) -> tuple[float, ...] | None:
    return sig.profile if isinstance(sig, ViewSig) else None


def pearson(a: list[float], b: list[float]) -> float:
    n = len(a)
    if n < 2:
        return 0.0
    ma, mb = sum(a) / n, sum(b) / n
    sab = sum((x - ma) * (y - mb) for x, y in zip(a, b))
    saa = sum((x - ma) ** 2 for x in a)
    sbb = sum((y - mb) ** 2 for y in b)
    if saa < 1e-9 or sbb < 1e-9:
        return 0.0  # 一片平（白墙）：没有信息
    return sab / math.sqrt(saa * sbb)


def _std(xs: list[float]) -> float:
    m = sum(xs) / len(xs)
    return math.sqrt(sum((x - m) ** 2 for x in xs) / len(xs))


class Strip:
    """一段全景：每一列按它真实的（小数）方位保存，相对某个车头朝向。不分格，避免取整失真。"""

    def __init__(self, hfov: float):
        self.hfov = hfov
        self._samples: list[tuple[float, float]] = []  # (相对方位, 亮度)

    def add_view(self, rel: float, profile: tuple[float, ...]) -> None:
        """视线方位 rel 看到的剖面；第 c 列在 rel - hfov/2 + (c+0.5)·hfov/列数。"""
        dpc = self.hfov / len(profile)
        for c, v in enumerate(profile):
            self._samples.append((rel - self.hfov / 2 + (c + 0.5) * dpc, v))

    def samples(self) -> list[tuple[float, float]]:
        return self._samples

    def __len__(self) -> int:
        """覆盖了多少度（按整数度去重）。"""
        return len({round(x) for x, _ in self._samples})


@dataclass(frozen=True)
class Fix:
    correction: float  # 实测朝向 - 推算朝向（度）
    score: float  # 重叠部分的相关系数
    margin: float  # 比次优候选高多少
    overlap: int  # 重叠了多少度
    z: float = 0.0  # 比其他候选位置的「背景分数」高几个标准差


class Panorama:
    """世界坐标下一圈 360° 的亮度全景，只由朝向已确认的扇区拼成（第一个扇区就是基准）。"""

    def __init__(
        self,
        min_score: float = 0.93,  # 分数够高直接采信（模拟器：真匹配 p10 0.96，假匹配 p90 0.85）
        weak_score: float = 0.85,  # 对比弱的场景：分数稍低，但要特别突出（z ≥ min_z）
        min_z: float = 5.5,
        min_margin: float = 0.1,
        min_overlap: int = 30,
        min_contrast: float = 0.02,
    ):
        self.min_score, self.min_margin = min_score, min_margin
        self.weak_score, self.min_z = weak_score, min_z
        self.last: Fix | None = (
            None  # 最近一次比对的最佳候选（不论是否采信），写进运行记录供日后调门槛
        )
        self.min_overlap, self.min_contrast = min_overlap, min_contrast
        self._sum = [0.0] * N_BINS
        self._n = [0.0] * N_BINS

    @property
    def empty(self) -> bool:
        return not any(self._n)

    def add(self, strip: Strip, heading: float) -> None:
        """按小数方位分摊到相邻两格（朝向一般不是整度，取整会让真匹配也掉分）。"""
        for k, v in strip.samples():
            x = (heading + k) / RES
            i, f = math.floor(x), x - math.floor(x)
            for j, w in ((i, 1 - f), (i + 1, f)):
                if w > 0:
                    self._sum[j % N_BINS] += v * w
                    self._n[j % N_BINS] += w

    def _at(self, x: float) -> float | None:
        """方位 x（度，可带小数）处的亮度：在相邻两格之间线性插值。"""
        x /= RES
        i, f = math.floor(x), x - math.floor(x)
        a, b = i % N_BINS, (i + 1) % N_BINS
        va = self._sum[a] / self._n[a] if self._n[a] > 1e-6 else None
        vb = self._sum[b] / self._n[b] if self._n[b] > 1e-6 else None
        if va is None or vb is None:
            return va if vb is None else vb if va is None else None
        return va * (1 - f) + vb * f

    def textured(self, strip: Strip) -> bool:
        vals = [v for _, v in strip.samples()]
        return len(strip) >= self.min_overlap and _std(vals) >= self.min_contrast

    def register(
        self,
        strip: Strip,
        heading: float,
        window: float,
        min_overlap: int | None = None,
        min_score: float | None = None,
    ) -> Fix | None:
        """在校正量 [-window, window] 内找条带与全景最吻合的位置；重叠太少或不够突出返回 None。"""
        if self.empty or not self.textured(strip):
            return None
        need_overlap = min_overlap or self.min_overlap
        need_score = self.min_score if min_score is None else min_score
        samples = strip.samples()
        # 粗找：每 1° 一个候选；再在最佳位置 ±1° 内每 0.1° 细找（细纹理上零点几度的错位也会掉分）
        cands = [
            x
            for c in range(-int(window), int(window) + 1)
            if (x := self._score(samples, heading, c, need_overlap))
        ]
        if not cands:
            return None
        coarse = max(cands)
        fine = [
            self._score(samples, heading, coarse[1] + d / 10, need_overlap) for d in range(-10, 11)
        ]
        best = max([x for x in fine if x] + [coarse])
        others = [x[0] for x in cands if abs(x[1] - best[1]) > 5]
        z = 0.0
        if len(others) >= 5:
            z = (best[0] - sum(others) / len(others)) / (_std(others) + 1e-6)
        fix = Fix(float(best[1]), best[0], best[0] - max(others, default=0.0), best[2], z)
        self.last = fix
        strong = best[0] >= need_score and z >= 3.0  # 分数高也要在候选里够突出（防大片单调墙面）
        weak_but_distinct = best[0] >= self.weak_score and z >= self.min_z
        if not (strong or weak_but_distinct) or fix.margin < self.min_margin:
            return None
        return fix

    def _score(self, samples, heading: float, c: float, need_overlap: int):
        """校正量 c 下条带与全景重叠部分的相关系数；重叠不够或重叠部分太平返回 None。"""
        a, b, degs = [], [], set()
        for k, v in samples:
            m = self._at(heading + k + c)
            if m is not None:
                a.append(v)
                b.append(m)
                degs.add(round(k))
        if len(degs) < need_overlap or _std(a) < self.min_contrast:
            return None
        return (pearson(a, b), c, len(degs))
