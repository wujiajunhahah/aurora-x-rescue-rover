# 架构

## 1. 数据流（2026-12-01 实际代码）

```
摄像头 ──WiFi/MJPEG──► camera.FrameHub ─► vision.DetectionWorker ─────────────► patrol.Patrol ─► server.ControllerActuator ─► link.MotionController ──WiFi/WebSocket──► ESP32 ──串口──► Uno 固件 v3
 (ESP32-S3)            最新帧（旧帧丢弃）   enhance（可选）+ 检测器       Detection   扫描/确认/对准/靠近   动作请求                    急停、心跳、日志、脉冲计时        (透传)            脉冲、超时停车、超声波急停、避障巡航
                                          （config/targets.json 组装）              ▲
                                       找人偶（D-040）：tools/find.py、网页 /api/roam ─► roam.Roam ─HTTP─► /api/patrol（一个地方扫一整圈）、/api/cruise（stage 3：固件 v3 避障巡航，$M 心跳）、前进 / 转动脉冲（stage 2）、舵机（边走边扫）
server.py：网页控制台（web/）、运行记录 captures/runs/、标定；工具都经 console_client 访问控制台；每次搜索一行进 captures/experiments/LOG.md（explog）
```

电脑负责视觉与决策；**Uno 负责本地安全**（脉冲由固件计时、指令超时停车、超声波急停），电脑不能覆盖本地停止。
WiFi 下小车**没有传感器数据回传**给电脑（固件 v3 的 `$T` 遥测只能拔摄像头线经 USB 看），电脑只能从画面判断车有没有动。
找人偶的编排（`roam.py`）只经控制台 HTTP 说话，不碰巡检和车的内部：换走法只改它，换目标只改 `config/targets.json`。

## 2. 模块与文件

| 模块 | 文件 | 输入 → 输出 | 状态 |
|---|---|---|---|
| 指令编码 | `protocol.py` | `Motion` → 协议字符串 | done |
| 取流 | `camera.py`（`FrameHub`） | MJPEG → 最新一帧（旧帧丢弃）、画面翻转；录像带每帧时间（`.times`，D-041） | done |
| 检测接口 | `detection.py` | `Detection` / `Detector` / `Enhancer` 三个接口，不依赖任何模型 | done（D-021） |
| 目标注册 | `targets.py` + `config/targets.json` | 目标名 → 检测器配置 + 靠近参数（瓶子、人偶、人） | done |
| 检测组装 | `vision.py`（`build_detector`、`EnhancedDetector`、`DetectionWorker`） | 配置 → 检测器（YOLO 或「包.模块:类名」）；只处理最新帧 | done |
| 图像增强 | `enhance.py`（郭振轩） | 帧 → 增强帧（局部归一化 + 缩放补边预设 `mannequin_114_input`） | wip |
| 巡检 | `patrol/`（`core` 骨架 + `scan` / `align` / `approach` 三阶段 + `config`、`actuator`、`signature`、`state`） | 检测 + 画面签名 → 动作：扫描（视点按目标配置；可要求扫满 N 圈就结束）、确认、转向自检、闭环对准（摄像头跟着目标，D-020、D-040）、靠近、到达（D-025） | 真车验证中（D-033 拆包） |
| 找人偶（分阶段搜索） | `roam.py`（`Roam`、`square_spiral` 扩展方形、`chunks` 拆脉冲）+ `tools/find.py` | 阶段 1 原地扫 / 2 扫完走一段（边走边扫）/ 3 走的那段换固件避障巡航；只经控制台 HTTP | 模拟器三阶段到达，真车未测（D-040） |
| 网页找人偶 | `roam_runner.py`（后台线程跑 `Roam`）+ `/api/roam` + `web/roam.js` | 按钮选阶段、开始 / 停止；阶段、用时、几秒看到、事件实时显示 | 模拟器验证，真车未用 |
| 实验总表 | `explog.py` | 每次搜索 → `captures/experiments/log.jsonl` + `LOG.md`（一轮一行，模拟器不记） | 真车还没写过 |
| 复盘 | `replay.py` + `tools/replay.py` | 录像（+ 每帧时间 `.times`）+ 运行记录 → 关键时刻拼图、时间线、关键数字；可离线重跑同一个检测器；只读 | 用 11-30 三段真车录像验证（D-041） |
| 模拟器 | `mock.py` | 假画面 + 假车；人偶按木质人偶的大小出框，贴近时照真车（占满画面后几乎检不到、偶尔冒小框）；环境变量可设人偶位置、认得出的距离、转速、障碍物、小框概率、逐帧轨迹（`SEARCH_CAR_MOCK_*`，D-043） | done |
| 转动模型 / 覆盖 | `turnmodel.py`、`coverage.py` | 转速 + 滑行在线拟合；按方位记「看过没有」 | done |
| 运动控制 | `link.py`（`MotionController`） | 动作 → WebSocket；急停、心跳、发送与状态分锁、失败计数 | done |
| 控制台 | `server.py`（HTTP 路由）+ `app.py`（装配）+ `settings.py`（配置文件）+ `netcheck.py`（代理 TUN 检查）+ `web/` | 网页摇杆、舵机、急停、巡检、巡航、找人偶、标定、音量、运行记录 | done（D-033 拆分） |
| 标定 | `calibrate.py`、`egomotion.py` | 画面平移 → 视场角、舵机方向、转速 | done（前进测中心默认关） |
| 控制台客户端 | `console_client.py` | HTTP（不走代理）、取画面、起停控制台进程、等待就绪、网络预检；所有工具共用 | done（D-033） |
| 导航 · 方案 D | 固件 v3 + `nav/cruise.py`、`sim.py`、`area.py` | 固件避障巡航 + 胶带虚拟墙；模拟器复刻评估 | 固件 v3 已烧录（11-30）、避障 3/3；现在是找人偶 stage 3 的「走一段」（D-032、D-040） |
| 导航 · 站点式（搁置） | `nav/`（types、depth、local、speed、odometry、memory、grid、station、mission、console_robot） | 深度感知 → 选方向、限速、推算、覆盖、选站 | 搁置（D-026~D-031） |
| 大模型驱动 | `agent/` | MCP 技能 → 控制台 HTTP | 另一工作线（D-019） |

独立视觉工具用于实验对照，整车由控制台和巡检模块集成。模型选择、增强函数、尺度还原及靠近参数入口为`config/targets.json`，详见 [VISION_INTERFACE.md](VISION_INTERFACE.md)。

## 3. 巡检状态机（`patrol/`，详见 docs/PATROL.md）

`扫描 SCAN → 确认 CONFIRM →（转向未标定时）自检 PROBE → 对准 ALIGN → 靠近 APPROACH → 到达 ARRIVED`；
转身 TURN 途中看到目标会刹车去确认；跟丢（1.5 s 没看到）回到最后看到的方向附近重扫。

| 状态 | 动作 | 退出条件 |
|---|---|---|
| 扫描 | 舵机视点逐个看，看完车身转一步（默认 5 个视点、120°；人偶 4 个视点铺满舵机 35°~145°、90°，D-045） | 看到候选；找人偶要求时扫满一整圈就结束（NOT_FOUND） |
| 确认 | 停下看 8 帧，3 帧检到 | 确认 / 不成立回扫描 |
| 对准 | 车身每步 ≤ 15° 转完看一眼（D-020）；摄像头跟着目标转一半（`align_follow` 0.5），目标出画先转摄像头再转车身（D-040） | 车头对着目标 ±6° 内连续 2 帧（很近时 1 帧） |
| 靠近 | 一小步一小步前进，每步检测，偏了先修正（很近时按 3 帧中位数；突然缩到 70% 以下的框不当真，D-042）；跟丢先后退一点（人偶 300 ms） | 超声波到达闸门 / 视觉到达（框高）/ 太近看不清、盲走几步走完 |
| 到达 | 停车；「到达」只在真正到达时触发（D-007、D-012） | 人工复位 |

设计依据：画面 320×240、8~12 帧/秒且会卡顿，指令延迟 40~390 ms，所以「走一小步 → 等新画面 → 再决定」，
动作之后画面变了才算新鲜（过滤卡顿后迟到的旧画面）。

## 4. 安全设计（固件 v3，2026-11-30 烧录）
1. 脉冲由固件计时：每条运动指令自带时长，到时自动停（`$<动作>,<毫秒>,<速度>,0#`）。
2. 指令超时停车（`$W600#`）：电脑断线、卡顿时小车自己停。
3. 超声波急停（`$U15#`，前方 15 cm）和到达闸门（`$A<cm>#`）：电脑不参与，细腿可能测不到（见 D-025）。闸门开着时急停让位给到达距离（人偶 10 cm），不然 15 cm 急停会先把车停住。
4. 电脑端：程序退出、异常、视频超时必发停车；指令连续发不出去自动停止巡检；走代理 TUN 时拒绝开始。
5. 固件 v3 巡航：电脑每 0.25 s 发 `$M` 心跳，断 0.6 s 车自己停；任何运动指令、停车、急停都退出巡航。
6. 找人偶（`roam.py`）：每段运动是 ≤ 800 ms 的脉冲或带心跳的巡航；一轮结束、出错、Ctrl+C 都在 `finally` 里停巡航 / 释放。

## 5. 目录结构
```
AGENTS.md / CLAUDE.md      代理入口上下文
docs/                      状态、架构、协议、流程、决策、计划原文
firmware/car_wifi_control/ Uno 固件（官方遥控固件为起点，改动写进 DECISIONS）
arduino-libs/              固定版本的开源 Arduino 库（编译必须用这套）
src/search_car/            电脑端 Python 包
tests/                     单元测试（不依赖硬件）
tools/                     真车测试、评测、标定、发布脚本（find 找人偶唯一指令、offline_session + offline/、real_car_session、wheel_test、run_report、nav_eval、viz3d、export_demo（演示动画的数据）…）
config/                    targets.json（找什么）、patrol.json（真车标定）、camera.json（画面翻转）
scripts/                   环境与固件构建、控制台启动（run_console / run_search）、现场记录（field_run）
captures/                  本机记录，不入库：sessions/（每次运行）、runs/（控制台）、recordings/（录像）、experiments/LOG.md（实验总表）、replays/（复盘）
```

## 6. 2026-11-26 视觉实验入口

当前固定增强实现为`src/search_car/enhance.py`中的`mannequin_114_input`。离线与实时对照共同使用`tools/check_person_videos.py`中的`comparison_frame`，两路输入来自同一张源帧，原画使用YOLO输入尺寸参数640，增强后使用320，均采用CPU和0.25阈值。

- `tools/preview_live_compare.py`接入真实MJPEG。读取线程持续取流并覆盖最新帧，主线程对该帧生成原画和增强两个检测结果，显示1200×652对照窗口。未及时处理的旧帧被跳过。
- `tools/check_person_videos.py`提供本地录像检测、结果导出和循环对照，固定预设名称为`mannequin-114`。
- `tools/tune_enhancement.py`提供人工CLAHE、锐化及可选维纳去模糊试验，保存逐帧参数、检测框和操作记录。

以上工具构成独立视觉实验路径。固定增强已由目标mannequin-cv接入整车巡检，已有装膜真车运行记录，后续继续验证连续性和停车。12-02 起默认目标是 mannequin-v4：同一套固定增强配专用人偶权重（D-044），默认目标只在 `targets.py` 的 `DEMO_TARGET` 定义。参数、实验指标与适用范围见 [VISION_EXPERIMENTS.md](VISION_EXPERIMENTS.md)，整体进度见 [PROJECT_STATUS.md](PROJECT_STATUS.md)。
