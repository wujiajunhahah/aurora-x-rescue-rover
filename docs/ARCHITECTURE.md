# 架构

核对日期为2026-11-27。模块实测与待办统一见 [PROJECT_STATUS.md](PROJECT_STATUS.md)。

## 1. 数据流

```
摄像头 ──WiFi/MJPEG──► stream ─► enhance ─► detector ─► tracker ─► controller ─► CarAdapter ──WiFi/WebSocket──► 摄像头 ──串口──► Uno
 (ESP32-S3)             最新帧     固定增强   YOLO26n    连续帧确认   状态机          指令编码+发送          (透传)       (安全停止)
                                       │                                                      ▲
                                       └──────────────► app/logger：双画面、状态叠加、CSV 日志 ──┘
```

电脑负责视觉与决策；**Uno 负责本地安全**（超时停车、超声波急停），电脑不能覆盖本地停止。

## 2. 当前模块与实现位置

| 模块 | 当前文件 | 输入与输出、实现范围 |
|---|---|---|
| 指令编码 | `src/search_car/protocol.py` | 运动、脉冲、舵机、保护与提示指令，有单测 |
| 图传接收 | `camera.py`；独立预览的`LatestFrame` | MJPEG最新帧、时间戳和方向校正 |
| 图像增强 | `enhance.py` | 固定局部归一化、缩放补边，保留CLAHE/锐化/维纳实验入口 |
| 检测与配置 | `detection.py`、`vision.py`、`targets.py` | 配置组装模型，输出目标框与分数，增强框映射回源图 |
| 目标确认与状态机 | `patrol.py` | 扫视、确认、闭环对准、短步靠近、丢失重搜与到达 |
| 车辆通信 | `link.py` | WebSocket发送、运动脉冲、保护配置与停车 |
| 控制台 | `server.py`、`web/` | 浏览器画面、遥控、巡检、急停和录制 |
| 运行记录 | `runlog.py`、`tools/run_report.py` | 每次运行事件、状态、结果与报告 |
| 本地安全 | `firmware/car_wifi_control/` | v2脉冲计时、看门狗、超声波与灯语，逐项实车验收见项目状态 |

独立视觉工具用于实验对照，整车由控制台和巡检模块集成。模型选择、增强函数、尺度还原及靠近参数入口为`config/targets.json`，详见 [VISION_INTERFACE.md](VISION_INTERFACE.md)。

## 3. 控制器状态机

`待机 → 搜索 → 对准 → 接近 → 确认(已到达)`，任意状态遇到「视频超时 / 目标丢失 / 障碍 / 人工急停」进入 `故障` 并立即停车。

| 状态 | 动作 | 退出条件 |
|---|---|---|
| 搜索 | 小步左旋或右旋（转一下、停、看一帧） | 目标连续 N 帧确认 |
| 对准 | 按目标框中心与画面中心的水平偏差转向（含死区） | 偏差进入死区 |
| 接近 | 低速前进并持续修正 | 到达设定距离 / 目标丢失 |
| 到达 | 确认指定目标并在设定距离停车后，界面显示「已到达」，Uno 控制 LED 闪烁并驱动喇叭或蜂鸣器鸣响 | 人工复位 |

演示验收时同时观察车轮、灯光和声音：正常到达时先停车，再给出「已找到目标」的声光提示；目标丢失、视频中断或遇障导致的保护停车不触发该提示。发声器件和接线待联调确定。

设计依据：摄像头只有约 6.6 fps、画面 320×240，整个「看-判断-动」每秒 6~7 次，
所以采用脉冲式运动，靠近阶段低速，并要求连续多帧确认后才动。

## 4. 本地安全与到达逻辑
项目固件v2已增加脉冲计时、超时停车、超声波急停和到达提示。控制台配置保护并维护链路，断流、异常和急停进入停车路径。协议及默认开关以 [HARDWARE_PROTOCOL.md](HARDWARE_PROTOCOL.md) 为准，各项实车验收以项目状态为准。

人偶腿部较细，19:27真车试验出现超声波未触发、近距画面框跳动的问题。D-025增加人偶视觉到达条件与偏差中位数修正，配置在`config/targets.json`，修改后待实车复测。视觉框高阈值与实际厘米距离的对应关系需另行测量。实现细节见 [PATROL.md](PATROL.md)。

## 5. 目录结构
```
AGENTS.md / CLAUDE.md      代理入口上下文
docs/                      状态、架构、协议、流程、决策、计划原文
firmware/car_wifi_control/ Uno 固件（官方遥控固件为起点，改动写进 DECISIONS）
arduino-libs/              固定版本的开源 Arduino 库（编译必须用这套）
src/search_car/            电脑端 Python 包
tests/                     单元测试（不依赖硬件）
tools/                     需要硬件在线的手动探测脚本
scripts/                   环境与固件构建脚本
```

## 6. 2026-11-26 视觉实验入口

当前固定增强实现为`src/search_car/enhance.py`中的`mannequin_114_input`。离线与实时对照共同使用`tools/check_person_videos.py`中的`comparison_frame`，两路输入来自同一张源帧，原画使用YOLO输入尺寸参数640，增强后使用320，均采用CPU和0.25阈值。

- `tools/preview_live_compare.py`接入真实MJPEG。读取线程持续取流并覆盖最新帧，主线程对该帧生成原画和增强两个检测结果，显示1200×652对照窗口。未及时处理的旧帧被跳过。
- `tools/check_person_videos.py`提供本地录像检测、结果导出和循环对照，固定预设名称为`mannequin-114`。
- `tools/tune_enhancement.py`提供人工CLAHE、锐化及可选维纳去模糊试验，保存逐帧参数、检测框和操作记录。

以上工具构成独立视觉实验路径。固定增强已由目标mannequin-cv接入整车巡检，已有装膜真车运行记录，后续继续验证连续性和停车。参数、实验指标与适用范围见 [VISION_EXPERIMENTS.md](VISION_EXPERIMENTS.md)，整体进度见 [PROJECT_STATUS.md](PROJECT_STATUS.md)。
