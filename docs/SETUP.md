# 环境搭建

已在 macOS（Apple Silicon）上验证。Windows 组员需自行替换串口名和 venv 路径，遇到的差异请补进本文。

## 1. 电脑端 Python
```bash
./scripts/setup.sh                 # 创建 .venv 并安装 requirements.txt
.venv/bin/pytest && .venv/bin/ruff check .
```
- Python 3.10+。Mac 上 PyTorch 可用 `device="mps"`，实测 YOLO26n 约 19.5 ms/帧（640×480）。
- 权重 `yolo26n.pt` 首次使用时由 ultralytics 自动下载到当前目录；放在 `models/`（不入库）。

## 2. Arduino 固件
需要：`arduino-cli`（`brew install arduino-cli`）和 `arduino:avr` 核心。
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
   PORT=/dev/cu.wchusbserial140 ./scripts/build_firmware.sh --upload
   ```
4. 断电，接回摄像头，再上电；等 5 秒，RGB 灯白色表示 WiFi 遥控模式。

## 3. 连接小车做电脑端测试
1. 电脑连 WiFi `Yahboom_ESP32_WIFI`（无密码，无外网）；关闭家里网络的「自动加入」。
2. 关闭代理软件的 TUN 模式；`ifconfig en0 | grep inet` 应看到 `192.168.4.x`。
3. 车轮架空，运行探测脚本（会让小车短促动一下，手放电源开关上）：
   ```bash
   .venv/bin/python tools/probe_car.py --move      # 不加 --move 只测视频和停车指令
   ```
   脚本会等到电脑连上热点后自动开始，结果写入 `captures/probe_log.txt`。

## 4. 手机 APP 验证小车本身
装 YahboomCam，连热点，IP 填 `192.168.4.1`。APP 能遥控说明小车和固件没问题，问题就在电脑端。
