"""离线会话的步骤目录和常量（各步骤模块、报告、主程序共用）。"""

# ruff: noqa: E501  中文长句不拆行，读起来更清楚
from __future__ import annotations

from search_car.nav.speed import SpeedConfig

STEPS = (
    ("env", "环境与离线检查", "车不动"),
    ("firmware", "烧录固件 v3 + 红外对比度", "车不动"),
    ("lifted", "架空试巡航", "车轮架空"),
    ("avoid", "超声波避障（方案 D）", "会动"),
    ("tape", "虚拟墙（方案 D）", "会动"),
    ("search", "3×3 m 找人偶（方案 D）", "会动"),
    ("depth", "深度测距（阶段 2）", "车不动"),
    ("capture", "原地 360° 素材（阶段 2）", "只原地转"),
    ("motion", "转动 / 前进曲线（阶段 1）", "会动"),
    ("brake", "急停停车距离（阶段 1）", "会动"),
    ("straight", "直走偏航（阶段 1）", "会动"),
    ("walk", "避障走 2 m（阶段 3）", "会动"),
    ("station", "站点巡航 3 min（阶段 4，搁置）", "会动"),
    ("mission", "3×3 m 找人偶（阶段 5）", "会动"),
    ("patrol", "基线：旧巡检找人偶", "会动"),
    ("demo", "演示：巡航避障 + 找人偶（轮数不限）", "会动"),
)
TITLES = {k: t for k, t, _ in STEPS}
TARGET = "mannequin-cv"

DEFAULT_STEPS = "env,firmware,lifted,avoid,tape,search,patrol"

DEPTH_STEPS = {"depth", "walk", "station", "mission"}  # 要深度模型的旧步骤

CRUISE_SPEED = 75

WALL_DELTA_DEFAULT = 150  # 没测红外对比度时的虚拟墙灵敏度

LEG_TURN_DEG = 135  # 一段直线走完：掉头再偏 45°，左右交替，像扇子一样来回扫
FORWARD_MPS = 0.17  # 巡航速度 75 约 0.17 m/s（nav/speed.py 粗测），用来把「走几米」换成秒

FROZEN_S = 1.5  # 画面这么久不动 = 卡住，让固件避障（模拟器 20/20 用的就是 1.5 s）

PULSE_MS = 1000  # 控制台单个脉冲上限（link.MAX_PULSE_MS）

FIRMWARE_STOP_CM = 15  # 控制台连上时给固件设的超声波急停距离（$U15#）

SPEED_M_S = 75 * SpeedConfig().m_per_s_per_unit  # 控制台脉冲速度 75（粗测 0.17 m/s）
