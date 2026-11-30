"""方案 D（扫地机式避障巡航 + 胶带虚拟墙 + 电脑兜底，NAVIGATION_PLAN §12）的真车步骤。

固件负责反应（避障、虚拟墙），这里只负责：烧录、测红外对比度、开关巡航、画面不动时让固件避障、
看到人偶交给巡检，以及问操作员看到了什么。
"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

import json
import os
import statistics
import subprocess
import time
from pathlib import Path

from search_car.console_client import ROOT, api, frame_jpeg
from search_car.nav.console_robot import ConsoleRobotConfig

from .catalog import CRUISE_SPEED, FORWARD_MPS, FROZEN_S, LEG_TURN_DEG, TARGET
from .session import Quit, Session


def _serial_port() -> str | None:
    import glob

    ports = sorted(glob.glob("/dev/cu.wchusbserial*") + glob.glob("/dev/cu.usbserial*"))
    return ports[0] if ports else None


def _read_ir(ser, seconds: float) -> list[list[int]]:
    """读 seconds 秒固件打印的 T,左,中,右,... 行，返回 [[左,中,右], ...]。"""
    rows, buf, t_end = [], b"", time.monotonic() + seconds
    while time.monotonic() < t_end:
        buf += ser.read(256)
        while b"\n" in buf:
            line, buf = buf.split(b"\n", 1)
            parts = line.decode(errors="replace").strip().split(",")
            if len(parts) >= 4 and parts[0] == "T":
                try:
                    rows.append([int(x) for x in parts[1:4]])
                except ValueError:
                    pass
    return rows


def step_firmware(s: Session, d: Path) -> dict:
    s.stop_console()
    res: dict = {}
    if not s.gate(
        "烧录固件 v3（方案 D）",
        "① 拔掉 WiFi 摄像头的串口线（不拔会上传失败）；② USB 线接电脑和 Uno；③ 车轮架空（垫个盒子）。"
        "烧录脚本会再要你输入 yes。已经烧过 v3 就按 s 跳过烧录、直接测红外。",
    ):
        res["upload"] = "skipped"
    elif s.args.mock:
        res["upload"] = "mock"
    else:
        port = _serial_port()
        if not port:
            raise RuntimeError("没找到 USB 串口（/dev/cu.wchusbserial*）：USB 线插好了吗？")
        env = {**os.environ, "PORT": port}
        code = subprocess.call(
            [str(ROOT / "scripts" / "build_firmware.sh"), "--upload"], cwd=ROOT, env=env
        )
        res["upload"] = "ok" if code == 0 else f"exit {code}"
        res["port"] = port
        if code != 0:
            raise RuntimeError("烧录失败：看上面的输出（最常见：摄像头线没拔）")
    # 红外对比度：车放在地毯上读一次，车头下方垫胶带再读一次
    if not s.gate(
        "红外对比度（车不动，经 USB 读）",
        "车放在要贴胶带的那块地毯上（车头下方是地毯）。准备好贴虚拟墙用的胶带。",
    ):
        res["ir"] = "skipped"
        return res
    if s.args.mock:
        floor, tape = [[220, 230, 210]] * 10, [[760, 790, 740]] * 10
    else:
        import serial

        port = res.get("port") or _serial_port()
        if not port:
            raise RuntimeError("没找到 USB 串口")
        ser = serial.Serial(port, 115200, timeout=0.2)
        try:
            time.sleep(6.5)  # 打开串口 Uno 会重启，开机前 5 秒在等按键选模式、不收指令
            ser.write(b"$T100#")
            time.sleep(0.3)
            floor = _read_ir(ser, 2.0)
            input("    现在把胶带垫在车头下方（三个红外管正下方都压上胶带），按回车：")
            tape = _read_ir(ser, 2.0)
            ser.write(b"$T0#")
        finally:
            ser.close()
    if not floor or not tape:
        raise RuntimeError("没读到红外读数：固件是 v3 吗？车底装了三路巡线模块吗？")
    f = [int(statistics.median(r[k] for r in floor)) for k in range(3)]
    t = [int(statistics.median(r[k] for r in tape)) for k in range(3)]
    contrast = [abs(a - b) for a, b in zip(f, t)]
    res.update(floor=f, tape=t, contrast=contrast, samples=[len(floor), len(tape)])
    (d / "ir_raw.json").write_text(json.dumps({"floor": floor, "tape": tape}))
    if min(contrast) >= 120:
        s.wall_delta = max(60, int(min(contrast) * 0.5))
        res["verdict"] = "ok"
        print(f"    地毯 {f} · 胶带 {t} · 对比度 {contrast} → 虚拟墙灵敏度 {s.wall_delta}")
    else:
        s.wall_delta = 0
        res["verdict"] = "too_low"
        print(
            f"    地毯 {f} · 胶带 {t} · 对比度只有 {contrast}：分不清！换反差大的胶带（深地毯用白胶带）再测"
        )
    res["wall_delta"] = s.data["wall_delta"] = s.wall_delta
    s.gate(
        "插回摄像头",
        "拔掉 USB，插回摄像头串口线，按小车复位键，等 RGB 白灯（WiFi 模式）、电脑重新连上小车热点。",
    )
    return res


def _small(jpeg: bytes):
    import cv2
    import numpy as np

    g = cv2.imdecode(np.frombuffer(jpeg, np.uint8), cv2.IMREAD_GRAYSCALE)
    return cv2.resize(g, (32, 24), interpolation=cv2.INTER_AREA).astype("float32")


SCAN_GIVE_UP_S = 8.0  # 巡检原地扫描（SCAN / TURN）连续这么久没锁定目标：交回巡航，边走边找


def _patrol_until_lost(base: str, seconds: float, log) -> dict:
    """开巡检，直到到达 / 结束 / 原地扫描超过 SCAN_GIVE_UP_S；返回巡检状态（result 为空 = 交回巡航）。"""
    r = api(base, "/api/patrol", {"action": "start", "calibrate": False})
    if not r.get("ok"):
        raise RuntimeError(f"控制台拒绝开始巡检：{r}")
    t_end, scan_since, last = time.monotonic() + max(seconds, 10.0), None, ""
    p: dict = {}
    while time.monotonic() < t_end:
        time.sleep(0.5)
        p = api(base, "/api/status")["patrol"]
        msg = f"{p['phase']}: {p['message']}"
        if msg != last:
            log(f"  {msg}")
            last = msg
        if p["phase"] in ("ARRIVED", "LOCKED", "NOT_FOUND", "ABORTED"):
            break
        if p["phase"] in ("SCAN", "TURN"):
            scan_since = scan_since or time.monotonic()
            if time.monotonic() - scan_since >= SCAN_GIVE_UP_S:
                p = {
                    **p,
                    "result": None,
                    "message": f"scanned in place {SCAN_GIVE_UP_S:.0f} s without a lock",
                }
                break
        else:
            scan_since = None
    api(base, "/api/patrol", {"action": "stop"})
    return p


def _leg_turn(s: Session, base: str, direction: int) -> int:
    """一段直线走完：停巡航，原地转 LEG_TURN_DEG（direction +1 右 / -1 左），再接着巡航。返回脉冲毫秒。"""
    from search_car.settings import load_patrol_config

    rate = load_patrol_config(TARGET).rotate_deg_per_s  # 真车标定的转速（config/patrol.json）
    api(base, "/api/cruise", {"action": "stop"})
    time.sleep(0.4)
    total = round(LEG_TURN_DEG / rate * 1000)
    motion = "rotate_right" if direction > 0 else "rotate_left"
    for ms in _chunks(total, 900):  # 控制台单个脉冲最多 1000 ms
        api(base, "/api/pulse", {"motion": motion, "ms": ms})
        time.sleep(ms / 1000 + 0.15)
    time.sleep(0.4)
    api(base, "/api/cruise", {"action": "start", "speed": CRUISE_SPEED, "wall": s.wall_delta})
    return total


def _chunks(total_ms: int, most: int) -> list[int]:
    """把 total_ms 拆成每段不超过 most 的整数毫秒，和等于 total_ms（≤ 0 → 空）。
    （原来用浮点余数循环：633.8 ms 发完 633 剩 0.8，int 成 0 就死循环。）"""
    n = -(-max(total_ms, 0) // most)
    return [total_ms // n + (1 if i < total_ms % n else 0) for i in range(n)] if n else []


def cruise_run(s: Session, d: Path, seconds: float, seek: bool) -> dict:
    """方案 D 的电脑一侧：开固件巡航，每 0.2 s 看一眼：画面不动 1.5 s → 让固件避障；
    seek 时看到人偶（置信度够）→ 停巡航、交给巡检对准靠近停车。画面每 0.5 s 存一张。
    --leg L（米）：直线巡航约 L 米就掉头再偏 45°、左右交替（按时间推算，固件自己避障的转向电脑看不到）。"""

    base = s.ensure_console()
    (d / "frames").mkdir(parents=True, exist_ok=True)
    rc = ConsoleRobotConfig()
    ev: list[str] = []
    t0 = time.monotonic()

    def log(msg: str) -> None:
        ev.append(f"{time.monotonic() - t0:6.1f}s {msg}")
        print(f"    {ev[-1]}", flush=True)

    video = None
    if seek:  # 找人偶的每一轮都自动录像（captures/recordings/，视频不入库）
        video = api(base, "/api/record", {"on": True}).get("file")
    r = api(base, "/api/cruise", {"action": "start", "speed": CRUISE_SPEED, "wall": s.wall_delta})
    if not r.get("ok"):
        raise RuntimeError(f"控制台拒绝巡航：{r}")
    if video:
        log(f"recording {video}")
    log(f"cruise on (speed {CRUISE_SPEED}, wall delta {s.wall_delta})")
    res: dict = {"found_s": None, "avoid_requests": 0, "frames": 0, "leg_turns": 0, "video": video}
    prev, frozen_since, last_save = None, None, -1.0
    leg_s = (getattr(s.args, "leg", 0) or 0) / FORWARD_MPS  # 0 = 不掉头
    leg_start, turn_dir = time.monotonic(), 1
    try:
        while time.monotonic() - t0 < seconds:
            time.sleep(0.2)
            now = time.monotonic() - t0
            st = api(base, "/api/status")
            if st["control"]["estopped"] or not st["control"].get("cruise"):
                log("cruise stopped by the console (estop / WiFi lost)")
                break
            jpeg = frame_jpeg(base)
            if now - last_save >= 0.5:
                res["frames"] += 1
                (d / "frames" / f"{res['frames']:04d}_{now:05.1f}s.jpg").write_bytes(jpeg)
                last_save = now
            cur = _small(jpeg)
            fresh = (st["stream"].get("frame_age") or 9) < 0.5
            if prev is not None and fresh and abs(cur - prev).mean() < rc.stall_change:
                frozen_since = now if frozen_since is None else frozen_since
                if now - frozen_since >= FROZEN_S:
                    api(base, "/api/cruise", {"action": "avoid"})
                    res["avoid_requests"] += 1
                    log(f"picture frozen {now - frozen_since:.1f} s -> asked the firmware to avoid")
                    frozen_since = None
            else:
                frozen_since = None
            prev = cur
            if leg_s and time.monotonic() - leg_start >= leg_s:
                ms = _leg_turn(s, base, turn_dir)
                res["leg_turns"] += 1
                log(
                    f"leg {s.args.leg:g} m done -> turned {'right' if turn_dir > 0 else 'left'} {LEG_TURN_DEG} deg ({ms} ms), cruise again"
                )
                turn_dir, leg_start, prev, frozen_since = -turn_dir, time.monotonic(), None, None
                continue
            dets = [
                x for x in st["detector"].get("detections", []) if x.get("conf", 0) >= rc.min_conf
            ]
            if seek and dets:
                best = max(dets, key=lambda x: x["conf"])
                res["found_s"] = res["found_s"] or round(now, 1)
                log(f"target seen (conf {best['conf']:.2f}) -> stop cruise, patrol takes over")
                api(base, "/api/cruise", {"action": "stop"})
                p = _patrol_until_lost(base, seconds - now, log)
                res["patrol"] = {k: p.get(k) for k in ("result", "message", "elapsed", "phase")}
                res["handoffs"] = res.get("handoffs", 0) + 1
                if p.get("result") == "ARRIVED" or time.monotonic() - t0 >= seconds:
                    break
                # 原地扫不到 / 跟丢：回去巡航，边走边找（固件巡航自己会避障、后退）
                api(
                    base,
                    "/api/cruise",
                    {"action": "start", "speed": CRUISE_SPEED, "wall": s.wall_delta},
                )
                log("patrol gave up in place -> back to cruise, searching while moving")
                prev, frozen_since, leg_start = None, None, time.monotonic()
    finally:
        try:
            api(base, "/api/cruise", {"action": "stop"})
        except OSError:
            s.estop()
        if video:
            try:
                api(base, "/api/record", {"on": False})
            except OSError:
                pass
        res["seconds"] = round(time.monotonic() - t0, 1)
        res["events"] = ev
        (d / "events.txt").write_text("\n".join(ev))
    return res


def step_lifted(s: Session, d: Path) -> dict:
    if not s.gate(
        "架空试巡航（车轮离地，车不会跑）",
        "车架空（垫盒子，四个轮子都悬空），车头前方 20 cm 内不要有东西（不然超声波会让它一直避障）。",
    ):
        return {"status": "skipped"}
    base = s.ensure_console()
    r = cruise_run(s, d / "a_forward", 3.0, seek=False)
    fwd = s.ask("四个轮子都在往前转吗？[y/N]：", "y")
    api(base, "/api/cruise", {"action": "start", "speed": CRUISE_SPEED, "wall": s.wall_delta})
    time.sleep(1.0)
    api(base, "/api/cruise", {"action": "avoid"})
    time.sleep(2.5)
    api(base, "/api/cruise", {"action": "stop"})
    seq = s.ask("发「卡住」后：先倒转、再左右原地转、再往前？[y/N]：", "y")
    time.sleep(0.5)
    stopped = s.ask("现在轮子停了吗？[y/N]：", "y")
    return {"forward": fwd, "avoid_sequence": seq, "stopped_after": stopped, "run": r}


def step_avoid(s: Session, d: Path) -> dict:
    rows = []
    for k in range(1, s.args.trials_avoid + 1):
        side = ("左", "右", "左")[(k - 1) % 3]
        other = "右" if side == "左" else "左"
        if not s.gate(
            f"超声波避障 {k}/{s.args.trials_avoid}（车会前进，最多 10 s）",
            f"车放地上，正前方 60 cm 放纸箱；纸箱{other}边再放个东西挡住，让{side}边空着。周围不要贴胶带。人站在车后。",
        ):
            continue
        r = cruise_run(s, d / f"{k:02d}", 4.0 if s.args.quick else 10.0, seek=False)
        row = {
            "trial": k,
            "open_side": side,
            **{x: r[x] for x in ("seconds", "avoid_requests", "frames")},
        }
        row["stopped_before_box"] = s.ask("在纸箱前停下了（没撞上）？[y/N]：", "y")
        row["went"] = s.ask("最后转向哪边走了？[左/右/没转]：", side)
        row["bumps_seen"] = s.ask_num("车身碰到东西几次：", 0)
        row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append(row)
    return {"rows": rows}


def step_tape(s: Session, d: Path) -> dict:
    rows = []
    if s.wall_delta == 0:
        print("    红外分不清胶带（对比度太低）：虚拟墙关着，这一步只能看到车开出去")
    for k in range(1, s.args.trials_tape + 1):
        angle = ("正对", "斜 45°", "斜 30°")[(k - 1) % 3]
        if not s.gate(
            f"虚拟墙 {k}/{s.args.trials_tape}（车会前进，最多 10 s）",
            f"地上贴好 3×3 m 胶带框。车放框里、离一条边 60 cm，车头{angle}朝那条边。框里别放障碍物。人站在框外。",
        ):
            continue
        r = cruise_run(s, d / f"{k:02d}", 4.0 if s.args.quick else 10.0, seek=False)
        row = {"trial": k, "angle": angle, "seconds": r["seconds"], "frames": r["frames"]}
        row["stopped_at_tape"] = s.ask("压到胶带就后退了？[y/N]：", "y")
        row["back_inside"] = s.ask("转完是朝框里走的？[y/N]：", "y")
        row["crossed_cm"] = s.ask_num("车头越过胶带最多几 cm（没越过输 0）：", 3)
        row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append(row)
    return {"rows": rows, "wall_delta": s.wall_delta}


def step_search(s: Session, d: Path) -> dict:
    rows = []
    spots = ("椅子后面", "桌子底下", "柜子侧面", "框的角落", "纸箱后面")
    for k in range(1, s.args.trials_search + 1):
        where = spots[(k - 1) % len(spots)]
        if not s.gate(
            f"找人偶 {k}/{s.args.trials_search}（3×3 m 胶带框里，最多 3 min）",
            f"装膜。人偶藏在：{where}（从起点看不到）。车放框中间。人站在框外，随时准备 Ctrl+C。",
        ):
            continue
        r = cruise_run(s, d / f"{k:02d}", 60.0 if s.args.quick else 180.0, seek=True)
        p = r.get("patrol") or {}
        row = {
            "trial": k,
            "hidden": where,
            "found_s": r["found_s"],
            "patrol": p.get("result"),
            "seconds": r["seconds"],
            "avoid_requests": r["avoid_requests"],
            "frames": r["frames"],
        }
        mock_arrived = "y" if p.get("result") == "ARRIVED" else "n"
        row["really_arrived"] = s.ask(
            "车真的停在人偶前面（≤ 40 cm、对着它）？[y/N]：", mock_arrived
        )
        row["bumps_seen"] = s.ask_num("车身碰到东西几次：", 0)
        row["left_area"] = s.ask("车有没有整个开出胶带框？[y/N]：", "n")
        row["note"] = s.ask("看到什么随手记一句（回车跳过）：", "")
        rows.append(row)
        seen = f"看到人偶 {r['found_s']} s" if r["found_s"] else "没看到人偶"
        print(f"    {seen} · 巡检 {p.get('result')}")
    return {"rows": rows}


def step_demo(s: Session, d: Path) -> dict:
    """演示：一轮 = 巡航避障 → 看到人偶就对准、靠近、停车。回车开下一轮，q 结束。"""
    rows: list[dict] = []
    k = 0
    while True:
        k += 1
        try:
            go = s.gate(
                f"演示第 {k} 轮（最多 3 min）",
                "人偶装膜放在场地里；车放起点。场地四周用墙 / 纸箱围住（底部悬空的家具超声波测不到）。人站在场地外，随时 Ctrl+C。",
            )
        except Quit:
            break
        if not go:
            continue
        r = cruise_run(s, d / f"{k:02d}", 60.0 if s.args.quick else 180.0, seek=True)
        p = r.get("patrol") or {}
        row = {
            "trial": k,
            "found_s": r["found_s"],
            "patrol": p.get("result"),
            "seconds": r["seconds"],
            "avoid_requests": r["avoid_requests"],
            "frames": r["frames"],
            "leg_turns": r.get("leg_turns", 0),
            "video": r.get("video"),
        }
        row["really_arrived"] = s.ask(
            "车真的停在人偶前面？[y/N]：", "y" if p.get("result") == "ARRIVED" else "n"
        )
        row["bumps_seen"] = s.ask_num("车身碰到东西几次：", 0)
        row["note"] = s.ask("随手记一句（回车跳过）：", "")
        rows.append(row)
        s.data["steps"]["demo"]["result"] = {"rows": rows}
        s.save()  # 每轮做完就写盘
        seen = f"看到人偶 {r['found_s']} s" if r["found_s"] else "没看到人偶"
        print(f"    {seen} · 巡检 {p.get('result')}")
        if s.args.yes:
            break  # 演练只跑一轮
    return {"rows": rows}
