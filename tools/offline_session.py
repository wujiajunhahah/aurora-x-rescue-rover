"""一键离线全测：按 docs/NAVIGATION_PLAN.md 第 5 节的阶段，把识别以外要上车测的数据一次测完。

    cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
    ../.venv/bin/python tools/offline_session.py                 # 全部步骤（每步开始前会问）
    ../.venv/bin/python tools/offline_session.py --steps depth,brake,straight   # 只跑这几步
    ../.venv/bin/python tools/offline_session.py --mock --yes --quick           # 模拟器演练全流程

不需要外网（深度模型强制用本机缓存）。电脑连 Yahboom_ESP32_WIFI，先退出 FlClash（TUN 会截获小车流量）。
每一步开始前会说明要怎么摆、确认安全：回车 = 开始，s = 跳过，q = 结束整个会话。
任何时候 Ctrl+C = 急停；之后会问要不要继续下一步。中途断电、出错也不丢：每步做完就写盘。

步骤（括号里是计划阶段）：
  env       环境：代码版本、配置、网络路由、深度模型能离线加载          （车不动）
  depth     深度测距：卷尺对比 + 拟合地面几何                        （阶段 2，车不动）
  capture   原地转 4 个朝向拍素材（装膜）                            （阶段 2，只原地转）
  motion    转动 / 前进曲线                                          （阶段 1）
  brake     冲向纸箱，固件超声波急停，量停在哪 × 3                    （阶段 1：延迟 + 刹车）
  straight  直走约 1 m，量前进距离和偏航 × 3                         （阶段 1：速度 + 偏航）
  walk      深度感知避障，朝前走 2 m（不找目标）× 3                   （阶段 3）
  cruise    3×3 m 站点巡航 3 min（不找目标）                         （阶段 4）
  mission   3×3 m 找人偶（藏在障碍物后）× 5                          （阶段 5）
  patrol    基线：旧巡检在空地找人偶 × 1                             （对照）
没覆盖：阶段 0（超声波读数回传电脑）要改固件并上传，不在这个脚本里做。

记录都在 captures/sessions/offline_<时间>/：
  report.md       人看的报告（每步的表格、验收判定、你的备注）
  session.json    全部数据（机器读）；每一步做完就更新
  NN_<步骤>/      每步自己的文件：step.json、画面（frames/ + perceive.jsonl，可离线回放）、事件、控制台输出
  console/        导航用控制台的完整运行记录（指令、画面、日志）
"""

# ruff: noqa: E501  报告模板里的中文长句不拆行，读起来更清楚
from __future__ import annotations

import argparse
import json
import math
import os
import platform
import shutil
import signal
import statistics
import subprocess
import sys
import time
import traceback
from pathlib import Path

os.environ.setdefault("HF_HUB_OFFLINE", "1")  # 不联网：模型只从本机缓存加载
os.environ.setdefault("TRANSFORMERS_OFFLINE", "1")

sys.path.insert(0, str(Path(__file__).resolve().parent))
sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "src"))
from real_car_session import CAMERA, PY, ROOT, api, free_port, preflight, wait_until  # noqa: E402

from search_car.nav.console_robot import ConsoleRobot, ConsoleRobotConfig  # noqa: E402
from search_car.nav.mission import Mission, MissionConfig  # noqa: E402
from search_car.nav.speed import SpeedConfig  # noqa: E402

STEPS = (
    ("env", "环境与离线检查", "车不动"),
    ("depth", "深度测距（阶段 2）", "车不动"),
    ("capture", "原地 360° 素材（阶段 2）", "只原地转"),
    ("motion", "转动 / 前进曲线（阶段 1）", "会动"),
    ("brake", "急停停车距离（阶段 1）", "会动"),
    ("straight", "直走偏航（阶段 1）", "会动"),
    ("walk", "避障走 2 m（阶段 3）", "会动"),
    ("cruise", "站点巡航 3 min（阶段 4）", "会动"),
    ("mission", "3×3 m 找人偶（阶段 5）", "会动"),
    ("patrol", "基线：旧巡检找人偶", "会动"),
)
TARGET = "mannequin-cv"
PULSE_MS = 1000  # 控制台单个脉冲上限（link.MAX_PULSE_MS）
FIRMWARE_STOP_CM = 15  # 控制台连上时给固件设的超声波急停距离（$U15#）
SPEED_M_S = 75 * SpeedConfig().m_per_s_per_unit  # 控制台脉冲速度 75（粗测 0.17 m/s）


class Quit(Exception):
    """操作员输入 q：结束整个会话（照样写报告）。"""


# ============================== 会话记录 ==============================
class Session:
    def __init__(self, out: Path, args):
        self.out, self.args = out, args
        self.data: dict = {
            "started": time.strftime("%Y-%m-%d %H:%M:%S"),
            "mock": args.mock,
            "args": vars(args),
            "steps": {},
        }
        self.console: subprocess.Popen | None = None
        self.base = ""
        self.depth = None

    # ---------- 交互 ----------
    def ask(self, prompt: str, mock):
        """问操作员一个值；--yes 时直接用 mock 值（并在记录里标出来）。"""
        if self.args.yes:
            print(f"    {prompt}{mock}（演练值）")
            return mock
        return input(f"    {prompt}").strip()

    def ask_num(self, prompt: str, mock: float) -> float | None:
        while True:
            ans = self.ask(prompt, mock)
            if ans in ("", None):
                return None
            try:
                return float(ans)
            except ValueError:
                print("    要输入数字（回车 = 没量）")

    def gate(self, title: str, setup: str) -> bool:
        """开始一步前：说明怎么摆、确认安全。返回 False = 跳过；q 抛 Quit。"""
        print(f"\n>>> {title}\n    {setup}")
        if self.args.yes:
            return True
        ans = input("    回车 = 开始 · s = 跳过 · q = 结束会话：").strip().lower()
        if ans.startswith("q"):
            raise Quit
        return not ans.startswith("s")

    # ---------- 写盘 ----------
    def save(self) -> None:
        self.data["updated"] = time.strftime("%Y-%m-%d %H:%M:%S")
        (self.out / "session.json").write_text(
            json.dumps(self.data, indent=2, ensure_ascii=False, default=str)
        )
        (self.out / "report.md").write_text(render_report(self.data))

    # ---------- 导航用控制台（会动车） ----------
    def ensure_console(self) -> str:
        if self.console is not None:
            api(self.base, "/api/reset", {})  # 上一步急停过：操作员已确认安全才走到这里
            return self.base
        port = free_port()
        self.base = f"http://127.0.0.1:{port}"
        cdir = self.out / "console"
        cdir.mkdir(exist_ok=True)
        cmd = [PY, "-m", "search_car.server", "--target", TARGET, "--port", str(port)]
        cmd += ["--host", "127.0.0.1", "--log"] + (["--mock"] if self.args.mock else [])
        log = open(cdir / "console_stdout.txt", "a")  # noqa: SIM115
        env = {**os.environ, "PYTHONPATH": str(ROOT / "src")}
        self.console = subprocess.Popen(
            cmd, cwd=ROOT, env=env, stdout=log, stderr=subprocess.STDOUT
        )
        st = wait_until(
            lambda: (s := api(self.base, "/api/status")) and s["stream"]["connected"] and s, 30
        )
        if not st:
            raise RuntimeError("控制台起来了但没有画面：看 console/console_stdout.txt")
        print("    等检测模型加载…", flush=True)
        wait_until(
            lambda: api(self.base, "/api/status")["detector"]["state"] in ("ready", "failed"), 120
        )
        st = api(self.base, "/api/status")
        self.data.setdefault("console", []).append(
            {
                "at": time.strftime("%H:%M:%S"),
                "run_dir": st.get("run_dir"),
                "video_fps": st["stream"].get("fps"),
                "link_latency_ms": st["link"].get("latency_ms"),
                "detector": st["detector"].get("state"),
                "patrol_config": st["patrol_config"],
            }
        )
        print(f"    控制台 {self.base}（浏览器打开能看画面）", flush=True)
        return self.base

    def stop_console(self) -> None:
        """换别的工具（它们自己起控制台）前先关掉：摄像头同时只服务一个视频连接。"""
        if self.console is None:
            return
        try:
            run_dir = api(self.base, "/api/status").get("run_dir")
            if run_dir and (ROOT / run_dir).exists():
                shutil.copytree(ROOT / run_dir, self.out / "console" / "run", dirs_exist_ok=True)
        except OSError:
            pass
        self.console.send_signal(signal.SIGINT)  # 控制台收尾会先发停车
        try:
            self.console.wait(timeout=10)
        except subprocess.TimeoutExpired:
            self.console.kill()
        self.console = None

    def estop(self) -> None:
        if self.console is not None:
            try:
                api(self.base, "/api/estop", {})
            except OSError:
                pass

    def depth_model(self):
        if self.depth is None:
            from search_car.nav.depth import DepthConfig, DepthModel

            self.depth = DepthModel(DepthConfig())
        return self.depth

    def pulse(self, motion: str, ms: int) -> None:
        r = api(self.base, "/api/pulse", {"motion": motion, "ms": ms})
        if not r.get("ok"):
            raise RuntimeError(f"pulse refused: {r}")
        t_end = time.monotonic() + ms / 1000 + 3
        time.sleep(ms / 1000)
        while time.monotonic() < t_end:
            if api(self.base, "/api/status")["control"]["want"] == "STOP":
                break
            time.sleep(0.05)
        time.sleep(0.4)

    def frame(self, path: Path) -> None:
        import urllib.request

        opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
        with opener.open(self.base + "/api/frame.jpg", timeout=5) as r:
            path.write_bytes(r.read())


# ============================== 每一步 ==============================
def run_tool(args: list[str], log: Path) -> int:
    """跑一个现成工具：输入输出直接接终端（它自己会提问），同时把输出抄一份。"""
    cmd = [PY, "-u", *args]
    print(f"    $ {' '.join(Path(a).name if a.endswith('.py') else a for a in cmd[2:])}")
    with open(log, "w") as f:
        p = subprocess.Popen(cmd, cwd=ROOT, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        for line in iter(p.stdout.readline, b""):
            sys.stdout.buffer.write(line)
            sys.stdout.flush()
            f.write(line.decode(errors="replace"))
        return p.wait()


def step_env(s: Session, d: Path) -> dict:
    res: dict = {}
    git = lambda *a: subprocess.run(  # noqa: E731
        ["git", *a], cwd=ROOT, capture_output=True, text=True
    ).stdout.strip()
    res["git"] = {"commit": git("rev-parse", "HEAD"), "branch": git("branch", "--show-current")}
    res["git"]["dirty_files"] = [ln[3:] for ln in git("status", "--short").splitlines()]
    res["python"], res["platform"] = sys.version.split()[0], platform.platform()
    for name in ("patrol.json", "targets.json"):
        p = ROOT / "config" / name
        if p.exists():
            shutil.copy(p, d / name)
    res["config_copied"] = sorted(x.name for x in d.glob("*.json"))
    if s.args.mock:
        res["network"] = ["mock"]
    else:
        res["network"] = preflight()  # 走 utun 会直接退出（SystemExit）
        route = subprocess.run(["route", "-n", "get", CAMERA], capture_output=True, text=True)
        (d / "route.txt").write_text(route.stdout)
    t0 = time.monotonic()
    import numpy as np

    s.depth_model().estimate(np.zeros((240, 320, 3), np.uint8))  # 离线加载 + 预热
    res["depth_model_load_s"] = round(time.monotonic() - t0, 1)
    print(f"    深度模型离线加载 OK（{res['depth_model_load_s']} s）")
    return res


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


def step_cruise(s: Session, d: Path) -> dict:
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


def step_patrol(s: Session, d: Path) -> dict:
    s.stop_console()
    if not s.gate(
        "基线：旧巡检（空地，不避障）找人偶 × 1",
        "空地，人偶放在车前方 1~2 m、偏左或偏右；装膜。工具会再问一次回车。",
    ):
        return {"status": "skipped"}
    t0 = time.time()
    extra = ["--mock", "--yes"] if s.args.mock else []
    tool = str(ROOT / "tools" / "real_car_session.py")
    code = run_tool([tool, "--target", TARGET, "--trials", "1", *extra], d / "out.txt")
    res: dict = {"exit": code}
    new = sorted(
        p
        for p in (ROOT / "captures" / "sessions").glob("session_*")
        if p.is_dir() and p.stat().st_mtime > t0
    )
    if new:
        res["session_dir"] = str(new[-1].relative_to(ROOT))
        sj = new[-1] / "summary.json"
        if sj.exists():
            res["search"] = json.loads(sj.read_text()).get("steps", {}).get("search")
    return res


RUNNERS = {
    "env": step_env,
    "depth": step_depth,
    "capture": step_capture,
    "motion": step_motion,
    "brake": step_brake,
    "straight": step_straight,
    "walk": step_walk,
    "cruise": step_cruise,
    "mission": step_mission,
    "patrol": step_patrol,
}


# ============================== 报告 ==============================
def verdict(name: str, r: dict) -> str:
    """按 NAVIGATION_PLAN 第 5 节写好的验收标准判一下（— = 数据不够）。"""
    rows = r.get("rows") or []
    if name in ("brake", "straight") and len(rows) < 2:
        return "—（至少测 2 次才看得出可重复性）"
    if name == "brake" and "gap_spread_cm" in r:
        return "通过" if r["gap_spread_cm"] < 5 and r["gap_mean_cm"] > 0 else "不通过"
    if name == "straight" and "drift_spread_deg" in r:
        return "通过" if r["drift_spread_deg"] < 5 else "不通过"
    if name == "walk" and rows:
        far = sum((x.get("actual_m") or 0) >= 150 for x in rows)
        bumps = sum(x.get("bumps_seen") or 0 for x in rows)
        return f"{'通过' if bumps == 0 and far >= len(rows) * 7 / 9 else '不通过'}（{far}/{len(rows)} 走出 1.5 m，碰 {bumps:g} 次）"
    if name == "cruise" and rows:
        x = rows[0]
        ok = not x.get("bumps_seen") and not str(x.get("looping", "")).lower().startswith("y")
        return "通过" if ok else "不通过"
    if name == "mission" and rows:
        hit = sum(
            bool(x["found"]) and str(x.get("really_arrived", "")).lower().startswith("y")
            for x in rows
        )
        bumps = sum(x.get("bumps_seen") or 0 for x in rows)
        need = math.ceil(len(rows) * 0.7)
        return f"{'通过' if hit >= need and bumps == 0 else '不通过'}（{hit}/{len(rows)} 真到达，碰 {bumps:g} 次）"
    if name == "depth" and r.get("rows"):
        errs = [abs(x["est_m"] - x["true_m"]) for x in r["rows"]]
        return f"平均误差 {statistics.mean(errs) * 100:.0f} cm（参考：< 10 cm 可直接用）"
    return "—"


def table(rows: list[dict], cols: list[str]) -> list[str]:
    out = ["| " + " | ".join(cols) + " |", "|" + "---|" * len(cols)]
    for r in rows:
        out.append("| " + " | ".join(str(r.get(c, "")) for c in cols) + " |")
    return out


def render_report(data: dict) -> str:
    L = [f"# 离线全测报告 {data['started']}", ""]
    if data.get("mock"):
        L += ["> **模拟器演练**：输入的测量值都是演练值，不是实测。", ""]
    L += ["| 步骤 | 状态 | 用时 | 验收 |", "|---|---|---|---|"]
    titles = dict((k, t) for k, t, _ in STEPS)
    for name, st in data["steps"].items():
        L.append(
            f"| {titles.get(name, name)} | {st.get('status')} | {st.get('seconds', '')} s "
            f"| {verdict(name, st.get('result') or {}) if st.get('status') == 'ok' else '—'} |"
        )
    L.append("")
    for c in data.get("console", []):
        L.append(
            f"- 控制台 {c['at']}：视频 {c['video_fps']} fps，链路 {c['link_latency_ms']} ms，"
            f"检测器 {c['detector']}，运行记录 {c['run_dir']}"
        )
    for name, st in data["steps"].items():
        r = st.get("result") or {}
        L += [
            "",
            f"## {titles.get(name, name)}",
            f"状态 {st.get('status')} · 文件夹 `{st.get('dir')}`",
        ]
        if st.get("error"):
            L += ["", "```", st["error"][-1500:], "```"]
        if name == "env":
            g = r.get("git", {})
            L.append(
                f"- 代码 {g.get('branch')} @ {str(g.get('commit'))[:8]}，未提交 {len(g.get('dirty_files', []))} 个文件"
            )
            L.append(f"- 网络 {r.get('network')}；深度模型离线加载 {r.get('depth_model_load_s')} s")
        elif name == "depth":
            L += table(
                [
                    {
                        **x,
                        "true_cm": round(x["true_m"] * 100),
                        "est_cm": round(x["est_m"] * 100),
                        "err_cm": round((x["est_m"] - x["true_m"]) * 100),
                    }
                    for x in r.get("rows", [])
                ],
                ["true_cm", "est_cm", "err_cm", "row"],
            )
            if r.get("fit"):
                v0, h = r["fit"]
                L.append(
                    f"\n拟合：地平线行 v₀ = {v0:.1f}（默认 120），等效摄像头高 h = {h * 100:.1f} cm（默认 10）"
                )
        elif name == "capture":
            L.append(f"- {r.get('shots')} 张，{r.get('turns')} 个朝向")
        elif name == "motion":
            L.append(
                f"- 转动拟合 {r.get('rotation_fit')}；链路 {r.get('link_latency_ms')} ms；视频 {r.get('video_fps')} fps"
            )
        elif name == "brake":
            L += table(r.get("rows", []), ["trial", "gap_cm", "note"])
            if "gap_mean_cm" in r:
                L.append(
                    f"\n固件 {r['firmware_stop_cm']} cm 刹车 → 平均停在 {r['gap_mean_cm']} cm（散布 {r['gap_spread_cm']} cm），多走 {r['overshoot_cm']} cm，总延迟上限约 {r['latency_upper_s']} s"
                )
        elif name == "straight":
            L += table(r.get("rows", []), ["trial", "forward_cm", "lateral_cm", "yaw_deg"])
            if "m_per_s" in r:
                L.append(
                    f"\n速度指令 75 实测 {r['m_per_s']} m/s（代码里用 0.17）；偏航 {r['drift_deg_per_m']}°/m，{len(r['rows'])} 次散布 {r['drift_spread_deg']}°"
                )
        elif name in ("walk", "cruise", "mission"):
            cols = {
                "walk": [
                    "trial",
                    "layout",
                    "travelled_m",
                    "actual_m",
                    "blocked_stops",
                    "bumps_seen",
                    "seconds",
                    "frames",
                    "note",
                ],
                "cruise": [
                    "stations",
                    "travelled_m",
                    "covered",
                    "blocked_stops",
                    "bumps_seen",
                    "looping",
                    "left_area",
                    "end_sigma_m",
                    "seconds",
                    "note",
                ],
                "mission": [
                    "trial",
                    "hidden",
                    "found",
                    "really_arrived",
                    "seconds",
                    "stations",
                    "blocked_stops",
                    "bumps_seen",
                    "note",
                ],
            }[name]
            L += table(r.get("rows", []), cols)
        elif name == "patrol":
            L.append(f"- 结果 {r.get('search')}；完整记录 `{r.get('session_dir')}`")
    L += [
        "",
        "## 没覆盖",
        "- 阶段 0（超声波读数回传电脑）：要改固件并上传，需要人在场确认，不在离线脚本里。",
        "",
    ]
    return "\n".join(L)


# ============================== 主流程 ==============================
def main() -> None:
    ap = argparse.ArgumentParser(
        description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter
    )
    ap.add_argument("--steps", default=",".join(k for k, _, _ in STEPS), help="逗号分隔，默认全部")
    ap.add_argument("--mock", action="store_true", help="用模拟器演练")
    ap.add_argument("--yes", action="store_true", help="不提问，用演练值（只配合 --mock 用）")
    ap.add_argument("--quick", action="store_true", help="缩短导航时长、每项只测 1 次（演练用）")
    ap.add_argument("--trials-brake", type=int, default=3)
    ap.add_argument("--trials-straight", type=int, default=3)
    ap.add_argument("--trials-walk", type=int, default=3)
    ap.add_argument("--trials-mission", type=int, default=5)
    a = ap.parse_args()
    if a.yes and not a.mock:
        raise SystemExit("--yes 只能配合 --mock：真车每一步都要人确认安全、输入实测值")
    if a.quick:
        a.trials_brake = a.trials_straight = a.trials_walk = a.trials_mission = 1
    names = [x.strip() for x in a.steps.split(",") if x.strip()]
    unknown = [x for x in names if x not in RUNNERS]
    if unknown:
        raise SystemExit(f"不认识的步骤 {unknown}，可选：{list(RUNNERS)}")
    if "env" not in names:
        names.insert(0, "env")  # 环境记录永远要

    out = ROOT / "captures" / "sessions" / time.strftime("offline_%Y%m%d_%H%M%S")
    out.mkdir(parents=True, exist_ok=True)
    s = Session(out, a)
    s.save()
    print(f"记录在 {out.relative_to(ROOT)}/（每步做完就写盘）")
    try:
        for i, name in enumerate(names):
            d = out / f"{i:02d}_{name}"
            d.mkdir(exist_ok=True)
            title = dict((k, t) for k, t, _ in STEPS)[name]
            print(f"\n{'=' * 60}\n[{i}/{len(names) - 1}] {title}", flush=True)
            st = {
                "status": "running",
                "dir": str(d.relative_to(ROOT)),
                "started": time.strftime("%H:%M:%S"),
            }
            s.data["steps"][name] = st
            s.save()
            t0 = time.monotonic()
            try:
                res = RUNNERS[name](s, d)
                st["status"] = res.pop("status", "ok") if isinstance(res, dict) else "ok"
                st["result"] = res
            except KeyboardInterrupt:
                s.estop()
                st["status"] = "interrupted"
                print("\n  Ctrl+C：已急停")
                if (
                    name == "env"
                    or a.yes
                    or not input("  继续下一步？[y/N]：").strip().lower().startswith("y")
                ):
                    raise Quit from None
            except Quit:
                st["status"] = "quit"
                raise
            except (Exception, SystemExit) as exc:  # noqa: BLE001  一步出错不影响后面
                s.estop()
                st["status"] = "failed"
                st["error"] = "".join(traceback.format_exception(exc))
                (d / "error.txt").write_text(st["error"])
                print(f"\n  这一步出错（已急停，记录在 {d.name}/error.txt）：{exc}")
                if name == "env":
                    raise Quit from None  # 网络 / 模型都不行，后面没法测
            finally:
                st["seconds"] = round(time.monotonic() - t0, 1)
                (d / "step.json").write_text(
                    json.dumps(st, indent=2, ensure_ascii=False, default=str)
                )
                s.save()
    except Quit:
        print("\n结束会话")
    finally:
        s.estop()
        s.stop_console()
        s.data["ended"] = time.strftime("%Y-%m-%d %H:%M:%S")
        s.save()
        print(f"\n报告：{(out / 'report.md').relative_to(ROOT)}")
        print("回到有网的地方，告诉 Claude「测完了」，它会读这个文件夹。")


if __name__ == "__main__":
    main()
