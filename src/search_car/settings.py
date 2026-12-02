"""配置文件读写：config/patrol.json（真车标定）、config/camera.json（画面翻转）、目标的巡检参数。"""

from __future__ import annotations

import json
from pathlib import Path

from .camera import FLIPS
from .link import SERVO_MAX, SERVO_MIN
from .patrol import PatrolConfig, viewpoints_around
from .patrol.config import scan_window
from .targets import get_target

ROOT = Path(__file__).resolve().parents[2]


def save_patrol_calibration(result: dict, path: Path = ROOT / "config" / "patrol.json") -> None:
    """把标定结果合并进 config/patrol.json（下次启动直接用）。"""
    try:
        cfg = json.loads(path.read_text(encoding="utf8"))
    except (OSError, ValueError):
        cfg = {}
    cfg.update(result)
    path.parent.mkdir(exist_ok=True)
    path.write_text(json.dumps(cfg, indent=2) + "\n", encoding="utf8")


def load_camera_flip(path: Path = ROOT / "config" / "camera.json") -> str:
    """摄像头装反时的画面翻转设置（none / rot180 / vflip / hflip）。"""
    try:
        flip = json.loads(path.read_text(encoding="utf8")).get("flip", "none")
    except (OSError, ValueError):
        return "none"
    return flip if flip in FLIPS else "none"


def load_roam_config(target: str, calibrated: bool = True, **overrides):
    """避障搜索配置：转速、扫描视点、置信度门槛取自目标的巡检配置，其余默认，再按 overrides 改。

    calibrated=False：模拟器。和模拟控制台一样不读真车标定（模拟器是另一辆「车」），两边转速才一致；
    12-02 真车转速改成 240°/s 后，演示导出里路线按 240、模拟控制台按 200，确认目标时方位对不上。
    """
    from .roam import RoamConfig

    p = load_patrol_config(target) if calibrated else load_patrol_config(target, None)
    base = dict(rotate_deg_per_s=p.rotate_deg_per_s, sweep_views=p.viewpoints, min_conf=p.min_conf)
    return RoamConfig(**{**base, **overrides})


def load_patrol_config(
    target: str = "person", path: Path | None = ROOT / "config" / "patrol.json"
) -> PatrolConfig:
    """默认值 → 目标的靠近参数（config/targets.json）→ 标定结果（config/patrol.json）。"""
    cfg = PatrolConfig(**get_target(target).patrol)
    data = {}
    if path is not None and path.exists():
        data = json.loads(path.read_text())
        for k, v in data.items():
            if hasattr(cfg, k):
                setattr(cfg, k, tuple(v) if isinstance(v, list) else v)
    if "viewpoints" not in data:  # 扫描视点跟着舵机中心走，挪进舵机限位
        lo, hi = scan_window(cfg.servo_center, cfg.view_half, SERVO_MIN, SERVO_MAX)
        if cfg.view_count > 1:
            n = cfg.view_count
            cfg.viewpoints = tuple(round(lo + (hi - lo) * k / (n - 1)) for k in range(n))
        else:
            cfg.viewpoints = viewpoints_around(cfg.servo_center, lo=lo, hi=hi, step=cfg.view_step)
    if "rotate_sign" in data:  # 转向已经在真车上实测过：发现目标后不用再小转自检
        cfg.probe_direction = False
    return cfg
