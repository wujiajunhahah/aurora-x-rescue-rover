"""扫描阶段：蛇形扫视点 → 候选 → 连续几帧确认；扇区扫完转身，转身途中看到目标就刹车。

混入 Patrol 使用：依赖 core.Patrol 的状态（s、cfg、coverage、heading、_rot、_frames）
和动作原语（_move_servo、_wait、_start_rotation、_finish、_event、_found）。
"""

from __future__ import annotations

import math

from ..detection import Detection
from .state import _Rotation


class ScanPhase:
    def _snake_order(self) -> list[int]:
        """蛇形扫描：从离当前舵机近的那一端开始，少走回头路。"""
        order = list(self.cfg.viewpoints)
        if abs(self.s.servo - order[-1]) < abs(self.s.servo - order[0]):
            order.reverse()
        return order

    # ---------------- 扫描与确认 ----------------
    def _begin_sector(self, now: float, order: list[int]) -> None:
        self.s.vp_order, self.s.vp_idx = order, 0
        self._goto_viewpoint(now)

    def _goto_viewpoint(self, now: float) -> None:
        moved = self._move_servo(self.s.vp_order[self.s.vp_idx])
        self._wait(now, self.cfg.servo_settle_s if moved else 0.0)
        self.s.view_frames = self.s.confirm_hits = self.s.confirm_misses = 0
        self.s.phase = "SCAN"
        n, i = len(self.s.vp_order), self.s.vp_idx + 1
        self.s.message = (
            f"Lost it: looking where it was last seen, view {i}/{n}"
            if self._recover
            else f"Scanning sector {self.s.sector + 1}, view {i}/{n}"
        )

    def _on_scan_frame(self, now: float, det: Detection | None, sig) -> None:
        if det is None:
            self.s.view_frames += 1
            if self.s.view_frames >= self.cfg.view_frames():
                self._mark_seen(self.s.view_frames)
                self._next_viewpoint(now)
            return
        rel = self._rel_of(det)
        self._confirm(now, rel, recenter=abs(det.cx - 0.5) > self.cfg.recenter_beyond)

    def _confirm(self, now: float, rel: float, recenter: bool) -> None:
        """停下确认候选；离画面中心远就先把舵机转过去（第一帧不计数）。"""
        self.s.phase, self.s.confirm_misses, self.s.last_rel = "CONFIRM", 0, rel
        if recenter and self._move_servo(self._servo_for(rel)):
            self._wait(now, self.cfg.servo_settle_s)
            self.s.confirm_hits = 0
            self.s.message = f"Candidate at {rel:+.0f} deg, centering camera"
        else:
            self.s.confirm_hits = 1
            self.s.message = f"Candidate at {rel:+.0f} deg, confirming 1/{self.cfg.confirm_frames}"

    def _on_confirm_frame(self, now: float, det: Detection | None, sig) -> None:
        rel = self._rel_of(det) if det is not None else None
        same = rel is not None and (
            self.s.confirm_hits == 0 or abs(rel - self.s.last_rel) <= self.cfg.confirm_max_jump_deg
        )
        if not same:
            self.s.confirm_misses += 1
            if self.s.confirm_misses > self.cfg.miss_limit():
                self._event(f"Candidate at {self.s.last_rel:+.0f} deg not confirmed")
                self._next_viewpoint(now)  # 不计入覆盖：这个方向还可能有目标
            return
        self.s.confirm_hits += 1
        self.s.last_rel = rel
        hits, need = self.s.confirm_hits, self.cfg.confirm_frames
        self.s.message = f"Candidate at {rel:+.0f} deg, confirming {hits}/{need}"
        if hits >= need:
            self._found(now, rel)

    def _mark_seen(self, frames: int) -> None:
        """当前视野（只取中间部分）看了 frames 帧都没目标。先暂存，扇区结束（车头要动之前）再记。"""
        self._pending_marks.append((self._pan(self.s.servo), frames))

    def _mark(self, center: float, frames: int) -> None:
        keep = (1 - self.cfg.detect_prob) ** frames
        self.coverage.mark(center, self.cfg.hfov_deg * self.cfg.fov_use / 2, keep)

    def _flush_marks(self) -> None:
        for pan, frames in self._pending_marks:
            self._mark(self.heading + pan, frames)
        self._pending_marks = []

    def _next_viewpoint(self, now: float) -> None:
        self.s.vp_idx += 1
        if self.s.vp_idx < len(self.s.vp_order):
            self._goto_viewpoint(now)
            return
        if not self.cfg.drive:  # 只扫不走：舵机能看到的约 150° 扫完就结束
            self._finish("NOT_FOUND", "Camera-only scan done, no target in front")
            return
        self._flush_marks()  # 这个朝向扫完了：把覆盖记上，再决定是否结束
        self.s.sector += 1
        per_rev = math.ceil(360.0 / self.cfg.body_step_deg)
        swept = self.s.sector >= per_rev and self.coverage.residual() < self.cfg.residual_done
        if self.sweeps and (swept or self.s.sector >= 2 * per_rev):
            # 调用方要求只扫 sweeps 整圈（边走边找：一个地方扫完一整圈就换地方）
            self.sweeps_done += 1
            if self.sweeps_done >= self.sweeps:
                self._finish("NOT_FOUND", f"Scanned all directions {self.sweeps_done}x, no target")
                return
            self.coverage.reset()
            self.s.sector = 0
        elif self.cfg.keep_searching and (swept or self.s.sector >= 2 * per_rev):
            self.coverage.reset()
            self.s.sector = 0
            self._event("No target in a full sweep, searching again")
        elif swept:
            self._finish("NOT_FOUND", "Scanned all directions, no target")  # 琥珀色，不是警笛
            return
        elif self.s.sector >= per_rev * self.cfg.max_revolutions:
            self._finish("NOT_FOUND", f"No target after {self.cfg.max_revolutions} revolutions")
            return
        self._turn_to_next_sector(now)

    def _turn_to_next_sector(self, now: float) -> None:
        self._recover = False
        self.s.phase = "TURN"
        self.s.message = f"Turning {self.cfg.body_step_deg:.0f} deg to the next sector"
        # 先「扭头」：摄像头转向转动一侧，新方向一进视野就能看到（转身途中发现目标会刹车）
        lead = max(self.cfg.viewpoints, key=lambda v: self._pan(v) * self.cfg.body_step_deg)
        self._move_servo(lead)
        self._start_rotation(now, self.cfg.body_step_deg, self.cal_turn)

    # ---------------- 转身途中刹车 ----------------
    def _turned_at(self, rot: _Rotation, t: float) -> float:
        """t 时刻这次转动已经转了多少度（画面坐标，带正负）。"""
        done = min(abs(rot.deg), (rot.rate or self.turn.rate) * max(0.0, t - rot.t0))
        return math.copysign(done, rot.deg)

    def _turn_interrupted(self, now: float) -> bool:
        """车身大步转向时也看每一帧：新方向上出现目标就立即停车，舵机转过去确认。"""
        rot = self._rot
        frames, self._frames = self._frames, []
        for t, dets, _sig in frames:
            det = self._best(dets)
            if det is None or t < rot.t0:
                continue
            t_cap = t - self.cfg.frame_latency_s  # 这帧实际拍摄的时刻
            bearing = rot.heading0 + self._turned_at(rot, t_cap) + self._rel_of(det)  # 世界方位
            if self.coverage.at(bearing) < self.cfg.interrupt_unseen:
                continue  # 刚看过、判定没有目标的方向：不为它刹车
            self._rot = None
            self.act.stop()
            self.heading = rot.heading0 + self._turned_at(rot, now + self.cfg.stop_latency_s)
            rel = bearing - self.heading  # 刹停后目标相对车头的方位（扣掉延迟期间多转的角度）
            self._event(f"Target spotted while turning, stopped (predicted {rel:+.0f} deg)")
            self.s.vp_order, self.s.vp_idx = self._snake_order(), 0  # 确认失败就从这里接着扫
            self._confirm(now, rel, recenter=True)
            self.s.confirm_hits = 0  # 预测的方位可能有偏差：刹停后的第一帧不做跳变检查
            self._wait(now, self.cfg.body_settle_s)
            self.s.message = f"Spotted something at {rel:+.0f} deg while turning, confirming"
            return True
        return False
