"""有障碍物场地的巡航（docs/NAVIGATION_PLAN.md）。

各模块只通过 ``types.py`` 里的数据结构交换，不碰网络和硬件：
可走区域（感知给出）→ 局部避障 ``local`` / 限速 ``speed`` → 位姿推算 ``odometry`` →
覆盖网格 ``grid`` → 选下一站 ``station`` → 任务编排 ``mission``
（通过 ``Robot`` 接口驱动车或模拟器）。
"""
