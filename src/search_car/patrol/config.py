"""巡检参数（纯数据，不含逻辑）。真车标定值存在 config/patrol.json，由 settings.py 读进来。"""

from __future__ import annotations

import math
from dataclasses import dataclass

SERVO_CENTER = 90


def scan_window(center: int, half: int, lo: int, hi: int) -> tuple[int, int]:
    """扫描范围：舵机中心 ± half，整体挪进舵机限位 [lo, hi]（宽度不变；比限位还宽就取限位）。

    2026-12-02 真车：中心 72、half 55 算出 17°，舵机被限位截成 35°，
    巡检却按 17° 记方位和扫过的方向。
    """
    width = min(2 * half, hi - lo)
    start = min(max(center - half, lo), hi - width)
    return start, start + width


def viewpoints_around(center: int, lo: int = 35, hi: int = 145, step: int = 27) -> tuple[int, ...]:
    """以舵机中心为基准每隔 step 度取一个扫描视点；离限位还差半步以上就把限位也加上。"""
    pts = [center + k * step for k in range(-6, 7) if lo <= center + k * step <= hi]
    if pts[0] - lo > step / 2:
        pts.insert(0, lo)
    if hi - pts[-1] > step / 2:
        pts.append(hi)
    return tuple(pts)


@dataclass
class PatrolConfig:
    # ---- 需要实测标定的量 ----
    hfov_deg: float = 55.0  # 摄像头水平视场角（tools/calibrate_camera.py）
    pan_sign: int = 1  # 舵机角度增大时视线向右为 +1
    servo_center: int = SERVO_CENTER  # 摄像头正对车头时的舵机角度（舵机装配有偏差，按实测设）
    rotate_sign: int = 1  # 「右转」指令让视线在画面里向右转为 +1
    # 发现目标后先小转一下自检转向。转向已经实测标定过（config/patrol.json 有 rotate_sign）就不用：
    # 多一次转动就多一次跟丢的机会（2026-11-26 人偶很近时，自检一转就再也没检到）
    probe_direction: bool = True
    rotate_deg_per_s: float = 200.0  # 原地旋转角速度（默认速度 75/255 下；真车实测约 200）
    frame_latency_s: float = 0.2  # 画面从拍摄到电脑收到的延迟（迟到的旧画面另由 stale_max_s 过滤）
    # ---- 扫描 ----
    viewpoints: tuple[int, ...] = (35, 62, 90, 118, 145)
    # >0：视点数固定，均匀铺在「中心 ± view_half」挪进舵机限位后的范围；0 = 按 view_step
    view_count: int = 0
    view_half: int = 55  # 左右各扫多大（舵机角度，相对中心）
    view_step: int = 27  # 视点间隔（按舵机中心自动排视点）；视场 61°，取 50 = 3 个视点
    servo_settle_s: float = 0.25
    body_settle_s: float = 0.35
    frames_per_view: int | None = None  # None：按 detect_prob 自动算，使漏看概率 < 10%
    view_timeout_s: float = 2.5  # 等不到新帧就放弃这个视点（不计入覆盖）
    body_step_deg: float = 120.0
    drive: bool = True  # False：只转摄像头舵机找，车轮一概不动（桌面实验用）
    max_revolutions: int = 2
    # 只扫一圈就换地方时（start(sweeps>0)，走着找 / 避障找）：在这个地方跟丢几次就算扫完、
    # 换地方；0 = 不限。
    # 跟丢会把这个地方的扫描进度清零：12-02 15:00 真车一直追饮料箱上的字，这个地方永远扫不完
    spot_max_losses: int = 2
    keep_searching: bool = (
        False  # True：扫完一整圈没找到不结束，重置覆盖图接着找（演示用，控制台默认开）
    )
    # ---- 转身途中发现目标就刹车 ----
    turn_interrupt: bool = True
    interrupt_unseen: float = (
        0.3  # 只有落在「还没看过」的方向（覆盖图概率高于它）才刹车，避免被同一处误检反复叫停
    )
    stop_latency_s: float = 0.15  # 停车指令从电脑到车的延迟（预测刹停后目标方位用）
    # ---- 确认 ----
    min_conf: float = 0.45  # 扫描时：置信度至少这么高才算候选
    track_conf: float = 0.25  # 确认/对准/靠近时：已经锁定目标，门槛放低，避免时有时无就跟丢
    confirm_frames: int = 3
    confirm_window: int = 8  # 发现候选后停下来最多看这么多帧，其中 confirm_frames 帧检到就算确认
    confirm_miss_limit: int | None = None  # None：按 detect_prob 自动放宽，检测器越弱允许的漏帧越多
    confirm_max_jump_deg: float = 12.0  # 连续帧之间目标方位跳动超过它就不算同一个目标
    recenter_beyond: float = 0.25  # 候选偏离画面中心超过画面宽度的 25% 时，先转舵机让它居中
    # ---- 覆盖统计 ----
    bins: int = 24  # 每格 15°
    detect_prob: float = 0.7  # 单帧检测率的保守估计（实测后填写，它决定每个视点看几帧）
    fov_use: float = 0.8  # 只把画面中间 80% 计入「已看过」，边缘检测不可靠
    residual_done: float = 0.05
    # ---- 对准 ----
    align_gain: float = 0.8  # 每步只转误差的 80%，避免来回过冲
    # 对准时摄像头继续盯着目标（旧做法舵机先回正：侧面 ±55° 发现的目标出了画面，车身盲转常跟丢）。
    # 车身每转 deg，舵机往回转 align_follow × deg：取 0.5 时，转对了目标偏 0.5 deg，
    # 转反了或转速估错 2 倍目标也只偏 1.5 deg（< 半个视场），下一帧再按实测重新瞄。0 = 旧做法
    align_follow: float = 0.5
    align_deadband_deg: float = 6.0
    align_confirm_frames: int = 2
    # 每步最多转多少：≈ 一个 80 ms 脉冲（真车实测 15~18°），远小于半个视场，转速估错也甩不丢目标
    align_step_deg: float = 15.0
    align_max_steps: int = 12  # 对准最多转几步（90° 约 6 步 + 几次修正）
    lost_s: float = 1.5  # 跟踪中连续这么久没看到目标就判丢失
    # 舵机挪 ≥ 10° 或车身转动之后，画面必须先「变了」才算新鲜，最多等这么久。
    # 真车画面会卡顿后成串到达，迟到的旧画面会被算到新角度上
    # （2026-11-26：舵机 145° 时用了 65° 时的画面，目标方位错了约 80°）
    stale_max_s: float = 1.2
    # ---- 靠近（对准之后；approach=False 时停在 LOCKED） ----
    approach: bool = True
    arrive_cm: int = 40  # 到达距离：固件按超声波判断，对人建议 ≥ 40 cm
    approach_ms: tuple[int, int, int] = (800, 550, 350)  # 尺寸 <far_size、<close_size、其余
    size_metric: str = "w"  # 用框宽（人）还是框高（瓶子这种细长物体）判断远近
    far_size: float = 0.2
    approach_realign_deg: float = 8.0  # 靠近中偏差超过它就先原地修正（麦轮前进会偏航，每步都看）
    approach_max_steps: int = 60
    close_size: float = 0.45  # 尺寸超过它算「很近」（人约 1 m 内）
    # 很近之后新框比上一个框小到这个倍数以下：靠近时车只往前走，目标不会变远，是只框到一部分或误检，
    # 当没看到（接着小步盲走 / 判到达），不按它改迈大步冲上去。真车 115 次运行里贴近后相邻两框
    # 只有一次低于 0.76：2026-11-30 17:54 的 0.53（置信度 0.28）。
    # 0 = 关（会走开的目标用，比如走动的真人）
    close_shrink: float = 0.7
    arrive_box_h: float | None = (
        None  # 设了就加一条视觉到达：框高 ≥ 它就算到了（超声波测不到的细目标）
    )
    arrive_frames: int = 1  # 连续几帧框高都够才算视觉到达（贴近时框会跳，人偶用 2）
    final_steps: int = 0  # 视觉到达后再直走几小步（不再修正方向），想停得更近时用
    # 靠近途中跟丢（车多半已经贴着东西）：先后退这么久再原地转身重扫，给转身留出位置（0 = 不退）
    backoff_ms: int = 0
    approach_blind_steps: int = 6  # 很近时只拍到腿、检测不到，最多再盲走几步（固件闸门兜底）
    # 「没走动」判定：前进前后画面签名的差异小于 max(stall_floor, stall_noise_k × 静止时的噪声)，
    # 且检测框没有变大（stall_growth），就认为车被固件闸门停住了
    stall_floor: float = 0.003
    stall_noise_k: float = 4.0
    stall_growth: float = 0.03
    stall_confirm: int = 2
    # 靠近时被拦住、人偶的框还没到 close_size：是障碍物挡着，麦轮横移绕开（D-053）。
    # 每次横移 detour_ms（横移比前进慢：800 ms 约 10 cm，车宽约 19 cm），
    # 最多 approach_detours 次
    approach_detours: int = 2
    detour_ms: int = 800
    # ---- 脉冲 ----
    min_pulse_ms: int = 60
    max_pulse_ms: int = 800
    pulse_gap_s: float = 0.06

    def view_frames(self) -> int:
        if self.frames_per_view:
            return self.frames_per_view
        # 帧数按「漏看 < 10%」算；residual_done ≥ 0.1 时一整圈就能判扫完（人偶这样设，targets.json）
        b = min(max(self.detect_prob, 0.05), 0.95)
        return max(2, math.ceil(math.log(0.1) / math.log(1 - b)))

    def miss_limit(self) -> int:
        """确认阶段最多容忍几帧没检到：至少给满 confirm_window，检测器弱时再放宽。"""
        if self.confirm_miss_limit:
            return self.confirm_miss_limit
        b = min(max(self.detect_prob, 0.05), 0.95)
        by_rate = max(2, round(self.confirm_frames * (1 - b) / b) + 1)
        return max(by_rate, self.confirm_window - self.confirm_frames)
