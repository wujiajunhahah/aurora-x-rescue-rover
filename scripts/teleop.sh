#!/usr/bin/env bash
# 遥操作一条命令：遥控 / 检索（找人偶阶段 1·2·3）/ 避障，全在一个网页里（docs/OPERATION.md「遥操作」）。
#   ./scripts/teleop.sh            # 真车：电脑先连 Yahboom_ESP32_WIFI
#   ./scripts/teleop.sh --mock     # 模拟器演练
# 其余参数原样交给控制台（例如 --port 8090、--mute）。Ctrl-C 停车并退出。
# 起之前先查：旧控制台没退（摄像头只给一个连接发画面）、端口被占、真车时 192.168.4.1 走不走 en0、权重在不在。
# 用 caffeinate 包着：控制台跑着时电脑不睡（实测用电池时 Mac 会进维护睡眠，控制台跟着停）。
set -uo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
cd "$ROOT" || exit 1

mock=0 port=8080 prev=""
for a in "$@"; do
  [[ "$a" == "--mock" ]] && mock=1
  [[ "$prev" == "--port" ]] && port="$a"
  prev="$a"
done

problems=0
warn() { echo "  ✗ $*"; problems=$((problems + 1)); }

echo "遥操作 · 出发前检查（$([[ $mock == 1 ]] && echo 模拟器 || echo 真车)）"
if pids=$(pgrep -f -- "-m search_car[.]server" 2>/dev/null); then
  warn "已经有控制台在跑（进程 $(echo $pids | tr '\n' ' ')）：先在那个终端 Ctrl-C，或 kill $(echo $pids | tr '\n' ' ')"
fi
if lsof -nP -iTCP:"$port" -sTCP:LISTEN >/dev/null 2>&1; then
  warn "端口 $port 被占了：换一个，例如 --port 8090"
fi
if [[ $mock == 0 ]]; then
  iface=$(route -n get 192.168.4.1 2>/dev/null | awk '/interface:/ {print $2}')
  if [[ -z "$iface" ]]; then
    warn "找不到去 192.168.4.1 的路由：电脑还没连 Yahboom_ESP32_WIFI"
  elif [[ "$iface" != en* ]]; then
    warn "192.168.4.1 走的是 $iface 不是 en0：电脑离开了小车热点，被代理接管（重新连热点，关掉常用 WiFi 的自动加入）"
  fi
  [[ -f models/mannequin-v6.pt || -f ../models/mannequin-v6.pt ]] \
    || warn "没有人偶权重 models/mannequin-v6.pt：遥控和避障能用，检索（找人偶）用不了"
  pmset -g batt 2>/dev/null | grep -q "Battery Power" \
    && echo "  ! 电脑在用电池：插上电源、别合盖（合盖照样会睡）"
fi
if (( problems > 0 )); then
  echo "有 $problems 项要先处理。确定要硬起，加环境变量 TELEOP_FORCE=1。"
  [[ "${TELEOP_FORCE:-}" == "1" ]] || exit 1
fi
echo "  ✓ 好了。网页：遥控模式按住方向键开车，自动模式里「检索」「避障」；红色急停随时按（键盘空格）。"
echo
exec caffeinate -i ./scripts/run_search.sh "$@"
