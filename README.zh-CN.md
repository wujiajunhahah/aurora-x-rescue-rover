# 低能见度视觉搜索小车（AURORA X · Rescue Rover）

[English](README.md) · 中文

给 Yahboom Roboduino V2 摄像头装一张固定模糊膜，在电脑端用 OpenCV 增强、YOLO26n 检测人偶，通过 WiFi 控制小车搜索、对准、靠近、停车，屏幕同步显示原画和增强检测结果。到达后按配置发出声光提示。

2026-11-30 已完成第三轮人偶模型的离线对照。各模块进度、真车记录和待验收事项见[项目状态](docs/PROJECT_STATUS.md)。

> 公开仓库（AGPL-3.0）。演示权重、数据集和真车录像在 [Releases](https://github.com/wujiajunhahah/aurora-x-rescue-rover/releases)，清单见 [docs/ASSETS.md](docs/ASSETS.md)；亚博厂商资料不在仓库里，见 [docs/VENDOR_RESOURCES.md](docs/VENDOR_RESOURCES.md)。

## 从零了解项目

| 想了解什么 | 阅读入口 |
|---|---|
| 项目做什么、现在做到哪、接下来做什么 | [项目状态与证据](docs/PROJECT_STATUS.md) |
| 第一次接手，如何阅读、安装、运行、找素材 | [新人接手指南](docs/GETTING_STARTED.md) |
| 从建仓到真车测试，每次尝试和失败 | [全过程页面源文件](docs/history/index.html) · [在线全过程](https://search-car-demo.vercel.app/history/) |
| 三轮人偶训练、最新权重、对照视频和离线 HTML | [第三轮报告](docs/reports/mannequin-v3-20261130/README.md) · [下载实验材料](https://github.com/wujiajunhahah/aurora-x-rescue-rover/releases/tag/v1.0.0) |
| 增强算法为什么这样选、全部参数和五段实验 | [视觉实验记录](docs/VISION_EXPERIMENTS.md) |
| 看图、播放对照录像、提取视频/图表/逐帧数据 | [视觉技术图解版](https://vision-car-lab-114-126.gimson.chatgpt.site) · [素材位置](docs/DATA.md) |
| 给做视频、PPT和讲解的组员交接 | [展示与通俗说明](docs/reports/视觉展示交接.md) |
| 当前代码与硬件怎样连接 | [架构](docs/ARCHITECTURE.md) · [硬件协议](docs/HARDWARE_PROTOCOL.md) |
| 图像增强和检测接入巡检的接口 | [识别模块对接](docs/VISION_INTERFACE.md) · [目标配置](config/targets.json) |
| 手机/电脑操作、搜索、停车和声光 | [控制台](docs/APP.md) · [巡检](docs/PATROL.md) · [声光](docs/SIGNALS.md) |
| 团队分工与协作 | [TEAM](docs/TEAM.md) · [WORKFLOW](docs/WORKFLOW.md) |
| 官方接线、课程、APP、示例、原始方案 | [厂商资料](docs/VENDOR_RESOURCES.md) · [早期共识](docs/项目共识.md) |
| AI 代理继续工作 | [AGENTS.md](AGENTS.md) |
| 上车测试 | **[`docs/OPERATION.md`](docs/OPERATION.md)（操作手册：只讲怎么跑、有哪些功能；找人偶就一条命令 `tools/find.py`）** · 一页现场清单 [`FIELD_CHECKLIST.md`](docs/FIELD_CHECKLIST.md)（**队友第一次上手看它的 §0**；避障 + 识别 + 巡航一个指令：`./scripts/field_run.sh find.py --stage 3`） · 跑完复盘 `tools/replay.py all` |
| 做导航（有障碍物） | [`docs/NAVIGATION_PLAN.md`](docs/NAVIGATION_PLAN.md)、`src/search_car/nav/` |

## 已有成果与当前边界

- 视觉离线试验已有固定增强预设。原画五段195帧均未返回人框，增强后114正确40/40，126正确9/41、最长连续2帧，另外三段未检出。完整条件和失败尝试见视觉实验记录。
- 团队真车记录包括乌龙茶瓶3/3到达，以及装膜人偶8轮中3轮到达。人偶近距离仍有框抖动和停车问题，D-025增加视觉到达与中位数修正，修改后待实车复测。记录见全过程页面及项目状态。
- 固件v3、电脑/手机控制台、视频录制、目标配置和巡检代码已集成。超时停车、超声波、声光各项实车验收与跨场景稳定性继续按项目状态推进。
- 第三轮微调在相同的 86 张历史留出图上命中 78 张，第二轮命中 36 张（置信度 0.25、IoU ≥ 0.50）。新录像收录的 66 张训练空场中，误报帧由 1 增至 5。第三轮权重供实机视觉预览，正式巡检仍用原版 YOLO26n。
- 2026-11-30 方案 D 上真车：固件 v3 已烧录，超声波避障 3/3 停住，演示 4 轮到达装膜人偶（13.3 / 28.3 / 7.4 / 16.3 s，0 碰撞），见 docs/archive/EXPERIMENT_OOLONG.md。
- 2026-12-01 找人偶收成一个指令 `tools/find.py --stage 1/2/3`（原地找 / 走着找 / 避障找，网页控制台同一套）。模拟器里三个阶段都到达，真车未测。
- 2026-12-01 复盘工具 `tools/replay.py`：把录像和运行记录对齐，出关键时刻拼图、时间线和数字。用 11-30 三段真车录像查出：车贴近人偶后被一个低置信度小框带偏、改迈大步冲过头，当天修好（D-042），真车未测。
- 2026-12-02 控制台模拟器照真车贴近人偶的样子出框、可以放障碍物；演示动画改成回放 find.py 三个阶段在模拟器里的真实运行，不再是手写的示意（D-043）。

## 快速开始

先在有外网时安装依赖。下面使用 macOS/Linux 的路径，Windows方法见新人指南。

```bash
git clone https://github.com/wujiajunhahah/aurora-x-rescue-rover.git
cd aurora-x-rescue-rover
./scripts/setup.sh
.venv/bin/pytest -q
.venv/bin/ruff check .
```

先运行模拟控制台，熟悉画面和按钮。访问终端打印的地址。

```bash
./scripts/run_console.sh --mock --target mannequin-v6
```

只观察真实摄像头的双画面对照时，电脑连接小车热点（FlClash 开着没关系，先关掉常用 WiFi 的自动加入），摆正镜头后运行。Q或Esc退出。

```bash
.venv/bin/python tools/preview_live_compare.py
```

实车巡检涉及运动，先按 [控制台操作说明](docs/APP.md) 和 [巡检说明](docs/PATROL.md) 确认固件版本、急停及场地，再启动控制流程。第一次运行新运动代码需架空车轮，固件上传前拔掉摄像头串口线。

## 目录
```
AGENTS.md  CLAUDE.md        代理入口上下文
docs/                       进度、架构、协议、流程、决策、原始计划
firmware/car_wifi_control/  Uno 固件
models/yolo26n.pt           YOLO26n 预训练权重
arduino-libs/               固定版本的开源 Arduino 库
src/search_car/             电脑端 Python 包
docs/viewer/                three.js：最终演示动画 demo.html（回放 find.py 在模拟器里的真实运行，tools/export_demo.py 导出）+ 3D 零件查看器（./tools/serve_viewer.sh）
web/  src/search_car/server.py   手机/电脑控制台（./scripts/run_console.sh --mock），见 docs/APP.md
src/search_car/patrol/     巡检扫描状态机（骨架 + 扫描/对准/靠近三阶段），见 docs/PATROL.md
src/search_car/nav/         有障碍物场地的导航（仿真中），见 docs/NAVIGATION_PLAN.md
config/targets.json         目标、检测器、增强、靠近参数（换目标只改这里）
docs/history/               项目全过程页（时间线、误差、图片视频）
tests/  tools/  scripts/    测试 / 需硬件的探测脚本 / 构建脚本
```

```text
src/search_car/             增强、检测、取流、控车、巡检、服务和日志
config/                     摄像头、巡检、目标注册配置
web/                        手机/电脑控制台界面
tools/                      实时预览、离线评测、手动调参、标定和训练工具
tests/                      无硬件单元及仿真测试
scripts/                    环境安装、控制台启动、固件编译
firmware/                   小车固件v3
docs/                       进度、操作、设计、实验和交接
docs/history/               全过程页面及压缩配图
docs/reports/               阶段报告、视觉数值证据、展示交接
docs/viewer/                演示动画与3D查看器
models/yolo26n.pt           已有预训练权重
captures/、runs/            本机素材与运行结果，下载入口见docs/DATA.md
```

## 团队

HKUST 第 06 组，2026 年 11–12 月。

| 成员 | 分工 |
|---|---|
| <a href="https://github.com/wujiajunhahah"><img src="https://github.com/wujiajunhahah.png?size=96" width="48" height="48" alt="@wujiajunhahah"></a><br>**吴嘉俊**<br>[@wujiajunhahah](https://github.com/wujiajunhahah) | 硬件与运动控制：固件、搜索、导航、控制台 |
| <a href="https://github.com/GimmyBoy0328"><img src="https://github.com/GimmyBoy0328.png?size=96" width="48" height="48" alt="@GimmyBoy0328"></a><br>**郭振轩**<br>[@GimmyBoy0328](https://github.com/GimmyBoy0328) | 计算机视觉：增强、检测、训练、评测 |
| <a href="https://github.com/chen0621wen"><img src="https://github.com/chen0621wen.png?size=96" width="48" height="48" alt="@chen0621wen"></a><br>**陈文婕**<br>[@chen0621wen](https://github.com/chen0621wen) | 数据与标注、幻灯片内容 |
| <a href="https://github.com/yuej16806-beep"><img src="https://github.com/yuej16806-beep.png?size=96" width="48" height="48" alt="@yuej16806-beep"></a><br>**江玥**<br>[@yuej16806-beep](https://github.com/yuej16806-beep) | 演示、视频与讲解 |
