# AGENTS.md — 给所有 AI 编码代理的项目上下文

本文件是项目的入口上下文，Claude Code、Codex、Cursor 等代理开工前先读它。
`CLAUDE.md` 只是指向本文件，不要在两处各写一份。

## 1. 项目一句话
低能见度视觉搜索小车：Yahboom Roboduino V2 小车的摄像头前装一张固定模糊膜，
电脑端用 OpenCV 增强画面、YOLO26n 检测目标，再通过 WiFi 控制小车 搜索 → 对准 → 靠近 → 在设定距离停车。
屏幕左侧显示原始模糊画面，右侧显示增强画面、目标框和状态（搜索中 / 对准中 / 靠近中 / 已到达）。
硬件是淘宝成品套件，组装不算进展；进展指的是软件适配、算法和实验。

## 2. 开工前必读（按顺序）
1. `docs/PROJECT_STATUS.md` — 当前进度、负责人、已验证的事实、未解决的问题（**唯一的进度来源**）
2. `docs/ARCHITECTURE.md` — 模块划分与数据流
3. `docs/HARDWARE_PROTOCOL.md` — 视频流、控制指令、引脚、串口共用等硬件事实
4. `docs/WORKFLOW.md` — 分支、提交、PR 规则
5. 厂商官方资料不在公开仓库里，从亚博官网下载后放在本地 `vendor/roboduino-v2/`（来源见 `docs/VENDOR_RESOURCES.md`）
6. 需要背景时再看 `docs/planning/`（团队原始计划，**其中平台写的是 Zeus Car，实际是 Roboduino V2**，见 `docs/DECISIONS.md` D-001）

## 3. 硬规则（违反会损坏硬件或污染仓库）
- **不要直接推送 `main`**，也不要 force-push。所有改动走分支 + PR，PR 目标是 `main`（见 `CONTRIBUTING.md`）。
- **运动指令必须可停**：任何会发送运动指令的程序，都必须在退出、异常、视频超时时发送停车 `$7,0,0,0#`。
  首次运行新的运动代码前，让小车**架空车轮**，并先只发短促指令（≤0.3 秒）。
- **上传 Uno 固件前必须拔掉 WiFi 摄像头的串口线**（摄像头和 USB 共用 Uno 的串口 0/1，不拔会上传失败）。
  上传、烧录、会让小车动起来的操作，先向人类确认硬件处于安全状态，不要自行执行。
- **不要提交**：新的模型权重、数据集、视频、WiFi 名称和密码、任何密钥。见 `.gitignore`（`yolo26n.pt` 除外）。这是公开仓库：大文件放 GitHub Release 附件（`docs/ASSETS.md`），厂商资料不要提交。
- 性能数字只写实测值并注明条件；文档里的目标值（如 10 FPS）不是成果。
- 不要把开源库的功能写成团队原创；改动第三方库要在 `docs/DECISIONS.md` 记录。

## 4. 关键事实速查（细节见 docs/HARDWARE_PROTOCOL.md）
- 视频：`http://192.168.4.1:81/stream`（MJPEG，实测 320×240，约 6.6 帧/秒）
- 控制：`ws://192.168.4.1:2080/ws`，每条指令新建连接、发送、关闭
- 指令：`$1,0,0,0#` 前进 · `$2` 后退 · `$3` 左移 · `$4` 右移 · `$5` 左旋 · `$6` 右旋 · `$7` 停止（编码见 `src/search_car/protocol.py`）
- 电脑要连摄像头热点 `Yahboom_ESP32_WIFI`（无外网）。**FlClash 开着没关系，不要替用户退出它**：连着小车热点时，发往 192.168.4.1 的流量照常走 `en0`；被代理 TUN 截获都发生在电脑离开小车热点之后（热点没外网，macOS 会自动连回常用 WiFi；2026-11-30 每秒网络记录复现）。先关常用 WiFi 的「自动加入」；`route -n get 192.168.4.1` 应是 `en0`，走 `utun…` 时控制台拒绝巡检
- 官方固件没有超时停车和测距；本项目**固件 v3**（2026-11-30 烧录）：脉冲计时、超时停车、超声波急停（到达闸门开着时让位给到达距离）、避障巡航 `$M`、虚拟墙 `$V`、音量 `$S0~10`。WiFi 下小车**没有传感器数据回传**，`$T` 遥测只能拔摄像头线经 USB 看；开机前 5 s 是模式选择窗口，不收指令
- 摄像头同时只给**一个**连接发画面：上次没退干净的控制台（`pgrep -fl search_car.server`）会让新的等不到画面
- 每次真车搜索自动录像，并在 `captures/experiments/LOG.md` 记一行（`src/search_car/explog.py`；模拟器不记）。用户说「看实验总表」就读它
- 分析真车结果先复盘、别只读日志：`tools/replay.py all` 把录像和运行记录对齐，每轮出 `captures/replays/<录像名>/`（`summary.md` 数字、`keys.jpg` 关键时刻拼图可以直接看图、`timeline.png`）；录像同名 `.times` 是每帧时间
- 演示动画 `docs/viewer/demo.html` 只播放 `tools/export_demo.py` 导出的真实运行轨迹（模拟器里真跑 find.py，D-043）：改了巡检或找人偶的逻辑就重新导出，别在页面里手写算法
- 巡检设计与参数：`docs/PATROL.md`；改巡检逻辑后必须跑 `pytest tests/test_patrol.py`（仿真成功率断言）
- 找人偶的编排在 `src/search_car/roam.py`（只经控制台 HTTP，不碰巡检内部，D-040）；改它后跑 `pytest tests/test_roam.py` 和 `tools/find.py --mock --yes --stage 1/2/3`
- 有障碍物场地的导航：`docs/NAVIGATION_PLAN.md`、`src/search_car/nav/`；改导航后跑 `pytest tests/test_nav.py` 和 `tools/nav_eval.py`（20 个随机办公室，对比成功率、用时、碰撞）
- 换目标 / 模型 / 增强只改 `config/targets.json`（接口见 `docs/VISION_INTERFACE.md` §5），不要在巡检里写死目标；默认找什么只看 `src/search_car/targets.py` 的 `DEMO_TARGET`（现在 `mannequin-v6`，D-044 → D-048 → D-049）
- 演示权重 `models/mannequin-v6.pt` 不入库（新权重都不入库）：换电脑要拷，缺了 find.py / ready_check 会直接说；`mannequin-cv`（COCO「人」类）12-02 在家里认不出人偶、却把梯子认成人，只留作对照
- 补训练人偶权重后，必须拿振轩那 86 张留出测试图过一遍（D-049：只看自己家的录像，v4/v5 的退化被藏住了）
- 舵机限位 35°~145°（`link.py`）：扫描视点只能在这个范围里，`patrol/config.py` 的 `scan_window` 会把窗口挪进来（D-045）
- 声光提示：`docs/SIGNALS.md`；「到达」只能在真正到达时触发（D-007、D-012），改动时别破坏这个约束

## 5. 常用命令
```bash
./scripts/setup.sh                 # 创建 .venv 并安装 Python 依赖
.venv/bin/pytest                   # 单元测试
.venv/bin/ruff check .             # 静态检查
./scripts/build_firmware.sh        # 编译固件（不扫 ~/Documents 的库后几秒；见 HARDWARE_PROTOCOL）
PORT=$(ls /dev/cu.wchusbserial* | head -1) ./scripts/build_firmware.sh --upload   # 上传（先拔摄像头线！串口号会变）
./scripts/run_console.sh --mock    # 手机/电脑控制台（模拟器）；真机去掉 --mock，见 docs/APP.md
.venv/bin/python tools/calibrate_camera.py servo|rotate|detect   # 巡检标定（需控制台服务在跑）
.venv/bin/python tools/run_report.py   # 真车运行记录报告（captures/runs/），改巡检前先看它
.venv/bin/python tools/real_car_session.py --target bottle   # 一键真车测试（旧巡检；操作手册 docs/OPERATION.md）
.venv/bin/python tools/nav_eval.py   # 导航仿真评测
.venv/bin/python tools/find.py --stage 1   # 找人偶：唯一的指令（1 原地找 / 2 走着找 / 3 避障找，逻辑在 src/search_car/roam.py）
./scripts/run_search.sh                     # 同一套找人偶的网页版（自动模式「找人偶」面板：选阶段、填参数、开始、看状态；界面中文，操作见 docs/OPERATION.md）
.venv/bin/python tools/replay.py all       # 复盘：录像 + 运行记录对齐，出拼图 / 时间线 / 数字（不连车，逻辑在 src/search_car/replay.py）
.venv/bin/python tools/export_demo.py     # 演示动画的数据：模拟器里真跑 find.py 三个阶段（docs/viewer/demo.html 播放，约 4 分钟）
.venv/bin/python tools/offline_session.py   # 一键离线全测（方案 D，上车用；--mock --yes --quick 演练）
.venv/bin/python tools/ready_check.py       # 出发前：断网沙盒里查软件全套；--car 到现场查网络/摄像头/串口（docs/FIELD_CHECKLIST.md）
```

## 6. 工作完成时
- **所有改动都要留痕**：在 `docs/history/index.html`（项目全过程，给组员做展示用）底部的数据块里追加一条
  （`EVENTS` 时间线、`RUNS` 真车运行、`VERS` 算法换代、`GALLERY` 图片视频；误差清单 `ERRS` 在最后一段脚本（误差动画部分））。
  可以覆盖旧结论，但保留失败的尝试和当时的判断。图片压缩后放 `docs/history/media/`；视频不入库，放 `captures/recordings/mp4/`。
  改完运行 `tools/publish_history.sh` 重新发布到 Vercel（https://search-car-demo.vercel.app/history/）。
- 更新 `docs/PROJECT_STATUS.md` 中对应模块的状态、日期和证据（实测数字、日志路径），放进**同一个 PR**。
- 做了设计取舍就在 `docs/DECISIONS.md` 追加一条。
- 新增协议、引脚、踩坑信息写进 `docs/HARDWARE_PROTOCOL.md`。
- PR 描述写清：做了什么、怎么验证的、哪些没验证。

## 7. 分工（模块所有者）
见 `docs/TEAM.md`。改别人负责的模块前，先在 issue 或 PR 里 @ 对方；接口（`protocol.py`、命令对象）变更必须通知所有人。
