"""没有小车时的模拟器：假摄像头画面 + 假小车，用于调试手机控制台界面。

模拟世界很粗糙，只为了让界面和巡检逻辑「有反应」：旋转会改变朝向，前进会靠近目标，
超声波读数、画面里的人和模拟检测结果都来自同一个世界状态。**这些数据不是真实传感器输出。**
故意加了误差：真实转速比标定值快 12%，视场角 62° 而巡检默认按 55° 计算，用来检验巡检的容错。
"""

from __future__ import annotations

import math
import os
import random
import re
import threading
import time

from .camera import FrameHub
from .detection import Detection
from .link import SERVO_CENTER
from .protocol import Motion

HFOV = 62.0  # 度，示意
ROTATE_DEG_PER_S = 70 * 1.12  # 故意比巡检默认标定值快 12%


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
        # SEARCH_CAR_MOCK_ROTATE_DPS=213：按真车标定的转速转（演练路线时转角才对得上）
        self.rotate_dps = (
            float(os.environ.get("SEARCH_CAR_MOCK_ROTATE_DPS") or 0) or ROTATE_DEG_PER_S
        )
        self.pulse_until = 0.0
        self.rng = random.Random(7)
        self.arrive_cm = 0  # 模拟固件 v2 的到达闸门
        self.arrived = False
        self.light = "off"
        self.muted = True
        self.battery_v = 7.78
        self.t0 = time.monotonic()
        self._last = time.monotonic()
        self.cruise, self.cruise_last = 0, 0.0  # 模拟固件 v3 避障巡航（3×3 m 胶带围栏）
        self.cruise_turn_until, self.cruise_turn = 0.0, Motion.ROTATE_RIGHT
        self.wall_hits = 0

    def apply_text(self, text: str) -> None:
        self.step()  # 先把到这一刻为止的运动算完，再换指令（否则停车会吞掉最后一段转动）
        m = re.fullmatch(r"\$(\d),(\d+),(\d+),0#", text)
        if m:
            code, ms = int(m.group(1)), int(m.group(2))
            with self.lock:
                self.cruise = 0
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
                self.x, self.z = self.x + fx * sp * dt, self.z + fz * sp * dt
                if self.arrive_cm and not self.arrived:
                    cm = self._ultrasonic_unlocked()
                    if cm is not None and cm < self.arrive_cm:  # 模拟固件：到达 → 停车 + 警笛
                        self.motion, self.pulse_until = Motion.STOP, 0.0
                        self.arrived, self.light = True, "arrived"
            elif self.motion == Motion.BACKWARD:
                self.x, self.z = self.x - fx * sp * dt, self.z - fz * sp * dt
            elif self.motion == Motion.STRAFE_LEFT:
                self.x, self.z = self.x - rx * sp * dt, self.z - rz * sp * dt
            elif self.motion == Motion.STRAFE_RIGHT:
                self.x, self.z = self.x + rx * sp * dt, self.z + rz * sp * dt
            elif self.motion == Motion.ROTATE_LEFT:
                self.yaw -= self.rotate_dps * dt
            elif self.motion == Motion.ROTATE_RIGHT:
                self.yaw += self.rotate_dps * dt
            if self.pulse_until and now >= self.pulse_until:
                self.motion, self.pulse_until = Motion.STOP, 0.0
            self.battery_v = max(6.4, 7.78 - 0.0004 * (now - self.t0))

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
        if max(abs(ax), abs(az)) > 1.5 or (cm is not None and cm < 20):
            self.wall_hits += max(abs(ax), abs(az)) > 1.5
            self._cruise_turn(now)

    def bearing_to_target(self) -> tuple[float, float]:
        """相机视线（含舵机偏转）到目标的方位角（度，右为正）和距离（米）。"""
        dx, dz = self.target[0] - self.x, self.target[1] - self.z
        dist = math.hypot(dx, dz)
        ang = math.degrees(math.atan2(dx, -dz))
        view = self.yaw + (self.servo - self.servo_center)  # 示意：把舵机当作水平转动
        return (ang - view + 180) % 360 - 180, dist

    def person_box(self) -> tuple[float, float, float, float] | None:
        """人在画面里的框（归一化 cx, cy, w, h）；不在视野里返回 None。"""
        ang, dist = self.bearing_to_target()
        if abs(ang) >= HFOV / 2 or dist < 0.2:
            return None
        if self.detect_range_m and dist > self.detect_range_m:
            return None
        h = min(0.98, 0.75 / max(dist, 0.3))
        w = min(
            0.9, 0.45 / (2 * max(dist, 0.2) * math.tan(math.radians(HFOV / 2)))
        )  # 人宽约 0.45 m
        return 0.5 + ang / HFOV, 0.5 + 0.05 * h, w, h

    def detect(self) -> list[Detection]:
        """模拟检测器：画面中间检测率 80%，边缘 40%，运动中再打三折，偶尔误检。"""
        box = self.person_box()
        with self.lock:
            moving = self.motion != Motion.STOP
        dets = []
        if box is not None:
            p = 0.8 if abs(box[0] - 0.5) < 0.4 else 0.4
            if moving:
                p *= 0.3
            if self.rng.random() < p:
                cx, cy, w, h = box
                conf = self.rng.uniform(0.55, 0.9)
                dets.append(Detection(cx + self.rng.gauss(0, 0.01), cy, w, h, conf))
        if self.rng.random() < 0.01:
            dets.append(Detection(self.rng.random(), 0.5, 0.08, 0.25, self.rng.uniform(0.45, 0.55)))
        return dets

    def ultrasonic_cm(self) -> float | None:
        with self.lock:
            return self._ultrasonic_unlocked()

    def _ultrasonic_unlocked(self) -> float | None:
        dx, dz = self.target[0] - self.x, self.target[1] - self.z
        dist = math.hypot(dx, dz)
        ang = (math.degrees(math.atan2(dx, -dz)) - self.yaw + 180) % 360 - 180
        if abs(ang) < 15:
            return max(0.0, (dist - 0.04 - 0.095) * 100)
        return None  # 前方没有东西：无回波

    def telemetry(self) -> dict:
        return {
            "ultrasonic_cm": self.ultrasonic_cm(),
            "battery_v": round(self.battery_v, 2),
            "line": [820, 790, 805],
            "lights": self.light,
            "simulated": True,
        }


class MockLink:
    """代替 WsLink：不发网络，只更新模拟世界。"""

    def __init__(self, world: MockWorld):
        self.world = world
        self.ok, self.latency_ms, self.last_error, self.sent = True, 3.0, "", 0

    def send(self, text: str) -> bool:
        self.world.apply_text(text)
        self.sent += 1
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
            if ok:
                self.hub.put(enc.tobytes())

    def close(self) -> None:
        self._halt.set()
