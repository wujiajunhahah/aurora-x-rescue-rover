# 低能见度视觉搜索小车

Yahboom Roboduino V2 + 固定模糊膜 + OpenCV 增强 + YOLO26n：小车自主 搜索 → 对准 → 靠近 → 在设定距离停车，
电脑屏幕同步显示原始模糊画面与增强后的检测画面。最终演示计划在小车确认目标、靠近并停车后，由 Arduino Uno 控制 LED 闪烁，并用喇叭或蜂鸣器鸣响，提示观众「已找到目标」。

> **私有仓库**，仅限项目组使用（内含厂商资料与示例固件，不要改成公开）。
> 组员只需要这个仓库：官方资料、驱动、APP、权重、组装视频都在里面，见 [`docs/VENDOR_RESOURCES.md`](docs/VENDOR_RESOURCES.md)。

项目目标、硬件、团队分工、已验证的结果及演示验收顺序见[《项目共识》](docs/项目共识.md)。

## 项目展示

英文桌面演示和 CV 独立版可直接离线打开。见 [AURORA X 展示文件和拉取说明](docs/showcase/README.md)。

## 先看这里
| 你是 | 先读 |
|---|---|
| AI 代理 | [`AGENTS.md`](AGENTS.md) → [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) |
| 新组员 | 本页 → [`docs/PROJECT_STATUS.md`](docs/PROJECT_STATUS.md) → [`docs/WORKFLOW.md`](docs/WORKFLOW.md) |
| 做视觉 | **[`docs/VISION_INTERFACE.md`](docs/VISION_INTERFACE.md)（检测器接口与验收指标）**、[`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md) |
| 做硬件 | [`docs/HARDWARE_PROTOCOL.md`](docs/HARDWARE_PROTOCOL.md)、`firmware/` |

## 当前进度（摘要，权威版见 PROJECT_STATUS.md）
- 已完成：小车平台、电脑端环境、视频流读取（320×240，约 6.6 fps）、电脑经 WiFi 控制真车。
- 进行中：固件 v2（已烧录，默认静音）、手机/电脑控制台、巡检状态机（真车能确认目标，对准逻辑已修改待复测）。
- 未开始：增强、专用检测器（现用预训练 YOLO26n 基线）、双画面界面、数据与对照实验。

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
src/search_car/patrol.py    巡检扫描状态机，见 docs/PATROL.md
tests/  tools/  scripts/    测试 / 需硬件的探测脚本 / 构建脚本
```

## 团队
见 [`docs/TEAM.md`](docs/TEAM.md)。
