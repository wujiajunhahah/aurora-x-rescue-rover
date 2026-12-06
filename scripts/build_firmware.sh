#!/usr/bin/env bash
# 编译（默认）或上传 Uno 固件。固定使用仓库内 arduino-libs/ 的库版本。
#   ./scripts/build_firmware.sh
#   PORT=/dev/cu.wchusbserial140 ./scripts/build_firmware.sh --upload
# arduino-cli 启动约 100 秒，属正常。
set -euo pipefail
ROOT="$(cd "$(dirname "${BASH_SOURCE[0]}")/.." && pwd)"
SKETCH="$ROOT/firmware/car_wifi_control"
BUILD="${TMPDIR:-/tmp}/search_car_firmware_build"

# 不扫 ~/Documents/Arduino/libraries：Documents 开了 iCloud 时那里的文件可能只是占位，
# 连着小车热点（没外网）下不下来，arduino-cli 会一直卡在读它（12-06 卡了 8 分钟）。固件只用 arduino-libs/。
export ARDUINO_DIRECTORIES_USER="${ARDUINO_DIRECTORIES_USER:-$BUILD/user}"
mkdir -p "$ARDUINO_DIRECTORIES_USER"

args=(compile -b arduino:avr:uno --build-path "$BUILD")
for lib in "$ROOT"/arduino-libs/*/; do
  args+=(--library "${lib%/}")
done

if [[ "${1:-}" == "--upload" ]]; then
  : "${PORT:?请设置 PORT，例如 PORT=/dev/cu.wchusbserial140}"
  echo "即将向 $PORT 上传固件，会改写小车程序。"
  echo "必须先拔掉 WiFi 摄像头的串口线，否则上传会失败。"
  # 故意要求人在终端手动确认；没有终端（例如被代理直接调用）时这里会失败退出
  read -r -p "已拔线并确认继续？输入 yes：" answer </dev/tty
  [[ "$answer" == "yes" ]] || { echo "已取消"; exit 1; }
  args+=(-u -p "$PORT")
fi

arduino-cli "${args[@]}" "$SKETCH"
