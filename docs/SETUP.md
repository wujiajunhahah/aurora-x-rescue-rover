# 环境搭建

已在 macOS（Apple Silicon）上验证。Windows 组员需自行替换串口名和 venv 路径，遇到的差异请补进本文。

## 1. 电脑端 Python
```bash
./scripts/setup.sh                 # 创建 .venv 并安装 requirements.txt
.venv/bin/pytest && .venv/bin/ruff check .
```
- Python 3.10+。Mac 上 PyTorch 可用 `device="mps"`，实测 YOLO26n 约 19.5 ms/帧（640×480）。
- 权重 `models/yolo26n.pt` 已在仓库里（摄像头热点没有外网，不要依赖自动下载）。

## 2. Arduino 固件
需要：`arduino-cli`（Mac：`brew install arduino-cli`）和 `arduino:avr` 核心（`arduino-cli core install arduino:avr` 需要联网，在连摄像头热点之前做）。
串口驱动（CH340）：Windows 用 `vendor/roboduino-v2/8.软件资源/软件工具/CH341SER.EXE`（打包在同目录 zip 里，安装步骤见 `2.环境搭建/01.串口驱动安装`）；Mac 上插线后 `ls /dev/cu.*` 能看到 `cu.usbserial-*` 就不用装，装了 WCH 的 CH34x 驱动会多出 `cu.wchusbserial*`（本项目 Mac 两者都有，上传用 `cu.wchusbserial*`）。驱动官方来源是沁恒 WCH 官网，未放进仓库。
```bash
arduino-cli core install arduino:avr
./scripts/build_firmware.sh                       # 只编译
```
- `arduino-cli` 每次启动要加载其他平台，约 100 秒，属正常。
- 编译脚本固定使用 `arduino-libs/` 里的库版本，不要改用本机全局库。

### 上传（会改写小车程序，请先确认）
1. **拔掉 WiFi 摄像头的串口线。**
2. Type-B 线连电脑，查串口：`ls /dev/cu.*`，Mac 上形如 `/dev/cu.wchusbserial140`（需 CH340 驱动）。
3. 上传：
   ```bash
   PORT=$(ls /dev/cu.wchusbserial* | head -1) ./scripts/build_firmware.sh --upload
   ```
4. 断电，接回摄像头，再上电；等 5 秒，RGB 灯白色表示 WiFi 遥控模式。

## 3. 连接小车做电脑端测试
1. 电脑连 WiFi `Yahboom_ESP32_WIFI`（无密码，无外网）；关闭家里网络的「自动加入」。
2. 代理软件（FlClash）开着没关系，但电脑要一直连着小车热点：`ifconfig en0 | grep inet` 应看到 `192.168.4.x`，`route -n get 192.168.4.1` 应是 `en0`（2026-11-30 查明，被截获都发生在电脑离开热点之后）。
3. 只看视频时，启动摄像头预览：
   ```bash
   .venv/bin/python tools/preview_camera.py
   ```
   预览默认同时校正上下和左右方向（将画面旋转 180°）。摄像头原始方向已正确时，加 `--no-flip`。预览窗口中按 Q 或 Esc 退出。
   默认连接视频后会向摄像头水平舵机发送一次 90° 回中指令，随后只显示画面。云台没有角度回传，请对照车头确认；需要保留当前角度时加 `--no-center`。直行和停车可在手机 YahboomCam 的方向控制区操作。
   要测试人偶，使用 `.venv/bin/python tools/preview_camera.py --person` 加载本地 YOLO26n 权重。让人偶全身入镜，操作人员退出画面，观察标为 `person` 的框是否落在人偶上。左上角显示当前帧的检测数量。
   早期CLAHE与锐化对照使用 `.venv/bin/python tools/preview_camera.py --compare`。固定mannequin-114参数的实时对照使用第5节入口。左侧 Raw 和右侧 Enhanced 来自同一帧，两侧分别检测。终端每 30 帧分别统计出现 person 框的帧数。固定车和人偶，核对框的位置和稳定性，再移走人偶观察空场误检。
   采集装膜原片时运行 `.venv/bin/python tools/preview_camera.py --record`。终端打印录像路径后即可用手机YahboomCam操控直行，在地面预先量好的 20 cm 处手动停车，再按预览窗口的 Q 结束录像。文件保存在 `captures/raw-*.avi`，只做方向校正，以 FFV1 无损编码保存，按固定 6.6 fps 回放。
4. 车轮架空，运行探测脚本（会让小车短促动一下，手放电源开关上）：
   ```bash
   .venv/bin/python tools/probe_car.py --move      # 不加 --move 只测视频和停车指令
   ```
   脚本会等到电脑连上热点后自动开始，结果写入 `captures/probe_log.txt`。

## 4. 手机 APP 验证小车本身
装 YahboomCam，连热点，IP 填 `192.168.4.1`。APP 能遥控说明小车和固件没问题，问题就在电脑端。

## 5. 固定参数的实时双画面对照

电脑连接 `Yahboom_ESP32_WIFI` 后（FlClash 开着没关系，先关掉常用 WiFi 的自动加入），在项目根目录运行：

```bash
.venv/bin/python tools/preview_live_compare.py
```

窗口左侧为原画加 YOLO26n，右侧为 `mannequin-114` 增强加 YOLO26n，两侧使用同一张源帧。固定参数为局部高斯 σ=10、增益30、中灰128、分母偏置3、缩放0.65、左右补边60和上下补边35、填充114。原画输入尺寸参数640，增强输入尺寸参数320，两侧CPU推理，阈值0.25。顶部显示配置与框数、分数，底部显示双路处理耗时和从本机读到该帧至显示前的时间。后者未包含摄像头及网络内部缓冲延迟。

后台持续读取视频，推理取最新帧。超过5秒未收到新画面会退出。默认校正180°方向，原始方向已正确时加 `--no-flip`。Q、Esc或关闭窗口退出。本工具仅接收视频，摄像头方向由用户事先摆好。

## 6. 本地视频循环检测预览

运行 `.venv/bin/python tools/check_person_videos.py --loop /完整路径/视频.avi`，
窗口按照文件帧率循环播放并显示 YOLO26n 的 person 框，按 Q 或 Esc 或关闭窗口退出。
默认阈值 0.25，可加 `--conf 0.10` 调整。此模式仅显示检测画面。

## 7. 手动可视化增强调参

运行 `.venv/bin/python tools/tune_enhancement.py /完整路径/视频.avi`。
启动后暂停在首帧，左侧 Raw、右侧 Enhanced 分别用同一个 YOLO 模型检测，
初始 CLAHE、锐化与去模糊 sigma 为 0。CLAHE 滑条值除以 10 为 clipLimit，网格固定 8×8；
Sharpen 值除以 100 为锐化增益，高斯 sigma 固定 1.0。任一滑条为 0 时关闭该项。
先保存初始对照，单独调整 CLAHE，再单独调整锐化，最后组合。
每次保持 YOLO 阈值不变，核对检测框是否落在人偶上。

- Frame 滑条选择帧（从 0 编号）。
- C 暂停并输入 CLAHE 实际数值（例如 6.0），H 输入锐化增益（例如 0.5）。回车应用，Esc 取消，退格删除。输入值按 CLAHE 0.1、锐化 0.01 的精度取整；超过初始上限时自动扩大滑条范围。
- D 输入高斯模糊模型 sigma（0 关闭，范围 0～10，单位为原片像素），N 输入维纳正则项 K（0.0001～1）。K 初始为 0.01，较大值通常抑制放大噪声，也会减弱恢复强度。处理顺序为去模糊、CLAHE、锐化。高斯模型对模糊膜的适配程度待验证。
- 空格切换播放和暂停，播放到结尾自动循环。
- 启动后自动建立 `runs/manual-tuning-*/`，记录实际处理过的每个状态和视频帧。暂停且参数未变时复用结果。文件包括源片及权重哈希、环境和设置的 `session.json`、完整事件 `events.jsonl` 和方便查阅的 `summary.csv`。循环重播或重新调参会再次记录同一帧，统计时需结合参数和帧号去重。
- 每帧保存时间、全部增强参数、阈值、框坐标与分数、两侧最大返回分数及差值、同帧上次参数对应的增强侧最大分数变化、耗时及亮度均值与标准差。无框时分数和差值留空，最高分数比较是否对应同一目标需人工核对。
- 1/2/3 分别标记当前增强侧为正确目标、误检、漏检，并暂停视频。未按键时为未判定。CSV 的 type 区分 frame 与 review，review 行通过 event 编号关联原帧。这些标记用于当前帧，连续正确检出和漏检指标需要完整逐帧核对。
- S 手动保存当前对照 PNG 与完整参数 JSON，终端打印路径。操作者也可自行把截图暂存到文档中，自动数值日志持续保存。
- Q/Esc 或关闭窗口退出。

记录每次尝试的参数、是否正确框中人偶，以及颗粒或亮边等画面变化。
选出候选参数后再播放整段，检查连续帧的框是否稳定。

去模糊第一轮可固定 CLAHE=0、锐化=0、阈值=0.25，K=0.03，
依次尝试 sigma=0、1.0、1.5、2.0。以上为候选试验值，先观察同帧人偶轮廓和框的位置，再播放整段验证连续性。

固定增强预设的完整参数、验证条件、试验结果和图文资料见 [视觉实验记录](VISION_EXPERIMENTS.md)。
