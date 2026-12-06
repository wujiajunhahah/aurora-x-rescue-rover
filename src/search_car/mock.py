"""没有小车时的模拟器：假摄像头画面 + 假小车，用于调试手机控制台界面。

模拟世界很粗糙，只为了让界面和巡检逻辑「有反应」：旋转会改变朝向，前进会靠近目标，
超声波读数、画面里的人和模拟检测结果都来自同一个世界状态。**这些数据不是真实传感器输出。**
故意加了误差：真实转速比标定值快 12%，视场角 62° 而巡检默认按 55° 计算，用来检验巡检的容错。
贴近人偶时照真车的样子（11-30 复盘）：框占满画面后几乎检不到，偶尔冒出一个小一截、置信度低的框。
可选：障碍物（SEARCH_CAR_MOCK_OBSTACLES）、逐帧轨迹（SEARCH_CAR_MOCK_TRACE，演示动画用，
见 MockTrace）。
"""

from __future__ import annotations

import json
import math
import os
import random
import re
import threading
import time
from pathlib import Path

from .camera import FrameHub
from .detection import Detection
from .link import SERVO_CENTER
from .patrol.config import PatrolConfig
from .protocol import Motion

HFOV = 62.0  # 度，示意
# 故意比巡检默认转速快 12%（巡检默认值从 70 改成 200 后，这里一直停在 78°/s，模拟车只转该转的四成；
# 扇区大转身不再跟在线学习走以后（D-050）这个差别就露出来了）
ROTATE_DEG_PER_S = PatrolConfig.rotate_deg_per_s * 1.12
FENCE_M = 1.5  # 胶带围栏的半边长：以起点为中心 3 m × 3 m
# 目标按木质人偶算（最终目标，约 45 cm 高、20 cm 宽；摄像头离地 10 cm）：
# 框高约 = BOX_H_1M / 距离（米），1 m 外半个画面，0.5 m 以内就比画面还高
BOX_H_1M, TARGET_W_M = 0.5, 0.2
# 真车贴近人偶时（11-30 复盘）：框占满画面后几乎检不到（只拍到腿）；很近时偶尔冒出一个
# 小一截、置信度低的框（17:54：框高 1.00 之后来了一个 0.53、置信度 0.28 的）
FULL_FRAME_P = 0.2  # 人偶比画面还高时，检测率乘这个
PARTIAL_P = 0.05  # 很近（框高 ≥ 0.85）时每帧冒出小框的概率；SEARCH_CAR_MOCK_PARTIAL 可改
TARGET_R_M, CAR_FRONT_M, CAR_R_M = 0.04, 0.095, 0.1  # 人偶腿的半径、车头探出、车身半径


class MockWorld:
    def __init__(self):
        self.lock = threading.Lock()
        self.yaw = 0.0  # 度，0 朝向 -Z
        self.x, self.z = 0.0, 0.0
        self.motion = Motion.STOP
        self.servo = SERVO_CENTER
        self.servo_center = SERVO_CENTER  # 摄像头真正正对车头的舵机角度（可模拟舵机装偏）
        self.target = (-1.2, 0.9)  # 人的位置（米），开局在左后方，必须扫描才能看到
        # 可选（演练「走着找」用，默认不变）：SEARCH_CAR_MOCK_TARGET="x,z" 换人偶位置，
        # SEARCH_CAR_MOCK_RANGE_M=1.2 只在这么远以内认得出来（真车装膜后也是远了认不出）
        if os.environ.get("SEARCH_CAR_MOCK_TARGET"):
            self.target = tuple(float(v) for v in os.environ["SEARCH_CAR_MOCK_TARGET"].split(","))
        self.detect_range_m = float(os.environ.get("SEARCH_CAR_MOCK_RANGE_M") or 0) or None
        # SEARCH_CAR_MOCK_ROTATE_DPS：模拟车的转速。设成模拟控制台以为的转速（巡检默认值），
        # 转角才对得上
        # （tools/export_demo.py 就是这样传的；模拟器不读真车标定 config/patrol.json）
        self.rotate_dps = (
            float(os.environ.get("SEARCH_CAR_MOCK_ROTATE_DPS") or 0) or ROTATE_DEG_PER_S
        )
        self.pulse_until = 0.0
        self.rng = random.Random(7)
        self.arrive_cm = 0  # 模拟固件 v2 的到达闸门
        self.arrived = False
        self.light = "off"
        self.muted = True
        self.watchdog_ms, self.last_cmd = 0, time.monotonic()  # 模拟固件 v2 超时停车（$W）
        self.battery_v = 7.78
        self.t0 = time.monotonic()
        self._last = time.monotonic()
        self.cruise, self.cruise_last = 0, 0.0  # 模拟固件 v3 避障巡航（3×3 m 胶带围栏）
        self.cruise_turn_until, self.cruise_turn = 0.0, Motion.ROTATE_RIGHT
        self.wall_hits = 0
        self.ir_enabled, self.ir_until = True, 0.0  # 模拟固件 v4 红外遥控（$K 开关、按住续期）
        self.ir_presses = 0
        # 可选（演练 stage 3 避障用，默认没有）：圆柱障碍物（米）
        # SEARCH_CAR_MOCK_OBSTACLES="x,z,r;x,z,r"
        self.obstacles = [
            tuple(float(v) for v in o.split(","))
            for o in (os.environ.get("SEARCH_CAR_MOCK_OBSTACLES") or "").split(";")
            if o.strip()
        ]
        self.partial_p = float(os.environ.get("SEARCH_CAR_MOCK_PARTIAL") or PARTIAL_P)
        self.bumps, self._touching = 0, False  # 撞上障碍物或人偶的次数
        self.last_dets: tuple[float, list[Detection]] = (0.0, [])  # 最近一帧的检测（轨迹用）

    def apply_text(self, text: str) -> None:
        self.step()  # 先把到这一刻为止的运动算完，再换指令（否则停车会吞掉最后一段转动）
        m = re.fullmatch(r"\$(\d),(\d+),(\d+),0#", text)
        if m:
            code, ms = int(m.group(1)), int(m.group(2))
            with self.lock:
                self.last_cmd = time.monotonic()
                self.cruise, self.ir_until = 0, 0.0  # 电脑的运动指令优先，红外让位
                self.motion = Motion(code) if 1 <= code <= 7 else Motion.STOP
                self.pulse_until = time.monotonic() + ms / 1000 if ms else 0.0  # 模拟固件 v2 计时
            return
        m = re.fullmatch(r"\$M(\d+)#", text)
        if m:
            with self.lock:
                speed = int(m.group(1))
                if speed and not self.cruise:
                    self.cruise_turn_until, self.pulse_until = 0.0, 0.0
                if not speed and self.cruise:
                    self.motion = Motion.STOP
                self.cruise, self.cruise_last = speed, time.monotonic()
                self.last_cmd, self.ir_until = self.cruise_last, 0.0
            return
        if text == "$N#":
            with self.lock:
                if self.cruise and not self.cruise_turn_until:
                    self._cruise_turn(time.monotonic())
            return
        m = re.fullmatch(r"\$B(\d{3})#", text)
        if m:
            with self.lock:
                self.servo = int(m.group(1))
            return
        m = re.fullmatch(r"\$K(\d)#", text)
        if m:
            with self.lock:
                self.ir_enabled = m.group(1) != "0"
                if not self.ir_enabled and self.ir_until:
                    self.motion, self.ir_until = Motion.STOP, 0.0
            return
        m = re.fullmatch(r"\$W(\d+)#", text)
        if m:
            with self.lock:
                self.watchdog_ms = int(m.group(1))
            return
        m = re.fullmatch(r"\$([ALS])(\d+)#", text)
        if m:
            key, val = m.group(1), int(m.group(2))
            names = ["off", "search", "found", "approach", "arrived", "stopped"]
            with self.lock:
                if key == "A":
                    self.arrive_cm, self.arrived = val, self.arrived and val > 0
                elif key == "L" and val < len(names):
                    if not (names[val] == "arrived" and self.light == "arrived"):
                        self.light = names[val]
                elif key == "S":
                    self.muted = val == 0

    IR_HOLD_S = 0.3  # 固件 v4 的 IR_HOLD_MS

    def ir_press(self, motion: Motion) -> bool:
        """模拟有人按红外遥控器（按住时遥控器约 110 ms 重发一次，测试里循环调用）。
        Motion.STOP = 电源键。返回固件有没有接受（$K0# 关着时不接受）。"""
        self.step()
        with self.lock:
            self.ir_presses += 1
            if not self.ir_enabled:
                return False
            now = time.monotonic()
            self.cruise, self.pulse_until = 0, 0.0
            self.motion = Motion(motion)
            self.arrived, self.arrive_cm = False, 0  # 和固件一样：人开车时解开到达锁定
            self.ir_until = 0.0 if self.motion == Motion.STOP else now + self.IR_HOLD_S
            self.last_cmd = now
            return True

    def step(self) -> None:
        now = time.monotonic()
        with self.lock:
            end = min(now, self.pulse_until) if self.pulse_until else now  # 脉冲按固件计时准时结束
            dt, self._last = max(0.0, end - self._last), now
            sp = 0.16  # m/s
            rad = math.radians(self.yaw)
            fx, fz = math.sin(rad), -math.cos(rad)
            rx, rz = math.cos(rad), math.sin(rad)
            if self.cruise:
                self._cruise_step(now)
            if self.motion == Motion.FORWARD and self.arrived:
                self.motion, self.pulse_until = Motion.STOP, 0.0  # 闸门锁住前进
            if self.motion == Motion.FORWARD:
                self._move(fx * sp * dt, fz * sp * dt)
                if self.arrive_cm and not self.arrived:
                    cm = self._ultrasonic_unlocked()
                    if cm is not None and cm < self.arrive_cm:  # 模拟固件：到达 → 停车 + 警笛
                        self.motion, self.pulse_until = Motion.STOP, 0.0
                        self.arrived, self.light = True, "arrived"
            elif self.motion == Motion.BACKWARD:
                self._move(-fx * sp * dt, -fz * sp * dt)
            elif self.motion == Motion.STRAFE_LEFT:
                self._move(-rx * sp * dt, -rz * sp * dt)
            elif self.motion == Motion.STRAFE_RIGHT:
                self._move(rx * sp * dt, rz * sp * dt)
            elif self.motion == Motion.ROTATE_LEFT:
                self.yaw -= self.rotate_dps * dt
            elif self.motion == Motion.ROTATE_RIGHT:
                self.yaw += self.rotate_dps * dt
            if self.pulse_until and now >= self.pulse_until:
                self.motion, self.pulse_until = Motion.STOP, 0.0
            if self.ir_until and now >= self.ir_until:  # 遥控器松手
                self.motion, self.ir_until = Motion.STOP, 0.0
            # 固件超时停车：持续运动（非脉冲、非巡航）超过 watchdog_ms 没收到运动指令就停
            if (
                self.watchdog_ms
                and self.motion != Motion.STOP
                and not self.pulse_until
                and not self.cruise
                and now - self.last_cmd > self.watchdog_ms / 1000
            ):
                self.motion = Motion.STOP
            self.battery_v = max(6.4, 7.78 - 0.0004 * (now - self.t0))

    def _move(self, dx: float, dz: float) -> None:
        """平移（持锁调用）。撞上障碍物或人偶就停在原地（真车会顶住、打滑），记一次碰撞。"""
        nx, nz = self.x + dx, self.z + dz
        things = [(*self.target, TARGET_R_M), *self.obstacles]
        if any(math.hypot(nx - ox, nz - oz) < r + CAR_R_M for ox, oz, r in things):
            self.bumps += not self._touching
            self._touching = True
            return
        self.x, self.z, self._touching = nx, nz, False

    def _cruise_turn(self, now: float) -> None:
        self.cruise_turn = self.rng.choice((Motion.ROTATE_LEFT, Motion.ROTATE_RIGHT))
        self.cruise_turn_until = now + self.rng.uniform(0.47, 0.75)

    def _cruise_step(self, now: float) -> None:
        """模拟固件巡航（持锁调用）：直走；出 3×3 m 胶带框或前方近就随机转开；没有心跳就停。"""
        if now - self.cruise_last > 0.6:
            self.cruise, self.motion = 0, Motion.STOP
            return
        if self.cruise_turn_until:
            self.motion = self.cruise_turn
            if now >= self.cruise_turn_until:
                self.cruise_turn_until = 0.0
            return
        self.motion = Motion.FORWARD
        rad = math.radians(self.yaw)
        ax, az = self.x + 0.1 * math.sin(rad), self.z - 0.1 * math.cos(rad)
        cm = self._ultrasonic_unlocked()
        if max(abs(ax), abs(az)) > FENCE_M or (cm is not None and cm < 20):
            self.wall_hits += max(abs(ax), abs(az)) > FENCE_M
            self._cruise_turn(now)

    def bearing_to_target(self) -> tuple[float, float]:
        """相机视线（含舵机偏转）到目标的方位角（度，右为正）和距离（米）。"""
        dx, dz = self.target[0] - self.x, self.target[1] - self.z
        dist = math.hypot(dx, dz)
        ang = math.degrees(math.atan2(dx, -dz))
        view = self.yaw + (self.servo - self.servo_center)  # 示意：把舵机当作水平转动
        return (ang - view + 180) % 360 - 180, dist

    def person_box(self) -> tuple[float, float, float, float] | None:
        """人偶在画面里的框（归一化 cx, cy, w, h）；不在视野里、被挡住返回 None。"""
        ang, dist = self.bearing_to_target()
        if abs(ang) >= HFOV / 2 or dist < 0.2 or self._hidden():
            return None
        if self.detect_range_m and dist > self.detect_range_m:
            return None
        h = min(1.0, BOX_H_1M / dist)
        w = min(0.9, TARGET_W_M / (2 * dist * math.tan(math.radians(HFOV / 2))))
        return 0.5 + ang / HFOV, 0.5 + 0.05 * h, w, h

    def _hidden(self) -> bool:
        """视线被障碍物挡住：障碍物圆心到「摄像头—人偶」线段的距离小于半径。"""
        (tx, tz), (x, z) = self.target, (self.x, self.z)
        vx, vz = tx - x, tz - z
        n = vx * vx + vz * vz or 1e-9
        for ox, oz, r in self.obstacles:
            k = max(0.0, min(1.0, ((ox - x) * vx + (oz - z) * vz) / n))
            if math.hypot(x + k * vx - ox, z + k * vz - oz) < r:
                return True
        return False

    def detect(self) -> list[Detection]:
        """模拟检测器：画面中间检测率 80%，边缘 40%，运动中再打三折，偶尔误检；贴近时照真车。"""
        box = self.person_box()
        with self.lock:
            moving = self.motion != Motion.STOP
        dets = []
        if box is not None:
            cx, cy, w, h = box
            p = 0.8 if abs(cx - 0.5) < 0.4 else 0.4
            if BOX_H_1M / self.bearing_to_target()[1] > 1:  # 比画面还高：只拍到腿
                p *= FULL_FRAME_P
            if moving:
                p *= 0.3
            if self.rng.random() < p:
                conf = self.rng.uniform(0.55, 0.9)
                dets.append(Detection(cx + self.rng.gauss(0, 0.01), cy, w, h, conf))
            elif h >= 0.85 and self.rng.random() < self.partial_p:  # 只框到一部分（腿、半身）
                k = self.rng.uniform(0.45, 0.65)
                part = (cx + self.rng.uniform(-0.1, 0.15), cy + (1 - k) * h / 2, 1.5 * w, k * h)
                dets.append(Detection(*part, self.rng.uniform(0.25, 0.35)))
        if self.rng.random() < 0.01:
            dets.append(Detection(self.rng.random(), 0.5, 0.08, 0.25, self.rng.uniform(0.45, 0.55)))
        self.last_dets = (time.time(), dets)
        return dets

    def ultrasonic_cm(self) -> float | None:
        with self.lock:
            return self._ultrasonic_unlocked()

    def _ultrasonic_unlocked(self) -> float | None:
        """前方 ±15° 内最近的东西（人偶或障碍物）的表面距离（cm）；前方没有东西：无回波。"""
        best = None
        for ox, oz, r in [(*self.target, TARGET_R_M), *self.obstacles]:
            dx, dz = ox - self.x, oz - self.z
            ang = (math.degrees(math.atan2(dx, -dz)) - self.yaw + 180) % 360 - 180
            if abs(ang) < 15:
                cm = max(0.0, (math.hypot(dx, dz) - r - CAR_FRONT_M) * 100)
                best = cm if best is None else min(best, cm)
        return best

    def telemetry(self) -> dict:
        return {
            "ultrasonic_cm": self.ultrasonic_cm(),
            "battery_v": round(self.battery_v, 2),
            "line": [820, 790, 805],
            "lights": self.light,
            "simulated": True,
        }


class MockTrace:
    """演示动画用的逐帧轨迹（JSON Lines），设了 SEARCH_CAR_MOCK_TRACE=文件 才记。

    第一行是场地（人偶、障碍物、围栏、视场角）；之后每 0.1 s 一行：时间、车的位置和朝向、
    摄像头偏角、在不在动、巡检阶段和提示、这段时间里检测器给出的框、新的巡检事件、灯、
    碰撞次数、在录的视频。
    tools/export_demo.py 读它。
    """

    def __init__(self, path: Path, world: MockWorld):
        self.world, self._last, self._det_t, self._seen = world, 0.0, 0.0, set()
        self.f = path.open("a")
        place = {"target": world.target, "obstacles": world.obstacles, "fence_m": FENCE_M}
        self._write({"world": {**place, "hfov": HFOV, "servo_center": world.servo_center}})

    @classmethod
    def from_env(cls, world: MockWorld) -> MockTrace | None:
        path = os.environ.get("SEARCH_CAR_MOCK_TRACE")
        return cls(Path(path), world) if path else None

    def tick(self, status: dict, recording: str | None = None) -> None:
        now = time.time()
        if now - self._last < 0.1 or self.f.closed:
            return
        self._last, w = now, self.world
        with w.lock:
            row = {
                "t": round(now, 3),
                "x": round(w.x, 3),
                "z": round(w.z, 3),
                "yaw": round(w.yaw, 1),
                "pan": w.servo - w.servo_center,
                "moving": w.motion != Motion.STOP,
                "light": w.light,
                "bumps": w.bumps,
            }
        det_t, dets = w.last_dets
        if det_t > self._det_t:
            self._det_t = det_t
            row["dets"] = [[round(v, 3) for v in (d.cx, d.cy, d.w, d.h, d.conf)] for d in dets]
        row.update(phase=status["phase"], msg=status["message"])
        new = [e for e in status["events"] if e not in self._seen]  # 事件带时间戳，不会重复
        if new:
            row["events"] = new
            self._seen.update(new)
        if recording:
            row["rec"] = recording
        self._write(row)

    def _write(self, row: dict) -> None:
        self.f.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.f.flush()

    def close(self) -> None:
        self.f.close()


class MockLink:
    """代替 WsLink：不发网络，只更新模拟世界。

    故障注入（压力测试、演练断网用）：fail_p 每条指令丢掉的概率，delay_s 每条指令的延迟，
    down_until（time.monotonic() 时刻）之前全部发不出去。前两个也可以用环境变量
    SEARCH_CAR_MOCK_FAIL_P、SEARCH_CAR_MOCK_DELAY_S 设。
    """

    def __init__(self, world: MockWorld):
        self.world = world
        self.ok, self.latency_ms, self.last_error, self.sent = True, 3.0, "", 0
        self.fail_p = float(os.environ.get("SEARCH_CAR_MOCK_FAIL_P") or 0)
        self.delay_s = float(os.environ.get("SEARCH_CAR_MOCK_DELAY_S") or 0)
        self.down_until = 0.0
        self.lost = 0
        self._rng = random.Random(11)

    def send(self, text: str) -> bool:
        if self.delay_s:
            time.sleep(self.delay_s)
        if time.monotonic() < self.down_until or (self.fail_p and self._rng.random() < self.fail_p):
            self.ok, self.last_error = False, "simulated: command lost"
            self.lost += 1
            return False
        self.world.apply_text(text)
        self.sent += 1
        self.ok, self.last_error = True, ""
        return True


WALL_R = 2.5  # 模拟场地四周墙面的半径（米）


class MockCamera(threading.Thread):
    def __init__(self, hub: FrameHub, world: MockWorld, fps: float = 8.0):
        super().__init__(name="mock-camera", daemon=True)
        self.hub, self.world, self.period = hub, world, 1 / fps
        rng = random.Random(3)
        self.wall = [
            (
                rng.uniform(-180, 180),
                rng.uniform(3, 14),
                rng.uniform(0.15, 0.4),
                tuple(int(rng.uniform(120, 215)) for _ in range(3)),
            )
            for _ in range(26)
        ]
        self.connected = True
        self.error = ""
        self.stall_until = 0.0  # 故障注入：这个时刻之前不出新画面（画面卡住）
        self._halt = threading.Event()

    def run(self) -> None:
        import cv2
        import numpy as np

        w, h = 320, 240
        while not self._halt.wait(self.period):
            self.world.step()
            img = np.zeros((h, w, 3), np.uint8)
            img[: h // 2] = (236, 232, 226)  # 天花板/墙
            img[h // 2 :] = (150, 150, 152)  # 地面
            # 地砖缝：随前进距离向下滚动（透视近似），让「车有没有动」在画面上看得出来
            with self.world.lock:
                rad = math.radians(self.world.yaw)
                travel = self.world.x * math.sin(rad) - self.world.z * math.cos(rad)
            for k in range(1, 9):
                depth = k * 0.25 - travel % 0.25 + 0.05
                y = int(h / 2 + (h / 2) * min(1.0, 0.12 / depth))
                cv2.line(img, (0, y), (w - 1, y), (105, 105, 110), 3)
            # 墙上不规则的色块（门、柜子、海报），立在半径 WALL_R 的一圈墙上：
            # 转向时横向滚动（标定能测平移），前进时按距离放大散开（标定能测扩展焦点）
            with self.world.lock:
                view = self.world.yaw + (self.world.servo - self.world.servo_center)
                cx, cz = self.world.x, self.world.z
            for ang, width, top, shade in self.wall:
                px, pz = WALL_R * math.sin(math.radians(ang)), -WALL_R * math.cos(math.radians(ang))
                dist = max(0.3, math.hypot(px - cx, pz - cz))
                bearing = math.degrees(math.atan2(px - cx, -(pz - cz)))
                k = WALL_R / dist  # 越近越大
                x0 = w / 2 + (((bearing - view + 180) % 360 - 180) / HFOV) * w
                x1 = x0 + width * k / HFOV * w
                y0, y1 = h / 2 - (h / 2 - top * h) * k, h / 2 + 0.08 * h * k
                if x1 > 0 and x0 < w:
                    cv2.rectangle(img, (int(x0), int(y0)), (int(x1), int(y1)), shade, -1)
            box = self.world.person_box()
            if box is not None:
                bcx, bcy, bw, bh = box
                x0, x1 = int((bcx - bw / 2) * w), int((bcx + bw / 2) * w)
                y0, y1 = int((bcy - bh / 2) * h), int((bcy + bh / 2) * h)
                head = max(3, int((x1 - x0) * 0.32))
                cv2.rectangle(img, (x0, y0 + 2 * head), (x1, y1), (120, 70, 40), -1)  # 衣服
                cv2.circle(img, ((x0 + x1) // 2, y0 + head), head, (150, 180, 225), -1)  # 头
            img = cv2.GaussianBlur(img, (0, 0), 3.0)  # 模糊膜
            ok, enc = cv2.imencode(".jpg", img, [cv2.IMWRITE_JPEG_QUALITY, 80])
            if ok and time.monotonic() >= self.stall_until:
                self.hub.put(enc.tobytes())

    def close(self) -> None:
        self._halt.set()
