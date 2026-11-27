"""检测接口：巡检和检测器之间唯一的约定（不依赖 YOLO、OpenCV 或巡检状态机）。

- 检测器：实现 ``Detector``（``name`` + ``detect(frame_bgr) -> list[Detection]``）。
- 图像增强：实现 ``Enhancer``（``frame_bgr -> frame_bgr``），在检测之前套上去。
换目标、换模型、加增强都在 ``config/targets.json`` 里配，见 docs/VISION_INTERFACE.md。
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any, Protocol


@dataclass(frozen=True)
class Detection:
    """一个检测结果；坐标都已归一化到 0~1。"""

    cx: float  # 框中心 x（画面左 → 右）
    cy: float  # 框中心 y（画面上 → 下）
    w: float  # 框宽 / 画面宽
    h: float  # 框高 / 画面高
    conf: float  # 0~1
    label: str = "person"


class Detector(Protocol):
    name: str  # 显示在控制台上

    def detect(self, frame_bgr: Any) -> list[Detection]: ...


Enhancer = Callable[[Any], Any]  # BGR 图 → BGR 图（同尺寸）
