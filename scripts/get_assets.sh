#!/usr/bin/env bash
# 从 GitHub Release 下载权重、数据集、真车录像和日志，核对 sha256 后放到代码默认读取的位置。
#   ./scripts/get_assets.sh            # 只下权重（约 27 MB），跑模拟器和真车都够用
#   ./scripts/get_assets.sh data       # 训练数据集（v6 合并集 + 振轩的第三轮数据集，含 86 张留出测试图）
#   ./scripts/get_assets.sh recordings # 真车录像（mp4 预览 + 原始 avi 与每帧时间 .times）
#   ./scripts/get_assets.sh logs       # 真车运行记录、实验总表、复盘结果
#   ./scripts/get_assets.sh all
# 清单和每个文件的用途见 docs/ASSETS.md。不需要登录 GitHub。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
TAG="${ASSETS_TAG:-v1.0.0}"
BASE="https://github.com/wujiajunhahah/aurora-x-rescue-rover/releases/download/$TAG"
DL="$ROOT/.assets-cache"
mkdir -p "$DL"

fetch() {   # 下载一个文件到缓存并核对
  local f="$1"
  if [ ! -f "$DL/$f" ]; then
    echo "下载 $f"
    curl -fL# --retry 3 -o "$DL/$f.part" "$BASE/$f" && mv "$DL/$f.part" "$DL/$f"
  fi
  (cd "$DL" && grep " $f\$" SHA256SUMS | shasum -a 256 -c -)
}

curl -fsL --retry 3 -o "$DL/SHA256SUMS" "$BASE/SHA256SUMS"

weights() {
  mkdir -p "$ROOT/models"
  for f in mannequin-v6.pt mannequin-v5.pt mannequin-v4.pt mannequin-v3.pt mannequin-cv-v4.pt; do
    fetch "$f"; cp "$DL/$f" "$ROOT/models/$f"
  done
  echo "权重已放到 models/（演示默认用 mannequin-v6，见 config/targets.json）"
}
data() {
  mkdir -p "$ROOT/datasets"
  fetch dataset-mannequin-v6.zip
  rm -rf "$ROOT/datasets/mannequin-v6" "$ROOT/datasets/dataset-mannequin-v6"
  unzip -q "$DL/dataset-mannequin-v6.zip" -d "$ROOT/datasets"
  mv "$ROOT/datasets/dataset-mannequin-v6" "$ROOT/datasets/mannequin-v6"
  fetch dataset-mannequin-v3-zhenxuan.zip
  unzip -q -o "$DL/dataset-mannequin-v3-zhenxuan.zip" -d "$ROOT/datasets/mannequin-v3-zhenxuan"
  echo "数据集已解压到 datasets/mannequin-v6 和 datasets/mannequin-v3-zhenxuan"
}
recordings() {
  mkdir -p "$ROOT/captures/recordings"
  fetch recordings-mp4.zip;     unzip -q -o "$DL/recordings-mp4.zip" -d "$ROOT/captures/recordings"
  fetch recordings-raw-avi.zip; unzip -q -o "$DL/recordings-raw-avi.zip" -d "$ROOT/captures/recordings"
  echo "录像已解压到 captures/recordings/（mp4/ 是压缩预览）"
}
logs() {
  mkdir -p "$ROOT/captures"
  fetch real-car-logs.zip; unzip -q -o "$DL/real-car-logs.zip" -d "$ROOT/captures"
  echo "运行记录在 captures/runs/，实验总表 captures/experiments/LOG.md，复盘 captures/replays/"
}

case "${1:-weights}" in
  weights) weights ;;
  data) data ;;
  recordings) recordings ;;
  logs) logs ;;
  all) weights; data; recordings; logs ;;
  *) echo "用法：$0 [weights|data|recordings|logs|all]" >&2; exit 2 ;;
esac
