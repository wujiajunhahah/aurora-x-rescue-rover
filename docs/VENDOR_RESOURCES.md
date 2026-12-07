# 厂商资料

小车是亚博（Yahboom）的 Roboduino V2 麦轮套件。厂商的说明书、课程、示例代码、驱动、APP 和组装视频**版权归亚博**，
所以**不放进这个公开仓库**。需要时从下面的官方来源下载，解压到本地 `vendor/roboduino-v2/`（已在 `.gitignore` 里），
目录编号和官方资料包一致，文档里提到的路径就能对上。

## 官方来源
- 中文官网：https://www.yahboom.com/study/Roboduino-V2 ，说明书首页印有提取码 `roh8`，通过百度网盘下载完整资料包
- 英文官网：https://www.yahboom.net/study/Roboduino-V2
- WiFi 摄像头资料：http://www.yahboom.net/study/ROS-WiFi （多数内容是 ROS 版，本项目用的是 APP 版）
- YahboomCam APP：安卓 APK 在资料包 `apps/` 里，iOS 在 App Store 搜索 YahboomCam

## 资料包里我们用到的部分
| 资料包路径 | 用途 |
|---|---|
| `0.说明书/` | 物品清单、安装步骤、接线图 |
| `1.快速上手/` | 组装视频（约 3 分钟）、注意事项（TT 电机防断轴） |
| `2.环境搭建/` | CH340 串口驱动、Arduino IDE、编译上传 |
| `8.软件资源/小车代码/Multi_Functional_Control_Car` | 官方示例，是本项目固件 `firmware/car_wifi_control/` 的起点（之后几乎全部重写，见 `NOTICE.md`） |
| `8.软件资源/第三方库/` | 官方指定的 Arduino 库；本仓库 `arduino-libs/` 里是同版本的开源原版（各自带许可证） |
| `9.硬件资源/` | 原理图、Uno 引脚图、`Roboduino-V2接口说明.xlsx`、`WiFi摄像头通讯协议.xlsx` |
| `10.小车3D模型/Roboduino麦轮版.STEP` | 约 260 MB；展示页 01 页的旋转小车由它重新网格化 |

## 仓库里有的、不需要另外下载的
| 路径 | 内容 |
|---|---|
| `models/yolo26n.pt` | YOLO26n 预训练权重（Ultralytics 发布，AGPL-3.0；放进仓库是因为摄像头热点没有外网） |
| `arduino-libs/` | 固定版本的开源 Arduino 库（IRremote、Adafruit NeoPixel / BusIO / PWM Servo Driver） |
| `firmware/car_wifi_control/` | 本项目固件（v4） |
| `docs/HARDWARE_PROTOCOL.md` | 视频流、控制指令、引脚：官方文档没写电脑端接口，是从 APP 前端代码里读出来的（复现方法见该文档第 7 节） |

## 不在仓库、另外获取的
| 文件 | 获取 |
|---|---|
| Arduino IDE | https://www.arduino.cc/en/software ；只用命令行的话可以不装，见 `docs/SETUP.md` |
| 演示权重、数据集、真车录像 | 本仓库的 GitHub Release 附件，见 [`docs/ASSETS.md`](ASSETS.md) |
