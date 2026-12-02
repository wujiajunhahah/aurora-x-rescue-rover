# 手机 / 电脑控制台（web/）

手机或电脑浏览器里的遥控界面：全屏画面 + 双摇杆 + 摄像头舵机 + 急停 + 传感器面板 + 抓拍/录制。
后端是电脑上的一个小服务（`src/search_car/server.py`），它**同时是视频分发者和安全层**。

```
手机/电脑浏览器 ──HTTP──► 电脑上的 server.py ──WebSocket──► 摄像头 ──串口──► Uno
        ▲                   │  ├ 只读一路视频，分发给所有查看者（ESP32 通常只支持一个客户端）
        └── MJPEG 视频 ◄────┘  └ 心跳超时自动停车、急停锁存、脉冲定时
```

## 启动
没有小车（模拟器，用来调界面）：
```bash
./scripts/run_console.sh --mock
```
真实小车（`--target` 选目标，见 `config/targets.json`）：
```bash
./scripts/run_console.sh --target bottle
```
终端会打印手机要打开的地址（`http://<电脑IP>:8080`）。真实小车时：
1. 电脑连 `Yahboom_ESP32_WIFI`，**手机也连同一个热点**（热点没有外网，页面是纯本地的）。
2. FlClash 开着没关系，但电脑要一直连着小车热点（热点没外网，macOS 会自动跳回常用 WiFi，那时流量才会被代理 TUN 截获）；服务本身已经绕过环境变量里的代理。
3. 车轮架空，手放在电源开关上，再点摇杆。

## 界面
- 左摇杆：前后、左右平移。右摇杆：原地左右转。官方固件速度固定且只有离散指令，所以摇杆是**四方向**，推多远速度都一样。
- 摄像头：画面下方的滑条、◀ ▶、Center；在画面上左右拖动也能转。范围 35°~145°（固件限位）。
  **转动方向官方没写，用 `Settings → Invert camera direction` 调整，并以实测为准。**
- 小步按钮：⟲ ▲▲ ⟳ 是 150 ms 的脉冲，对应「转一下、停、看一帧」的运动方式。
- STOP：急停并**锁存**，再点一次才解除。
- 键盘（电脑调试）：WASD 移动，Q/E 转，↑↓ 舵机，空格急停，Esc 释放。
- 侧栏：Sensors / Capture（抓拍、录制 AVI 到 `captures/`）/ Log / Settings。
- 音量：Sensors → Lights & sound 的 Volume 滑块（1~10，松手试听一声「found」）；默认开声音、最大音量，启动加 `--mute` 静音。

## 找人偶（Find the mannequin 面板）
```bash
./scripts/run_search.sh
```
（= `run_console.sh --target mannequin-v4`；不连车加 `--mock`。）和 `tools/find.py` 是同一套逻辑（`src/search_car/roam.py`），网页只是换成按钮：
- 选阶段：**1 · In place**（原地扫全）/ **2 · While moving**（扫完一整圈走一段，边走边扫）/ **3 · Avoid + search**（走的那段换固件避障巡航）。
- **Move … m first leg**：阶段 2 / 3 扩展方形的第一段（默认 0.75 m）。
- Start / Stop；急停中、检测器没就绪时拒绝开始。
- 状态：Phase（在做什么）、Time、Seen at（几秒看到）、Spot（第几个地方，阶段 2 / 3 带转了几次）、Rounds（第几轮、实验总表第几行）；下面是最近的事件。
- 每轮自动录像，记录在 `captures/sessions/web_<时间>/`；真车每轮一行进 `captures/experiments/LOG.md`（模拟器不记）；跑完用 `tools/replay.py all` 把录像和记录对齐复盘（`captures/replays/`）。

## 安全设计
- 手指按住期间每 140 ms 发一次心跳；松手、切后台、断线，服务端 400 ms 内发停车（连发 3 次）。
- 页面失去焦点、被切走、关闭时立刻发释放。服务退出时也会发停车。
- **这是电脑端兜底**，不能替代 Uno 固件里的超时停车和超声波急停（见 DECISIONS D-003）。

## 开车前检查（Sensors 第一张卡片）
自动检查 6 项：网络（发往小车的流量没走代理 TUN）、画面帧率、指令延迟、固件配置是否送达、检测器、标定。
前 5 项都打勾显示 READY。走了 TUN 时控制台会报警，并**拒绝开始巡检**（指令延迟、超时会让停车晚到）。
车轮方向要人眼看：架空后点 Forward / Turn left / Turn right（各 0.2 s）。
标定在第一次点 Start 时自动做，也可以点 Calibrate now；结果立即生效，不用重启。

## 摇杆与摄像头中心
- 摇杆是浮动的：手指按下的位置就是中心，往哪推就往哪走；前后 ±40°、横移 ±25° 以内才算，斜着推不发指令，
  已经在走的方向要偏到 ±60° 外才换。
- 画面下方舵机条：Center 回到舵机中心；Set center 把当前角度设为中心（摄像头正对车头），立即生效并保存。

## 运行记录（自迭代用）
真车每次启动控制台，自动在 `captures/runs/<时间>/` 写：`meta.json`（配置、代码版本）、
`events.jsonl`（每条指令、巡检事件、标定、巡检中每 0.5 s 的状态快照）、`run_<n>.json`（每次巡检的摘要）。
模拟器加 `--log` 也会写。网页可读最近 400 条：`/api/log`。

最近一次的结果、各阶段用时、事件和自动标出的异常：
```bash
.venv/bin/python tools/run_report.py
```
所有记录，一行一次巡检，看改动前后的趋势：
```bash
.venv/bin/python tools/run_report.py --all
```
异常规则在 `tools/run_report.py` 的 `ANOMALIES` 表里；发现新的问题模式就加一条，之后每份报告都会检查。

## 传感器面板
WiFi 下小车目前**没有传感器数据回传**（固件 v3 的 `$T` 遥测只走 USB 串口，摄像头线插着时收不到）。真实小车下超声波、巡线、电量都显示「no data」，
只有链路延迟、视频帧率、舵机**指令角度**是真的。`--mock` 下的读数是模拟的，带 `SIM` 标记。
固件加上遥测后，只需让 `App.status()` 的 `telemetry` 字段返回
`{"ultrasonic_cm": .., "battery_v": .., "line": [l, m, r]}`，界面不用改。

## 已验证 / 还没验证
- 真车已验证（2026-11-23 起）：WebSocket 控制、舵机、视频转发、巡检。当时握手超时是流量被代理 TUN 截获（HARDWARE_PROTOCOL 第 2 节）；服务端也用 `http_no_proxy` 绕开了环境变量里的代理。
- 还没验证：手机真机的触控手感和横屏布局；Find the mannequin 面板和音量滑块没上真车。
