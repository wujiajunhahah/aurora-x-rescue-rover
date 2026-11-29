# 低能见度视觉搜索小车

Yahboom Roboduino V2 + 固定模糊膜 + OpenCV 增强 + YOLO26n：小车自主 搜索 → 对准 → 靠近 → 在设定距离停车，
电脑屏幕同步显示原始模糊画面与增强后的检测画面。最终演示计划在小车确认目标、靠近并停车后，由 Arduino Uno 控制 LED 闪烁，并用喇叭或蜂鸣器鸣响，提示观众「已找到目标」。

> **私有仓库**，仅限项目组使用（内含厂商资料与示例固件，不要改成公开）。
> 组员只需要这个仓库：官方资料、驱动、APP、权重、组装视频都在里面，见 [`docs/VENDOR_RESOURCES.md`](docs/VENDOR_RESOURCES.md)。

项目目标、硬件、团队分工、已验证的结果及演示验收顺序见[《项目共识》](docs/项目共识.md)。

## 先看这里
| 你是 | 先读 |
|---|---|
| AI 代理 | [`AGENTS.md`](AGENTS.md) → [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) |
| 新组员 | 本页 → [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) → [`docs/WORKFLOW.md`](docs/WORKFLOW.md) |
| 做视觉 | **[`docs/VISION_INTERFACE.md`](docs/VISION_INTERFACE.md)（检测器接口与验收指标）**、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| 做硬件 | [`docs/HARDWARE_PROTOCOL.md`](docs/HARDWARE_PROTOCOL.md)、`firmware/` |
| 上车测试 | **[`docs/EXPERIMENT_OOLONG.md`](docs/EXPERIMENT_OOLONG.md)（操作手册：找瓶子 / 人偶）** |
| 做导航（有障碍物） | [`docs/NAVIGATION_PLAN.md`](docs/NAVIGATION_PLAN.md)、`src/search_car/nav/` |
| 做展示材料 | **[项目全过程页](https://search-car-demo.vercel.app/history/)**（`docs/history/index.html`：时间线、误差、图片视频） |

## 当前进度（摘要，权威版见 PROJECT_STATUS.md）
- **真车**：空场地里自己找到乌龙茶瓶并停车 3/3；装模糊膜找木质人偶 8 轮 3 轮到达（2026-11-26，离线运行）。
- 已完成：固件 v2（脉冲计时、超时停车、超声波急停，默认静音）、网页控制台、巡检状态机（闭环对准）、检测解耦（换目标只改配置）、一键真车测试。
- 进行中：人偶贴近停车（D-025 修正后待复测）、图像增强（郭振轩，cv 分支已合入）、有障碍物场地的搜索（范围 3 m × 3 m，仿真 20/20 找到、中位 0.4 min；已接控制台，真车还缺可走区域感知）。
- 未开始：数据拍摄与标注、原图 vs 增强图对照实验、演示视频。

## 快速开始
```bash
git clone <本仓库地址> && cd low-visibility-search-car
git switch dev
./scripts/setup.sh            # 创建 .venv，安装依赖
.venv/bin/pytest              # 不需要硬件
```
连接硬件、编译与上传固件见 [`docs/SETUP.md`](docs/SETUP.md)。

## 目录
```
AGENTS.md  CLAUDE.md        代理入口上下文
docs/                       进度、架构、协议、流程、决策、原始计划
firmware/car_wifi_control/  Uno 固件
vendor/roboduino-v2/        官方资料、示例代码、驱动、APP、组装视频（仅限内部，仓库必须私有）
models/yolo26n.pt           YOLO26n 预训练权重
arduino-libs/               固定版本的开源 Arduino 库
src/search_car/             电脑端 Python 包
docs/viewer/                three.js：最终演示动画 demo.html + 3D 零件查看器（./tools/serve_viewer.sh）
web/  src/search_car/server.py   手机/电脑控制台（./scripts/run_console.sh --mock），见 docs/APP.md
src/search_car/patrol/     巡检扫描状态机（骨架 + 扫描/对准/靠近三阶段），见 docs/PATROL.md
src/search_car/nav/         有障碍物场地的导航（仿真中），见 docs/NAVIGATION_PLAN.md
config/targets.json         目标、检测器、增强、靠近参数（换目标只改这里）
docs/history/               项目全过程页（时间线、误差、图片视频）
tests/  tools/  scripts/    测试 / 需硬件的探测脚本 / 构建脚本
```

## 团队
见 [`docs/TEAM.md`](docs/TEAM.md)。
