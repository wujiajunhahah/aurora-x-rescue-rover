"""旧导航计划阶段 1~5（深度感知 + 站点式导航，D-026~D-031，2026-11-29 起搁置）的真车步骤。

代码保留：方案 D 跑通后，深度感知可能回来补超声波看不见的细桌腿。
"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import json
import math
import shutil
import statistics
import time
from pathlib import Path

from search_car.console_client import ROOT, api
from search_car.nav.console_robot import ConsoleRobot, ConsoleRobotConfig
from search_car.nav.mission import Mission, MissionConfig

from .catalog import FIRMWARE_STOP_CM, PULSE_MS, SPEED_M_S
from .session import Session, run_tool


def step_depth(s: Session, d: Path) -> dict:
    s.stop_console()
    if not s.gate(
        "深度测距（车不动，车轮被禁用）",
        "车放地上，正前方空出 1.2 m；准备一个纸箱和卷尺。之后每轮把纸箱摆在不同距离"
        "（25 / 40 / 60 / 80 / 100 cm），量摄像头镜头正下方到纸箱底边，输入厘米。",
    ):
        return {"status": "skipped"}
    extra = ["--mock", "--dists", "30,50,80"] if s.args.mock else []
    code = run_tool(
        [str(ROOT / "tools" / "depth_check.py"), "--out", str(d), *extra], d / "out.txt"
    )
    p = d / "results.json"
    res = json.loads(p.read_text()) if p.exists() else {}
    res["exit"] = code
    return res


def step_capture(s: Session, d: Path) -> dict:
    s.stop_console()
    if not s.gate(
        "原地 360° 素材（只原地转，不前进）",
        "装上模糊膜；车放在办公室典型位置（周围有桌腿、椅子），四周 30 cm 内别放东西。",
    ):
        return {"status": "skipped"}
    extra = ["--mock"] if s.args.mock else []
    tool = str(ROOT / "tools" / "capture_scene.py")
    args = [tool, "--label", "office", "--film", "film", "--turns", "4", "--yes", "--out", str(d)]
    code = run_tool([*args, *extra], d / "out.txt")
    p = d / "meta.json"
    meta = json.loads(p.read_text()) if p.exists() else {}
    return {"exit": code, "shots": len(meta.get("shots", [])), "turns": meta.get("turns")}


def step_motion(s: Session, d: Path) -> dict:
    if not s.gate(
        "转动 / 前进曲线（原地左右转、前进后退各几次）",
        "车放地上，周围 50 cm 空；摄像头对着有家具、门框的方向（画面要有纹理）。",
    ):
        return {"status": "skipped"}
    base = s.ensure_console()
    t0 = time.time()
    code = run_tool([str(ROOT / "tools" / "motion_profile.py"), "--base", base], d / "out.txt")
    res: dict = {"exit": code}
    new = [
        p for p in (ROOT / "captures" / "motion").glob("motion_*.json") if p.stat().st_mtime > t0
    ]
    if new:
        shutil.copy(new[-1], d / "motion.json")
        m = json.loads(new[-1].read_text())
        res["rotation_fit"] = m.get("rotation_fit")
        res["link_latency_ms"], res["video_fps"] = m.get("link_latency_ms"), m.get("video_fps")
    return res


def step_brake(s: Session, d: Path) -> dict:
    rows = []
    for k in range(1, s.args.trials_brake + 1):
        if not s.gate(
            f"急停停车距离 {k}/{s.args.trials_brake}（车会朝纸箱前进，固件超声波在 {FIRMWARE_STOP_CM} cm 刹车）",
            "纸箱（别用易碎物）放车正前方，车头到纸箱 60 cm，中间不放别的东西。",
        ):
            continue
        s.ensure_console()
        s.frame(d / f"{k:02d}_before.jpg")
        for _ in range(5):  # 5 × 0.17 m > 60 cm：没有被固件拦下就一定会碰到纸箱
            s.pulse("forward", PULSE_MS)
        s.frame(d / f"{k:02d}_after.jpg")
        gap = s.ask_num("车头（超声波探头）到纸箱还剩多少 cm（碰到了输 0，回车 = 没量）：", 13)
        note = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append({"trial": k, "gap_cm": gap, "note": note})
    gaps = [r["gap_cm"] for r in rows if r["gap_cm"] is not None]
    res: dict = {"rows": rows, "firmware_stop_cm": FIRMWARE_STOP_CM}
    if gaps:
        res["gap_mean_cm"] = round(statistics.mean(gaps), 1)
        res["gap_spread_cm"] = round(max(gaps) - min(gaps), 1)
        over = FIRMWARE_STOP_CM - res["gap_mean_cm"]  # 从「读到 15 cm」到「停下」多走的
        res["overshoot_cm"] = round(over, 1)
        # 多走的 = v·t + v²/(2a)；a 大（断电立停）时近似 v·t → 估一个总延迟上限
        res["latency_upper_s"] = round(max(over, 0) / 100 / SPEED_M_S, 2)
    return res


def step_straight(s: Session, d: Path) -> dict:
    rows, n = [], 6  # 6 个 1 s 脉冲 ≈ 1 m
    for k in range(1, s.args.trials_straight + 1):
        if not s.gate(
            f"直走偏航 {k}/{s.args.trials_straight}（车会前进约 1 m，分 {n} 个脉冲）",
            "车头对准地上一条直线（贴胶带），前方 1.3 m 空；在车头中点地上做个记号。",
        ):
            continue
        s.ensure_console()
        for _ in range(n):
            s.pulse("forward", PULSE_MS)
        fwd = s.ask_num("沿直线方向前进了多少 cm：", 98)
        lat = s.ask_num("偏离直线多少 cm（右偏为正，左偏为负）：", 6)
        yaw = s.ask_num("车头偏了多少度（右为正，估个大概，回车 = 没量）：", 3)
        rows.append({"trial": k, "forward_cm": fwd, "lateral_cm": lat, "yaw_deg": yaw})
    res: dict = {"rows": rows, "pulses": n, "pulse_ms": PULSE_MS, "speed_cmd": 75}
    good = [r for r in rows if r["forward_cm"]]
    if good:
        fw = [r["forward_cm"] for r in good]
        res["m_per_s"] = round(statistics.mean(fw) / 100 / (n * PULSE_MS / 1000), 3)
        drift = [
            math.degrees(math.atan2(r["lateral_cm"] or 0, r["forward_cm"])) * 100 / r["forward_cm"]
            for r in good
        ]
        res["drift_deg_per_m"] = round(statistics.mean(drift), 1)
        res["drift_spread_deg"] = round(max(drift) - min(drift), 1)
    return res


class LoggedPerceive:
    """包一层可走区域感知：每一帧都存下来（画面 + 结果），回到电脑前能离线回放。"""

    def __init__(self, model, d: Path):
        self.model, self.d, self.n = model, d / "frames", 0
        self.d.mkdir(parents=True, exist_ok=True)
        self.f = open(d / "perceive.jsonl", "a")  # noqa: SIM115

    def __call__(self, frame):
        import cv2

        self.n += 1
        t0 = time.monotonic()
        fs = self.model.estimate(frame)
        name = f"{self.n:04d}.jpg"
        cv2.imwrite(str(self.d / name), frame)
        rec = {
            "frame": name,
            "t": time.strftime("%H:%M:%S"),
            "ms": int((time.monotonic() - t0) * 1000),
        }
        rec["bearings"] = [round(b, 1) for b in fs.bearings]
        rec["free_m"] = [round(x, 2) for x in fs.free_m]
        self.f.write(json.dumps(rec) + "\n")
        self.f.flush()
        return fs


def nav_trial(s: Session, d: Path, cfg: MissionConfig, seek: bool, walk_m: float = 0.0) -> dict:
    """跑一次导航（真车适配器 + 深度感知），每帧都记下来。"""
    base = s.ensure_console()
    d.mkdir(parents=True, exist_ok=True)
    hfov = api(base, "/api/status")["patrol_config"]["hfov_deg"]
    from search_car.nav.depth import DepthConfig, DepthModel

    if s.depth is None or s.depth.cfg.hfov_deg != hfov:
        s.depth = DepthModel(DepthConfig(hfov_deg=hfov))
    perceive = LoggedPerceive(s.depth, d)
    rcfg = ConsoleRobotConfig() if seek else ConsoleRobotConfig(min_conf=9.0)  # 不找目标
    robot = ConsoleRobot(base, perceive, rcfg)
    m = Mission(robot, cfg)
    try:
        r = m.walk(walk_m) if walk_m else m.run()
    except BaseException:
        robot.stop()
        (d / "events.txt").write_text("\n".join(m.result.events + robot.log))
        raise
    (d / "events.txt").write_text("\n".join(r.events + robot.log))
    pose = m.odo.pose
    return {
        "found": r.found,
        "seconds": round(r.seconds, 1),
        "stations": r.stations,
        "blocked_stops": r.blocked_stops,
        "covered": r.covered,
        "travelled_m": round(r.travelled_m, 2),
        "end_pose": [round(pose.x, 2), round(pose.y, 2), round(pose.heading, 1)],
        "end_sigma_m": round(pose.sigma_xy, 2),
        "frames": perceive.n,
        "last_events": r.events[-8:],
    }


def step_walk(s: Session, d: Path) -> dict:
    rows = []
    layouts = ("纸箱挡在正前方 1 m", "两张椅子留一条 40 cm 的缝", "桌子底下（桌腿之间）穿过")
    for k in range(1, s.args.trials_walk + 1):
        where = layouts[(k - 1) % len(layouts)]
        if not s.gate(
            f"避障走 2 m {k}/{s.args.trials_walk}（深度感知，不找目标）",
            f"摆法：{where}。车头朝要走的方向，前方 2.5 m 内只有你摆的障碍；人站在车后。",
        ):
            continue
        cfg = MissionConfig(area=None, budget_s=60 if s.args.quick else 150)
        row = {"trial": k, "layout": where, **nav_trial(s, d / f"{k:02d}", cfg, False, 2.0)}
        row["bumps_seen"] = s.ask_num("车身碰到东西几次（你看到的）：", 0)
        row["actual_m"] = s.ask_num("卷尺量起点到车现在的直线距离 cm：", 180)
        row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append(row)
        print(f"    推算走了 {row['travelled_m']} m · 被拦 {row['blocked_stops']} 次")
    return {"rows": rows}


def step_station(s: Session, d: Path) -> dict:
    if not s.gate(
        "站点巡航（3×3 m，不找目标）",
        "车放在要搜的 3×3 m 区域正中，车头朝区域的一条边；区域里按真实场景摆桌椅；人站在区域外。",
    ):
        return {"status": "skipped"}
    cfg = MissionConfig(budget_s=40 if s.args.quick else 180, repeat_when_done=True)
    row = nav_trial(s, d / "01", cfg, False)
    row["bumps_seen"] = s.ask_num("车身碰到东西几次：", 0)
    row["looping"] = s.ask("有没有在同一处来回打转？[y/N]：", "n")
    row["left_area"] = s.ask("有没有走出 3×3 m 区域？[y/N]：", "n")
    row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
    return {"rows": [row]}


def step_mission(s: Session, d: Path) -> dict:
    rows = []
    spots = ("椅子后面", "桌子底下", "柜子侧面", "区域角落", "纸箱后面")
    for k in range(1, s.args.trials_mission + 1):
        where = spots[(k - 1) % len(spots)]
        if not s.gate(
            f"找人偶 {k}/{s.args.trials_mission}（3×3 m，最多 3 min）",
            f"装膜。人偶藏在：{where}（从起点看不到）。车放区域正中，人站在区域外。",
        ):
            continue
        cfg = MissionConfig(budget_s=40 if s.args.quick else 180)
        row = {"trial": k, "hidden": where, **nav_trial(s, d / f"{k:02d}", cfg, True)}
        row["really_arrived"] = s.ask("车真的停在人偶前面（≤ 40 cm、对着它）？[y/N]：", "y")
        row["bumps_seen"] = s.ask_num("车身碰到东西几次：", 0)
        row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append(row)
        print(
            f"    {'找到' if row['found'] else '没找到'} · {row['seconds']} s · 站点 {row['stations']}"
        )
    return {"rows": rows}
