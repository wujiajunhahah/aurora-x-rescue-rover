# 架构

## 1. 数据流（2026-11-29 实际代码）

```
摄像头 ──WiFi/MJPEG──► camera.FrameHub ─► vision.DetectionWorker ─────────────► patrol.Patrol ─► server.ControllerActuator ─► link.MotionController ──WiFi/WebSocket──► ESP32 ──串口──► Uno 固件 v2
 (ESP32-S3)            最新帧（旧帧丢弃）   enhance（可选）+ 检测器       Detection   扫描/确认/对准/靠近   动作请求                    急停、心跳、日志、脉冲计时        (透传)            脉冲、超时停车、超声波急停
                                          （config/targets.json 组装）              ▲
                                       方案 D：固件 v3 自己避障巡航（$M 心跳）◄── server /api/cruise ◄── tools/offline（看到人偶 → 交给 patrol）
server.py：网页控制台（web/）、运行记录 captures/runs/、标定；工具都经 console_client 访问控制台
```

电脑负责视觉与决策；**Uno 负责本地安全**（脉冲由固件计时、指令超时停车、超声波急停），电脑不能覆盖本地停止。
小车**没有任何传感器数据回传**给电脑（docs/APP.md），电脑只能从画面判断车有没有动。

## 2. 模块与文件

| 模块 | 文件 | 输入 → 输出 | 状态 |
|---|---|---|---|
| 指令编码 | `protocol.py` | `Motion` → 协议字符串 | done |
| 取流 | `camera.py`（`FrameHub`） | MJPEG → 最新一帧（旧帧丢弃）、画面翻转 | done |
| 检测接口 | `detection.py` | `Detection` / `Detector` / `Enhancer` 三个接口，不依赖任何模型 | done（D-021） |
| 目标注册 | `targets.py` + `config/targets.json` | 目标名 → 检测器配置 + 靠近参数（瓶子、人偶、人） | done |
| 检测组装 | `vision.py`（`build_detector`、`EnhancedDetector`、`DetectionWorker`） | 配置 → 检测器（YOLO 或「包.模块:类名」）；只处理最新帧 | done |
| 图像增强 | `enhance.py`（郭振轩） | 帧 → 增强帧（局部归一化 + 缩放补边预设 `mannequin_114_input`） | wip |
| 巡检 | `patrol/`（`core` 骨架 + `scan` / `align` / `approach` 三阶段 + `config`、`actuator`、`signature`、`state`） | 检测 + 画面签名 → 动作：扫描、确认、转向自检、闭环对准（D-020）、靠近、到达（D-025） | 真车验证中（D-033 拆包） |
| 转动模型 / 覆盖 | `turnmodel.py`、`coverage.py` | 转速 + 滑行在线拟合；按方位记「看过没有」 | done |
| 运动控制 | `link.py`（`MotionController`） | 动作 → WebSocket；急停、心跳、发送与状态分锁、失败计数 | done |
| 控制台 | `server.py`（HTTP 路由）+ `app.py`（装配）+ `settings.py`（配置文件）+ `netcheck.py`（代理 TUN 检查）+ `web/` | 网页摇杆、舵机、急停、巡检、巡航、标定、运行记录 | done（D-033 拆分） |
| 标定 | `calibrate.py`、`egomotion.py` | 画面平移 → 视场角、舵机方向、转速 | done（前进测中心默认关） |
| 控制台客户端 | `console_client.py` | HTTP（不走代理）、取画面、起停控制台进程、等待就绪、网络预检；所有工具共用 | done（D-033） |
| 导航 · 方案 D | 固件 v3 + `nav/cruise.py`、`sim.py`、`area.py` | 固件避障巡航 + 胶带虚拟墙；模拟器复刻评估 | 固件待上传（D-032） |
| 导航 · 站点式（搁置） | `nav/`（types、depth、local、speed、odometry、memory、grid、station、mission、console_robot） | 深度感知 → 选方向、限速、推算、覆盖、选站 | 搁置（D-026~D-031） |
| 大模型驱动 | `agent/` | MCP 技能 → 控制台 HTTP | 另一工作线（D-019） |

独立视觉工具用于实验对照，整车由控制台和巡检模块集成。模型选择、增强函数、尺度还原及靠近参数入口为`config/targets.json`，详见 [VISION_INTERFACE.md](VISION_INTERFACE.md)。

## 3. 巡检状态机（`patrol/`，详见 docs/PATROL.md）

`扫描 SCAN → 确认 CONFIRM →（转向未标定时）自检 PROBE → 对准 ALIGN → 靠近 APPROACH → 到达 ARRIVED`；
转身 TURN 途中看到目标会刹车去确认；跟丢（1.5 s 没看到）回到最后看到的方向附近重扫。

| 状态 | 动作 | 退出条件 |
|---|---|---|
| 扫描 | 舵机 5 个视点逐个看，看完车身转约 120° | 看到候选 |
| 确认 | 停下看 8 帧，3 帧检到 | 确认 / 不成立回扫描 |
| 对准 | 摄像头回正，车身每步 ≤ 15° 转完看一眼（D-020） | 连续 2 帧在 ±6° 内（很近时 1 帧） |
| 靠近 | 一小步一小步前进，每步检测，偏了先修正（很近时按 3 帧中位数） | 超声波到达闸门 / 视觉到达（框高） |
| 到达 | 停车；「到达」只在真正到达时触发（D-007、D-012） | 人工复位 |

设计依据：画面 320×240、8~12 帧/秒且会卡顿，指令延迟 40~390 ms，所以「走一小步 → 等新画面 → 再决定」，
动作之后画面变了才算新鲜（过滤卡顿后迟到的旧画面）。

## 4. 安全设计（固件 v2 已烧录；v3 待上传）
1. 脉冲由固件计时：每条运动指令自带时长，到时自动停（`$<动作>,<毫秒>,<速度>,0#`）。
2. 指令超时停车（`$W600#`）：电脑断线、卡顿时小车自己停。
3. 超声波急停（`$U15#`，前方 15 cm）和到达闸门（`$A<cm>#`）：电脑不参与，细腿可能测不到（见 D-025）。
4. 电脑端：程序退出、异常、视频超时必发停车；指令连续发不出去自动停止巡检；走代理 TUN 时拒绝开始。
5. 固件 v3 巡航：电脑每 0.25 s 发 `$M` 心跳，断 0.6 s 车自己停；任何运动指令、停车、急停都退出巡航。

## 5. 目录结构
```
AGENTS.md / CLAUDE.md      代理入口上下文
docs/                      状态、架构、协议、流程、决策、计划原文
firmware/car_wifi_control/ Uno 固件（官方遥控固件为起点，改动写进 DECISIONS）
arduino-libs/              固定版本的开源 Arduino 库（编译必须用这套）
src/search_car/            电脑端 Python 包
tests/                     单元测试（不依赖硬件）
tools/                     真车测试、评测、标定、发布脚本（offline_session + offline/、real_car_session、run_report、nav_eval、viz3d…）
config/                    targets.json（找什么）、patrol.json（真车标定）、camera.json（画面翻转）
scripts/                   环境与固件构建脚本
```

## 6. 2026-11-26 视觉实验入口

当前固定增强实现为`src/search_car/enhance.py`中的`mannequin_114_input`。离线与实时对照共同使用`tools/check_person_videos.py`中的`comparison_frame`，两路输入来自同一张源帧，原画使用YOLO输入尺寸参数640，增强后使用320，均采用CPU和0.25阈值。

- `tools/preview_live_compare.py`接入真实MJPEG。读取线程持续取流并覆盖最新帧，主线程对该帧生成原画和增强两个检测结果，显示1200×652对照窗口。未及时处理的旧帧被跳过。
- `tools/check_person_videos.py`提供本地录像检测、结果导出和循环对照，固定预设名称为`mannequin-114`。
- `tools/tune_enhancement.py`提供人工CLAHE、锐化及可选维纳去模糊试验，保存逐帧参数、检测框和操作记录。

以上工具构成独立视觉实验路径。固定增强已由目标mannequin-cv接入整车巡检，已有装膜真车运行记录，后续继续验证连续性和停车。参数、实验指标与适用范围见 [VISION_EXPERIMENTS.md](VISION_EXPERIMENTS.md)，整体进度见 [PROJECT_STATUS.md](PROJECT_STATUS.md)。
