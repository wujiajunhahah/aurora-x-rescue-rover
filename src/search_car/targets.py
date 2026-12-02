"""目标注册表：找什么、用哪个检测器、怎么靠近，都写在 config/targets.json，代码里不写死。

每个目标：
- ``detector``：交给 ``vision.build_detector``。``kind`` 是内置检测器（``yolo``）
  或 ``"包.模块:类名"``，其余字段原样作为构造参数；
  可选 ``enhance: "包.模块:函数"``（检测前先增强）和 ``letterbox``（增强改变画面大小时）。
- ``patrol``：覆盖 ``PatrolConfig`` 的靠近参数；写成另一个目标的名字表示沿用它的参数。
- ``note``：说明，只给人看。
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
TARGETS_FILE = ROOT / "config" / "targets.json"
# 演示目标：find.py、就绪自检、离线全测默认找它（scripts/run_search.sh 是 shell，那里另写了一遍）。
# 2026-12-02 起是专用人偶权重（D-044 v4 → D-048 v5 → D-049 v6）；
# mannequin-cv（COCO「人」类）保留作对照和兜底
DEMO_TARGET = "mannequin-v6"


@dataclass(frozen=True)
class Target:
    name: str
    detector: dict
    patrol: dict = field(default_factory=dict)
    note: str = ""


def load_targets(path: Path = TARGETS_FILE) -> dict[str, Target]:
    raw = json.loads(path.read_text())
    out = {}
    for name, spec in raw.items():
        patrol = spec.get("patrol", {})
        if isinstance(patrol, str):  # 沿用另一个目标的靠近参数
            patrol = raw[patrol].get("patrol", {})
        patrol = {k: tuple(v) if isinstance(v, list) else v for k, v in patrol.items()}
        out[name] = Target(name, dict(spec["detector"]), patrol, spec.get("note", ""))
    return out


def weights_path(t: Target) -> Path:
    """目标用的权重文件（models/ 下；新训练的权重不入库，换电脑要另拷）。"""
    return ROOT / "models" / t.detector.get("weights", "yolo26n.pt")


def get_target(name: str, path: Path = TARGETS_FILE) -> Target:
    targets = load_targets(path)
    if name not in targets:
        raise KeyError(f"未知目标 {name!r}：可选 {', '.join(targets)}（在 {path.name} 里加）")
    return targets[name]
