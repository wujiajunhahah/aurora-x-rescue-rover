"""离线工具：直线走完掉头时把转动时长拆成脉冲（不能死循环、和不能变）。"""

import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "tools"))

from offline.steps_d import _chunks  # noqa: E402


def test_chunks_sum_and_limit():
    for total in (0, 1, 634, 900, 901, 1799, 2500):
        parts = _chunks(total, 900)
        assert sum(parts) == total
        assert all(0 < p <= 900 for p in parts)


def test_chunks_fraction_regression():
    """634 ms（135° ÷ 213°/s）一段就发完，不会剩下 0 ms 的尾巴。"""
    assert _chunks(634, 900) == [634]
