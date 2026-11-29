"""巡检扫描：停-看-动，保证覆盖不漏，确认目标后把车头对准目标。

设计要点（来源见 docs/PATROL.md）：
- 小车没有编码器和 IMU，车身转角按「转速 × 时长」推算（turnmodel.py），不准；舵机角度是准的。
  所以「看哪里」主要靠舵机扫视，车身只做大步旋转；覆盖图（coverage.py）按推算朝向记。
  转速在自检和对准时按画面实测修正（视觉罗盘在真车上对不上，2026-11-29 删除，见 D-033）。
- 只用动作结束、画面稳定之后才到达的帧做判断（运动中的帧只当线索，不用来排除方向）。
- 单帧命中不算数：同一位置连续若干帧都看到才确认，防止误检把车引走。
- 对准时故意欠补偿（增益 < 1），转完再看、再小步修正，转角误差被视觉反馈消掉。
- 靠近时由固件判断「到了」：电脑开启到达闸门，固件前进时超声波到设定距离就停车并播放到达灯语；
  电脑看到连续两个前进脉冲前后画面几乎不变，就知道车已被闸门停住，进入 ARRIVED。

坐标约定：角度单位为度，向右为正。
- 视线相对车头：pan = pan_sign * (舵机角度 - 90)
- 目标相对视线：(cx - 0.5) * hfov，cx 为检测框中心的归一化横坐标（0 左，1 右）
- heading：车身朝向估计（按转动模型累加），用于覆盖统计和转身刹车
"""

from ..coverage import wrap
from ..detection import Detection
from .actuator import Actuator
from .config import SERVO_CENTER, PatrolConfig, viewpoints_around
from .core import Patrol
from .signature import sig_diff, view_change

__all__ = [
    "SERVO_CENTER",
    "Actuator",
    "Detection",
    "Patrol",
    "PatrolConfig",
    "sig_diff",
    "view_change",
    "viewpoints_around",
    "wrap",
]
