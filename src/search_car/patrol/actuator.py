"""巡检对硬件的唯一依赖：执行器接口。真车是 app.ControllerActuator，测试里是模拟器。"""

from __future__ import annotations

from typing import Protocol


class Actuator(Protocol):
    def set_servo(self, angle: int) -> None: ...

    def rotate(self, direction: int, ms: int) -> bool:
        """原地转动 ms 毫秒；direction=+1 右转，-1 左转。返回 False 表示被急停拦下。"""
        ...

    def stop(self) -> None: ...

    # 可选：busy() 返回上一个动作是否还在执行（真车上脉冲要走 WiFi，实际开始和结束都比调用晚）。
    # 实现了它，分段转动就等上一段真正做完再发下一段，不会重叠吃掉转角。

    def forward(self, ms: int) -> bool:
        """前进 ms 毫秒；返回 False 表示被急停拦下。"""
        ...

    # 可选：backward(ms) 后退 ms 毫秒（返回 False = 被急停拦下）。没实现就不做「跟丢先后退」。
    # 可选：strafe(direction, ms) 麦轮横移（+1 右 / -1 左）。
    # 没实现就不做「靠近时绕障碍物」（D-053）。

    def signal(self, pattern: str) -> None:
        """板载声光：off / search / found / approach / arrived / stopped。"""
        ...

    def arm_arrival(self, cm: int) -> None:
        """开启（cm>0）或关闭（0）固件的到达闸门。"""
        ...
