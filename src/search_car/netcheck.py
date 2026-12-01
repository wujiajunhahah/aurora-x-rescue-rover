"""发往小车的流量走哪块网卡：代理软件的 TUN（utun*）会截获它，指令延迟、停车晚到几秒。"""

from __future__ import annotations

import subprocess


def route_interface(ip: str) -> str:
    """macOS ``route get``：发往 ip 的网卡名（查不到返回空串）。"""
    try:
        out = subprocess.run(
            ["route", "-n", "get", ip], capture_output=True, text=True, timeout=2
        ).stdout
    except (OSError, subprocess.SubprocessError):
        return ""
    return next((ln.split(":", 1)[1].strip() for ln in out.splitlines() if "interface:" in ln), "")


def route_warning(ip: str) -> str:
    """走了代理 TUN 就返回一句警告（控制台据此拒绝开始巡检），否则空串。"""
    iface = route_interface(ip)
    if iface.startswith("utun"):
        return (
            f"Traffic to the car goes through {iface} (proxy TUN): the Mac probably left "
            "Yahboom_ESP32_WIFI. Reconnect to it (turn off auto-join for other WiFi); "
            "quit FlClash/VPN only if it still happens."
        )
    return ""
