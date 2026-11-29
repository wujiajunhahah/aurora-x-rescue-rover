"""有障碍物场地的导航（docs/NAVIGATION_PLAN.md）。纯 Python，不碰网络和硬件。

模块之间只通过 ``types.py`` 的数据结构（``FreeSpace``、``Pose``、``Seen``）交换。

现行 · 方案 D（扫地机式避障巡航 + 胶带虚拟墙，§12、D-032）——反应在固件里，这里只是模拟：
- ``cruise``  固件 v3 巡航逻辑的模拟复刻（评估用时、碰撞、出界）
- ``sim``     办公室模拟器（障碍物、超声波、检测、运动误差）
- ``area``    搜索范围（3 m × 3 m）

搁置 · 站点式导航（D-026~D-031，代码和测试保留，方案 D 跑通后可能回来补细桌腿）：
- 感知 ``depth``（单目深度）→ 局部避障 ``local`` / 限速 ``speed`` → 位姿推算 ``odometry``
  → 短期记忆 ``memory`` → 覆盖网格 ``grid`` → 选下一站 ``station`` → 任务编排 ``mission``
- ``console_robot``：把 ``mission.Robot`` 接到网页控制台（真车）
"""
