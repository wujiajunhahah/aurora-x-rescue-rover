"""靠近与到达（D-025）：分段前进、偏航修正；固件闸门停车后画面不再变化 → ARRIVED。

很近之后突然变小的框不当真（D-042）：车只往前走，目标不会变远。

混入 Patrol 使用：依赖 core.Patrol 的状态（s、cfg、turn、last_size、noise、_sig_last）
和动作原语（_arm、_step_rotation、_start_rotation、_gone、_lost、_finish、_event）。
"""

from __future__ import annotations

import statistics

from ..detection import Detection
from .signature import sig_diff
from .state import _Rotation


class ApproachPhase:
    # ---------------- 靠近与到达 ----------------
    def _aligned(self, now: float, msg: str) -> None:
        if not self.cfg.approach:
            self._finish("LOCKED", msg, signal=None)
            return
        self._event(msg)
        self.s.phase, self.s.approach_steps, self.s.stall, self.s.blind = "APPROACH", 0, 0, 0
        self.s.full, self.s.final_left, self._recent_e = 0, -1, []
        self.s.detours = 0
        self._move_servo(self.cfg.servo_center)  # 靠近按画面中心 = 车头算偏差（对准时舵机可能偏）
        self._arm(self.cfg.arrive_cm)
        self.act.signal("approach")
        # 靠框高判到达的目标（细腿人偶：超声波看不到，大步冲上去没有闸门兜底）：第一步按对准时
        # 最后一帧的框选步长。原来按 last_size（这时还是 0），第一步总是 600 ms 大步——12-02 真车
        # 框高 0.88 时一步冲到占满画面再撞上人偶，0.98 时一步冲过去跟丢。超声波看得见的目标照旧：
        # 闸门会停住大步（仿真 150 次都靠闸门停车）。只用来选步长、不写进 last_size：
        # last_size 还管「靠近时看不见了算太近还是跟丢」，要靠近时亲眼见过才算
        det, size = self.last_det, None
        if det is not None and self.cfg.arrive_box_h:
            if det.h >= self.cfg.arrive_box_h:
                # 对准时就已经占满画面（对准要连着看到好几帧）：车就在跟前，直接走最后几小步
                self._event(f"Target fills {det.h:.0%} of the frame")
                self.s.final_left = self.cfg.final_steps
                self._final_step(now)
                return
            size = self._size(det)
        self._forward(now, size)

    def _forward(self, now: float, size: float | None = None) -> None:
        far, mid, near = self.cfg.approach_ms
        size, close = self.last_size if size is None else size, self.cfg.close_size
        ms = far if size < self.cfg.far_size else mid if size < close else near
        self.s.approach_steps += 1
        self.s.message = f"Approaching, step {self.s.approach_steps} ({ms} ms)"
        self._sig_ref, self.s.stall_check, self._win_sig = self._sig_last, True, None
        self._rot = _Rotation(1, [ms], next_at=now, kind="forward")
        self._step_rotation(now)

    def _on_approach_frame(self, now: float, det: Detection | None, sig) -> None:
        if det is not None and self._shrank_up_close(det):
            det = None  # 当没看到：下面按「很近、检测不到」小步盲走或判到达
        if self.s.stall_check:  # 前进脉冲之后的第一帧：车有没有动？
            self.s.stall_check = False
            if sig is not None and self._sig_ref is not None:
                thr = max(self.cfg.stall_floor, self.cfg.stall_noise_k * (self.noise or 0.0))
                grew = (
                    det is not None
                    and self.last_size > 0
                    and self._size(det) > self.last_size * (1 + self.cfg.stall_growth)
                )
                diff = sig_diff(sig, self._sig_ref)
                moved = grew or diff >= thr
                self.s.stall = 0 if moved else self.s.stall + 1
                if not moved:
                    self._event(f"No movement after forward step (diff {diff:.4f} < {thr:.4f})")
                # 已经很近、在盲走（只拍到腿）：一次没走动就是固件闸门在设定距离停住了
                need = 1 if self.s.blind else self.cfg.stall_confirm
                if self.s.stall >= need and self._blocked_far_away():
                    self._detour(now)  # 人偶还远就被拦住：前面是障碍物，横着绕开（D-053）
                    return
                if self.s.stall >= need:
                    msg = "Arrived: stopped at the set distance"
                    self._finish("ARRIVED", msg, signal="arrived")
                    return
        if self.s.approach_steps >= self.cfg.approach_max_steps:
            self._finish("ABORTED", "Approach took too many steps")
            return
        if self.s.final_left >= 0:  # 已视觉到达：直走最后几小步就停，不再看框（贴近时框会乱跳）
            self._final_step(now)
            return
        if det is None:
            if self.last_size >= self.cfg.close_size:
                if self.s.blind < self.cfg.approach_blind_steps:
                    self.s.blind += 1
                    self._forward(now)  # 太近只拍到腿：慢慢再走，固件闸门会在设定距离停住
                    self.s.message = "Very close, creeping forward"
                    return
                # 框已经大到 close_size 又盲走完了：车就在目标跟前，只是近得看不见了。
                # 判丢失会回头重扫（2026-11-30 17:52：已经到了却又去找）；这是到达，不是丢失
                self.act.stop()
                msg = "Arrived: too close to see, crept the last steps"
                self._finish("ARRIVED", msg, "arrived")
            elif self._gone(now):
                self._approach_lost(now, "Target lost while approaching")
            return
        self.s.blind, self.s.last_seen = 0, now
        self.last_size = self._size(det)
        e = self._offset(det)
        self.target_rel = e
        full = bool(self.cfg.arrive_box_h) and det.h >= self.cfg.arrive_box_h
        self.s.full = self.s.full + 1 if full else 0
        if self.s.full >= self.cfg.arrive_frames:  # 视觉到达：超声波可能测不到细目标，靠框高判断
            self._event(f"Target fills {det.h:.0%} of the frame")
            self.s.final_left = self.cfg.final_steps
            self._final_step(now)
            return
        limit = max(self.cfg.approach_realign_deg, 0.8 * self.turn.deg(self.cfg.min_pulse_ms))
        self._recent_e = (self._recent_e + [e])[-3:]
        if self.last_size >= self.cfg.close_size:
            # 很近时框忽宽忽窄、中心乱跳（真车单帧 ±10~23°），按单帧修正只会来回扭：
            # 用最近 3 帧的中位数，门槛放宽一半；真偏了照样修，免得斜着蹭过去超声波测不到
            e = statistics.median(self._recent_e)
            limit *= 1.5
        if abs(e) > limit:
            self.s.message = f"Drifted {e:+.0f} deg, correcting before moving on"
            turn = self.cfg.align_gain * e
            self._recent_e = [x - turn for x in self._recent_e]  # 车头转过去了，记下的偏差跟着变
            self._start_rotation(now, turn)
        else:
            self._forward(now)

    def _blocked_far_away(self) -> bool:
        """被固件闸门 / 东西拦住时，人偶的框还没到 close_size：
        拦住车的不是人偶，是挡在中间的障碍物。

        只对靠框高判到达的目标（arrive_box_h，细腿人偶这类超声波看不到的）：
        人偶真到了 10 cm，框早过了 close_size。超声波看得见的目标（人、瓶子）
        正常到达就是闸门在 40 cm 停住，那时框本来就小。
        """
        return (
            bool(self.cfg.arrive_box_h)
            and 0 < self.last_size < self.cfg.close_size
            and not self.s.blind
        )

    def _detour(self, now: float) -> None:
        """麦轮横移绕开障碍物：往人偶所在的一侧平移 detour_ms，再接着靠近
        （偏了由靠近的方向修正接手）；绕 approach_detours 次还过不去就算跟丢。
        没有横移能力的执行器（测试替身）照旧判到达。
        """
        strafe = getattr(self.act, "strafe", None)
        if strafe is None:
            self._finish("ARRIVED", "Arrived: stopped at the set distance", signal="arrived")
            return
        self.s.stall = 0
        self.s.detours += 1
        if self.s.detours > self.cfg.approach_detours:
            self._approach_lost(now, "Blocked by an obstacle, could not get around it")
            return
        side = 1 if (self.target_rel or 0.0) >= 0 else -1
        self._event(
            f"Blocked with the target still far (box {self.last_size:.0%}): "
            f"sidestepping {'right' if side > 0 else 'left'} "
            f"({self.s.detours}/{self.cfg.approach_detours})"
        )
        self.s.message = "Obstacle in the way, sidestepping"
        strafe(side, self.cfg.detour_ms)
        self._wait(now, self.cfg.detour_ms / 1000 + self.cfg.body_settle_s)

    def _shrank_up_close(self, det: Detection) -> bool:
        """已经很近，框却突然缩到上一个框的 close_shrink 倍以下：只框到一部分或误检。

        按它的大小会改迈大步冲上去：2026-11-30 17:54 框高 1.00 之后来了一个置信度 0.28、
        框高 0.53 的框，车改走 600 ms 冲到人偶腿上，判成跟丢。
        """
        k, last = self.cfg.close_shrink, self.last_size
        if not k or last < self.cfg.close_size or self._size(det) >= k * last:
            return False
        r = self._size(det) / last
        self._event(f"Ignored a box at {r:.0%} of the last size: up close the target cannot shrink")
        return True

    def _final_step(self, now: float) -> None:
        if self.s.final_left <= 0:
            self.act.stop()
            self._finish("ARRIVED", "Arrived: target fills the frame", "arrived")
            return
        self.s.final_left -= 1
        self._forward(now, max(self.last_size, self.cfg.close_size))  # 最后几步永远走小步
        self.s.message = f"Almost there, {self.s.final_left + 1} short step(s) to go"

    def _approach_lost(self, now: float, why: str) -> None:
        self._arm(0)
        self.act.signal("search")
        self._lost(now, why)
        back = getattr(self.act, "backward", None)
        if self.cfg.backoff_ms and back is not None and back(self.cfg.backoff_ms):
            self._event(f"Backed off {self.cfg.backoff_ms} ms to make room for turning")
            self._wait(now, self.cfg.backoff_ms / 1000 + self.cfg.body_settle_s)
