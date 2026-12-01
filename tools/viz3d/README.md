# 避障巡航 · 3D 仿真回放（three.js）

回放办公室模拟器里的避障巡航（`src/search_car/nav/cruise.py`），对比方案 A/B/C/D（2026-11-29）。

> 现在 find.py stage 3 走的那一段就是方案 D。**find.py 三个阶段的完整运行**（扫描、换地方、对准、靠近）回放在
> `docs/viewer/demo.html`，数据由 `tools/export_demo.py` 用控制台模拟器真跑导出（D-043）。

```bash
../.venv/bin/python tools/export_replay.py            # 布局 0~19 × 方案 A/B/C/D → tools/viz3d/data/replay.json（约 2 MB，12 s）
python3 -m http.server 8001 --bind 127.0.0.1           # 在仓库根目录起服务
# 打开 http://localhost:8001/tools/viz3d/
```

- 不联网可用：three.js 用仓库里的 `docs/viewer/vendor/three`（所以服务要从仓库根目录起）。
- `data/` 不进仓库，换了仿真参数重新导出即可；也可以用页面右上角「载入 JSON」打开别的导出文件，或 `?data=<url>`。
- 地址栏 `?seed=3&scheme=D&cam=follow` 可直接定位到某个布局 / 方案 / 视角。
- 快捷键：空格 播放/暂停 · ←/→ ±1 s · 1/2/3 俯视/跟车/车载摄像头 · [ / ] 上/下一个布局。

| 方案 | `CruiseConfig`（`Area("square", 3.0)`） |
|---|---|
| A 只靠超声波 | 默认 |
| B + 卡住兜底 | `stall_avoid_s=1.5` |
| C + 推算围栏 | `stall_avoid_s=1.5, fence=area` |
| D 推荐：超声波 + 虚拟墙 + 卡住兜底 | `tape=area, stall_avoid_s=1.5` |

| 文件 | 说明 |
|---|---|
| `index.html` | 页面布局与样式 |
| `scene.js` | 场景构件：地毯、墙、桌腿/桌面、办公椅、活动柜、电线、人偶、胶带框、小车、传感器范围、轨迹 |
| `app.js` | 读数据、播放时钟（按真实时间 × 倍速累加）、插值、相机、侧栏 |

坐标：模拟器 (x, y) 米、y 朝上 → three.js (x, 高, −y)；heading 0 = +y、顺时针为正 → `rotation.y = −h`。
桌面是导出时按「连续 4 条桌腿 = 一张桌」推出来的，只用来画，仿真里没有桌面。
