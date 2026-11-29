"""画面变化度量：判断「车动没动」「画面是不是动之前的旧画面」。"""

from __future__ import annotations

from ..compass import profile_of, small_of


def sig_diff(a, b) -> float:
    """两张画面签名（缩略灰度图展平，0~1）的平均绝对差；长度不同视为差异很大。"""
    a, b = small_of(a), small_of(b)
    if a is None or b is None or len(a) != len(b) or not len(a):
        return 1.0
    return sum(abs(x - y) for x, y in zip(a, b)) / len(a)


def view_change(a, b) -> float:
    """两帧画面差多少：缩略图的平均差，和亮度剖面（有的话）的平均差，取大的。"""
    d = sig_diff(a, b)
    pa, pb = profile_of(a), profile_of(b)
    if pa and pb and len(pa) == len(pb):
        d = max(d, sum(abs(x - y) for x, y in zip(pa, pb)) / len(pa))
    return d
