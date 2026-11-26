"""车身转动模型：转角 = 转速 × 脉冲时长 + 滑行量，用实测在线拟合（纯 Python，不碰硬件）。"""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class TurnModel:
    """车身转角 = rate × 脉冲时长 + coast（麦轮起转和惯性滑行带来的固定量）。

    每次转动后用画面实测的转角在线拟合两个参数（最小二乘，只留最近 8 次）；
    时长都差不多时没法分开两者，就按比例修正 rate。
    """

    rate: float  # 度/秒
    coast: float = 0.0  # 度
    obs: list[tuple[float, float]] = field(default_factory=list)  # (毫秒, 实测度数)

    def deg(self, ms: float) -> float:
        return self.rate * ms / 1000 + self.coast

    def ms(self, deg: float) -> float:
        return max(0.0, abs(deg) - self.coast) / self.rate * 1000

    def observe(self, ms: float, deg: float) -> None:
        if ms <= 0 or deg <= 0:
            return
        self.obs = (self.obs + [(ms / 1000, deg)])[-8:]
        xs, ys = zip(*self.obs)
        mx, my = sum(xs) / len(xs), sum(ys) / len(ys)
        sxx = sum((x - mx) ** 2 for x in xs)
        if len(xs) >= 2 and max(xs) - min(xs) >= 0.05 and sxx > 0:
            rate = sum((x - mx) * (y - my) for x, y in zip(xs, ys)) / sxx
            if rate > 5:
                self.rate, self.coast = min(rate, 800.0), min(max(my - rate * mx, 0.0), 40.0)
                return
        want = max((deg - self.coast) / (ms / 1000), 5.0)
        step = 1.0 if len(self.obs) == 1 else 0.6  # 第一次实测直接采用，之后部分修正防抖
        self.rate = min(max(self.rate * (want / self.rate) ** step, 5.0), 800.0)
