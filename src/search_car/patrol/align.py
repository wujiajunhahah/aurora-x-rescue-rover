"""发现目标之后：转向自检（PROBE）和闭环对准（ALIGN，D-020）。

混入 Patrol 使用：依赖 core.Patrol 的状态（s、cfg、turn、rot_sign、target_rel）
和动作原语（_move_servo、_wait、_start_rotation、_missed、_lost、_finish、_event、_aligned）。
"""

from __future__ import annotations

import math

from ..detection import Detection


class AlignPhase:
    def _deadband(self) -> float:
        """对准的允许误差：车身最小一步转多少，误差就不必比它的六成更小（否则只会来回过冲）。"""
        step = 0.6 * self.turn.deg(self.cfg.min_pulse_ms)
        return min(max(self.cfg.align_deadband_deg, step), 2 * self.cfg.align_deadband_deg)

    # ---------------- 发现、自检与对准 ----------------
    def _found(self, now: float, rel: float) -> None:
        self.target_rel = rel
        self._event(f"Target confirmed at {rel:+.0f} deg")
        self.act.signal("found")
        if self.cfg.drive and self.cfg.probe_direction and not self._dir_known:
            # 转向自检：舵机不动，车身朝目标小转一下。转对了，目标在画面里应向反方向移动；
            # 移动量 / 指令转角 = 实际转速倍率
            self.s.phase = "PROBE"
            self._probe_cx = self.last_det.cx if self.last_det else 0.5
            # 只转最短的一个脉冲：车比标定快很多时，固定转角会把目标直接转出画面
            self._probe_turn = math.copysign(self.turn.deg(self.cfg.min_pulse_ms), rel or 1.0)
            self.s.message = "Target found, checking turn direction"
            self._start_rotation(now, self._probe_turn)
            self._probe_ms = self._last_turn_ms
            return
        self._begin_align(now, rel)

    def _on_probe_frame(self, now: float, det: Detection | None, sig) -> None:
        if self._missed(now, det, "Target lost while checking turn direction"):
            return
        moved = (det.cx - self._probe_cx) * self.cfg.hfov_deg
        if abs(moved) >= 3:
            # 转速：只信合理的读数。比预测慢一半以上多半是测错了（真车用了旧画面，读出 x0.47）；
            # 快很多是可能的（真车实测比默认快约 3 倍，D-018）
            ratio = abs(moved) / max(self.turn.deg(self._probe_ms), 1.0)
            if 0.5 <= ratio <= 6.0:
                self.turn.observe(self._probe_ms, abs(moved))
            if (moved > 0) == (self._probe_turn > 0):
                self.rot_sign = -self.rot_sign
                self.heading -= 2 * self._probe_turn
                self._event(
                    f"Turn direction was reversed (target moved {moved:+.0f} deg), corrected"
                )
            else:
                self._event(f"Turn direction OK (target moved {moved:+.0f} deg)")
        else:
            self._event(f"Turn direction OK (target moved {moved:+.0f} deg)")
        if self.rate_scale != 1.0:
            self._event(f"Turn rate x{self.rate_scale:.2f} vs calibration")
        self._dir_known = True
        self._begin_align(now, self._rel_of(det))

    def _begin_align(self, now: float, rel: float) -> None:
        """对准（同厂商颜色/人脸跟随的思路：摄像头固定朝前，车身按画面偏移转，直到目标在中央）。

        舵机先回正，此后画面中心 = 车头。车身每次最多转 align_step_deg（不到半个视场），
        转完看一眼再决定下一步：转速估得再不准，目标也不会一步被甩出画面。
        """
        self.target_rel = rel
        if not self.cfg.drive:  # 只扫不走：舵机对准目标就结束，不转车身
            self._move_servo(self._servo_for(rel))
            self._finish("LOCKED", f"Target at {rel:+.0f} deg, camera pointed at it", None)
            return
        self.s.phase, self.s.align_steps, self.s.align_ok = "ALIGN", 0, 0
        follow = self.cfg.align_follow > 0
        self._move_servo(self._servo_for(rel) if follow else self.cfg.servo_center)
        self._align_turn = None
        if abs(rel) <= self._deadband():
            self.s.message = f"Target at {rel:+.0f} deg, already facing it"
            self._wait(now, self.cfg.servo_settle_s)
            return
        self._align_step(now, rel, measured=True)

    def _align_step(self, now: float, e: float, measured: bool) -> None:
        """朝目标转一步：误差的 align_gain 倍，最多 align_step_deg。measured：e 是这一帧实测的。"""
        step = self.cfg.align_step_deg
        deg = max(-step, min(step, self.cfg.align_gain * e))
        self.s.align_steps += 1
        where = f"Target at {e:+.0f} deg" if measured else f"Out of view, expected at {e:+.0f} deg"
        self.s.message = f"{where}, turning {deg:+.0f} (step {self.s.align_steps})"
        if self.cfg.align_follow > 0:  # 车身转 deg，舵机往回转一部分：目标留在画面里
            self._move_servo(self._servo_for(e - self.cfg.align_follow * deg))
        self._start_rotation(now, deg)
        self._align_turn = (e, self._last_turn_ms) if measured else None
        self._gate = max(self.cfg.confirm_max_jump_deg, 0.6 * abs(deg))

    def _on_align_frame(self, now: float, det: Detection | None, sig) -> None:
        expect = self.target_rel or 0.0
        out_of_view = abs(expect - self._pan(self.s.servo)) > 0.4 * self.cfg.hfov_deg
        if det is not None and abs(self._rel_of(det) - expect) > self._gate:
            if out_of_view and det.conf >= self.cfg.min_conf:
                # 以为目标还在画面外，画面里却有一个很确定的目标：
                # 预计方位错了（比如用了旧画面），以画面为准
                self._event(
                    f"Target is at {self._rel_of(det):+.0f} deg, not {expect:+.0f} as expected"
                )
            else:
                det = None  # 离预计方位太远：多半是误检
        if det is None:
            self.s.align_ok = 0  # 「稳住」要连续几帧都看到，零星误检凑不出来
            aim = self._servo_for(expect)
            if out_of_view and self.cfg.align_follow > 0 and aim != self.s.servo:
                # 预计方位在画面外、但舵机够得着：先转摄像头去看，不转车身
                # （最小一个转动脉冲可能就有 30° 多，车身去「找」会来回甩）
                self._move_servo(aim)
                self._wait(now, self.cfg.servo_settle_s)
                self.s.message = f"Out of view, looking at {expect:+.0f} deg"
                return
            if out_of_view and self.s.align_steps < self.cfg.align_max_steps:
                self._align_step(now, expect, measured=False)  # 目标预计还在画面外：接着朝它转
            else:
                self._missed(now, det, "Target lost while aligning")
            return
        self.s.last_seen, self._gate = now, self.cfg.confirm_max_jump_deg
        e = self._rel_of(det)  # 目标相对车头的方位（舵机不在中心也对：已加上舵机的方位）
        self.target_rel = e
        self._learn_turn_rate(e)
        if abs(e) <= self._deadband():
            self.s.align_ok += 1
            # 已经很近：检测时有时无，凑不齐连续几帧；框这么大又在中央，不会是误检，一帧就够
            close = self._size(det) >= self.cfg.close_size
            ok, need = self.s.align_ok, 1 if close else self.cfg.align_confirm_frames
            self.s.message = f"Facing the target ({e:+.0f} deg), holding {ok}/{need}"
            if ok >= need:
                self._aligned(now, f"Facing the target ({e:+.0f} deg)")
            return
        self.s.align_ok = 0
        if self.s.align_steps >= self.cfg.align_max_steps:
            if abs(e) <= 2.5 * self._deadband():
                self._aligned(now, f"Roughly facing the target ({e:+.0f} deg)")
            else:
                self._lost(now, "Could not center the target")
            return
        self._align_step(now, e, measured=True)

    def _learn_turn_rate(self, e: float) -> None:
        """转动后的第一帧：目标方位变了多少 = 车身实际转了多少，喂给转动模型（每转一次学一次）。

        麦轮起转和惯性滑行让转角和脉冲时长不成比例，只靠开头一次自检不够。
        """
        if self._align_turn is None:
            return
        e0, ms = self._align_turn
        self._align_turn = None
        turned = e0 - e
        if abs(turned) < 1.0 or turned * e0 < 0:
            return  # 几乎没动或往反方向动：交给丢失处理，别把模型带偏
        if not 0.5 <= abs(turned) / max(self.turn.deg(ms), 1.0) <= 2.0:
            return  # 和预测差太多：多半测错了（认错目标），宁缺毋滥
        before = (self.turn.rate, self.turn.coast)
        self.turn.observe(ms, abs(turned))
        if abs(self.turn.rate / before[0] - 1) > 0.15 or abs(self.turn.coast - before[1]) > 3:
            self._event(
                f"Turn model {self.turn.rate:.0f} deg/s + {self.turn.coast:.0f} deg coast "
                f"(x{self.rate_scale:.2f} vs calibration)"
            )
