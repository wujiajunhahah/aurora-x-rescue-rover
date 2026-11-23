# 实验：小车自己找到乌龙茶瓶并停在它面前

完整流程：扫描 → 确认 → 转身对准 → 靠近 → 停车。全程静音（固件默认静音，控制台每 5 s 重发 `$S0#`）。
检测用预训练 YOLO26n 的 bottle 类（`--target bottle`），没有专门训练乌龙茶模型。

连上小车热点后电脑没有外网，以下步骤都在本机完成，不需要联网。

## 0. 准备（还有网的时候）
- 场地：地面平整，小车四周至少留出 1.5 m 空地，没有台阶和桌沿。
- 瓶子：竖着放，离小车 **0.5~1 m**（检测距离上限约 1.2 m）。背景尽量简单，附近不要放其他瓶子。
- 摄像头串口线插回 J19，打开电池开关，RGB 灯应为**白色**（红色＝误进了红外模式，断电重开，开机 5 秒内别碰按键）。
- 关掉 FlClash 的 TUN 模式。

## 1. 启动控制台
1. 电脑 WiFi 连 `Yahboom_ESP32_WIFI`。
2. 终端：
   ```bash
   cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
   ./scripts/run_console.sh --target bottle
   ```
3. 浏览器打开 <http://localhost:8080>，应能看到摄像头画面，Detector 显示 `yolo26n · bottle @ 640`。

## 2. 先架空车轮检查方向（第一次跑新固件必须做）
把小车垫起来让轮子悬空，在控制台点一下短按（nudge）：前进、左转、右转各一次。
确认 **前进是往摄像头方向转、右转是向右**。方向不对就停，别进入下一步。

## 3. 标定（画面翻转后必须重做）
画面默认转正 180°（`config/camera.json`）。控制台开着，另开一个终端：
```bash
cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
../.venv/bin/python tools/calibrate_camera.py servo    # 车不动：视场角 + 舵机方向
../.venv/bin/python tools/calibrate_camera.py rotate   # 车原地小转 5 下：转速 + 转向方向
```
摄像头对着有纹理的场景（2 m 外）。结果写入 `config/patrol.json`，**重启控制台**后生效。
不做 rotate 标定也行：巡检第一次确认目标后会小转 12° 自检方向，反了自动纠正（日志里会写 Turn direction …）。

## 4. 开始实验
1. 小车放回地面，瓶子放在前方 0.5~1 m、偏一点角度（例如左前方 30°）。
2. 建议先点 Capture → Record 录像（以后训练乌龙茶模型要用）。
3. 切到 Patrol 模式，点 Start。
4. 预期：舵机左右扫 → 出现框后停下确认（8 帧内 3 帧）→ 车身小转 12° 自检方向 → 转向瓶子 → 一步一步前进 → 瓶子占画面约 85% 高度（约 30 cm）时停车，状态 Arrived。

## 5. 随时停车
- 控制台的 **E-STOP** 按钮；
- 终端按 `Ctrl+C`（会发停车指令后退出）；
- 最后手段：关电池开关。

## 6. 记下来（回到有网的地方后发给我）
- 每次的结果：Arrived / Not found / Aborted，停车时离瓶子多远（尺子量）。
- 终端的输出和控制台 Log 页的内容。
- 录像在 `captures/recordings/`。

## 已知限制
- 瓶子窄，超声波可能测不到，所以到达主要靠画面里框的高度判断；固件 15 cm 急停仍兜底。
- 原地转速、视场角没在真车上标定过；仿真里转速误差 ±20% 仍能对准。
- 远于约 1.2 m 时瓶子在 320×240 画面里太小，检测不到。
