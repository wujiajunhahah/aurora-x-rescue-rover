#!/usr/bin/env bash
# 发布「项目全过程」页到 Vercel：和 3D 演示同一个站点（search-car-demo），页面在 /history/。
#   ./tools/publish_history.sh
# 视频不入 Git（AGENTS.md），发布时从 captures/recordings/mp4/ 拷进站点，只拷页面里用到的。
set -euo pipefail
ROOT="$(cd "$(dirname "$0")/.." && pwd)"
OUT="$(mktemp -d)/search-car-demo"
mkdir -p "$OUT/assets" "$OUT/history/videos"

cp -R "$ROOT/docs/viewer/." "$OUT/"            # 原有的 3D 演示，必须一起发布，否则会被覆盖掉
rm -f "$OUT/README.md"
cp "$ROOT"/docs/assets/*.jpg "$ROOT"/docs/assets/*.png "$OUT/assets/"
cp -R "$ROOT/docs/history/." "$OUT/history/"

missing=0
while read -r v; do
  if [ -f "$ROOT/captures/recordings/mp4/$v" ]; then
    cp "$ROOT/captures/recordings/mp4/$v" "$OUT/history/videos/"
  else
    echo "缺视频：captures/recordings/mp4/$v" >&2
    missing=1
  fi
done < <(grep -o 'video: "[^"]*"' "$ROOT/docs/history/index.html" | sed 's/^video: "//; s/"$//' | sort -u)
[ "$missing" = 0 ] || echo "（缺的视频在线上会显示封面但放不了）" >&2

PAGE="$OUT/history/index.html"
grep -q 'const VIDEO = "../../captures/recordings/mp4/";' "$PAGE" || { echo "页面里找不到 VIDEO 路径常量" >&2; exit 1; }
sed -i '' 's#const VIDEO = "../../captures/recordings/mp4/";#const VIDEO = "videos/";#' "$PAGE"

echo "站点内容：$OUT（$(du -sh "$OUT" | cut -f1)）"
cd "$OUT"
vercel deploy --prod --yes --name search-car-demo
echo "页面：https://search-car-demo.vercel.app/history/"
