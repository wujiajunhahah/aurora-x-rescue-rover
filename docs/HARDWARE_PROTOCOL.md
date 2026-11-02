# 硬件与协议事实

来源标记：**[实测]** 在本项目硬件上测过；**[代码]** 来自官方 APP/固件源码，未必实测；**[文档]** 来自官方资料。

## 1. 硬件
- Yahboom Roboduino V2：Arduino Uno + UNO 机器人驱动板（拓展板）+ 4 个 TT 电机 + 麦克纳姆轮。
- WiFi 摄像头：ESP32-S3 + 200 万像素摄像头，通过串口接拓展板（占用 Uno 的 RX0/TX0）。**[文档]**
- 超声波：TRIG=11，ECHO=12（Uno 引脚），`pulseIn` 测距，cm。**[代码]**
- 电机经 I2C 驱动芯片控制（地址 0x40，PWM 50 Hz）：L1=11/10，L2=8/9，R1=13/12，R2=15/14。速度 -255~255。**[代码]**
- 舵机（摄像头云台）B 通道，固件限位 35°~145°。**[代码]**
- TT 电机塑料轴易断：搬运托底盘，不要提轮子。**[文档]**

## 2. 网络
| 项 | 值 | 来源 |
|---|---|---|
| 摄像头热点 | `Yahboom_ESP32_WIFI`，出厂无密码，IP 固定 `192.168.4.1` | [文档] |
| 视频流 | `http://192.168.4.1:81/stream`，MJPEG，320×240，约 6.6 fps | [实测] |
| 控制通道 | `ws://192.168.4.1:2080/ws`，每条指令新建连接→发送→关闭 | [代码] APP 前端 |

电脑连热点后没有外网。开着代理软件的 TUN 模式时，去往 192.168.4.1 的流量会被截获，
表现为所有端口都「开着」但无响应；测试前关掉 TUN，并用 `ifconfig en0` 确认地址是 `192.168.4.x`。
macOS 会自动切回有网的 WiFi，测试前关掉家里网络的「自动加入」。

## 3. 控制指令（电脑 → 摄像头 → Uno 串口，115200）
| 指令 | 含义 | 固件枚举 |
|---|---|---|
| `$1,0,0,0#` | 前进 | FORWARD |
| `$2,0,0,0#` | 后退 | BACKWARD |
| `$3,0,0,0#` | 左移（平移） | LEFT |
| `$4,0,0,0#` | 右移（平移） | RIGHT |
| `$5,0,0,0#` | 左旋 | LEFT_ROTATE |
| `$6,0,0,0#` | 右旋 | RIGHT_ROTATE |
| `$7,0,0,0#` | 停止（固件 default 分支） | — |
| `$B090#` | 舵机 B 转到 90° | — |
| `@vflip:1@` `@mirror:1@` | 摄像头画面翻转/镜像（发给摄像头本身） | — |

- 状态：手机 APP 用同一协议遥控**已验证正常**；电脑端直接发送**未验证**（见 PROJECT_STATUS）。
- 官方固件速度固定（`iCarSpeed = 75`），只在状态**变化**时才更新电机：重复发同一指令没有效果，也**没有超时**。
- 编码实现：`src/search_car/protocol.py`。

## 4. 开机模式
固件启动后 RGB 灯白色 = WiFi 遥控模式（默认，等 5 秒再发指令）；按 K1 切到红色 = 红外遥控模式。
Reset 键重启。

## 5. 上传固件
- **先拔掉摄像头的串口线**，否则 avrdude 报 `programmer is not responding`（已踩过）。
- Mac 上串口是 `/dev/cu.wchusbserial*`（CH340，驱动已装）。
- 上传后断电，接回摄像头，再上电。

## 6. 踩坑清单
1. 摄像头与 USB 共用串口 → 上传前必拔线。
2. `~/Documents` 若被云同步，arduino-cli 读库头文件会超时 → 库放仓库内（`arduino-libs/`），编译用 `--library` 指定。
3. `arduino-cli` 每次启动要加载 ESP32 平台，约 100 秒，属正常，命令放后台跑。
4. 官方库版本：PWM Servo Driver 3.0.2、IRremote 4.3.1、BusIO 1.16.0、NeoPixel 1.12.2；其他版本未验证。
5. 摄像头热点无外网 → 演示全程本地运行，不依赖云端。

## 7. 如何复现「从 APP 得到接口」
官方文档没有公开电脑端接口。`yahboomcam.apk` 是网页打包的应用，接口在它的前端 JS 里（只读代码，不改动 APP）。
```bash
mkdir /tmp/yb_apk && unzip -q vendor/roboduino-v2/apps/yahboomcam.apk -d /tmp/yb_apk
cd /tmp/yb_apk/assets/apps/H5E095020/www/public/js
grep -o -E '.{0,40}(/stream|/ws`|\$[0-9],0,0,0#|camport|ctrport).{0,60}' index-XuC6ZVf_.js | head
```
可见：视频 `http://<ip>:<camport=81>/stream`；控制 `ws://<ip>:<ctrport=2080>/ws`；按钮对应 `$1,0,0,0#` 等指令；
镜像/翻转为 `@vflip:1@`、`@mirror:1@`。固件侧的对应关系见 `firmware/car_wifi_control/car_wifi_control.ino` 里的 `OmniDirectionalCar` 枚举和 `setCarMove`。
