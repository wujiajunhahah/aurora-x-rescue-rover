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
   PORT=/dev/cu.wchusbserial140 ./scripts/build_firmware.sh --upload
   ```
4. 断电，接回摄像头，再上电；等 5 秒，RGB 灯白色表示 WiFi 遥控模式。

## 3. 连接小车做电脑端测试
1. 电脑连 WiFi `Yahboom_ESP32_WIFI`（无密码，无外网）；关闭家里网络的「自动加入」。
2. 关闭代理软件的 TUN 模式；`ifconfig en0 | grep inet` 应看到 `192.168.4.x`。
3. 只看视频时，启动摄像头预览：
   ```bash
   .venv/bin/python tools/preview_camera.py
   ```
   预览默认同时校正上下和左右方向（将画面旋转 180°）。摄像头原始方向已正确时，加 `--no-flip`。预览窗口中按 Q 或 Esc 退出。
4. 车轮架空，运行探测脚本（会让小车短促动一下，手放电源开关上）：
   ```bash
   .venv/bin/python tools/probe_car.py --move      # 不加 --move 只测视频和停车指令
   ```
   脚本会等到电脑连上热点后自动开始，结果写入 `captures/probe_log.txt`。

## 4. 手机 APP 验证小车本身
装 YahboomCam，连热点，IP 填 `192.168.4.1`。APP 能遥控说明小车和固件没问题，问题就在电脑端。
