# 厂商资料

团队成员只需要这个仓库就能开工：官方资料已放进 `vendor/roboduino-v2/`（目录编号与官方一致），
**仅限项目组内部使用，不要把仓库改成公开。**

| 路径 | 内容 |
|---|---|
| `vendor/roboduino-v2/0.说明书/` | 说明书图片（物品清单、安装步骤、接线图） |
| `vendor/roboduino-v2/1.快速上手/` | 组装视频（约 3 分钟）、遥控小车、常见问题、注意事项（TT 电机防断轴） |
| `vendor/roboduino-v2/2.环境搭建/` | 串口驱动、Arduino IDE 安装与使用、第三方库、编译上传 |
| `vendor/roboduino-v2/3.小车基础课程/` ~ `7.AI视觉玩法/` | 各课程 PDF（RGB、串口、按键、舵机、电机、超声波、巡线、红外、WiFi 摄像头配置；运动控制；综合玩法；AI 视觉） |
| `vendor/roboduino-v2/8.软件资源/小车代码/` | 官方全部示例代码（`Multi_Functional_Control_Car` 是我们固件的起点） |
| `vendor/roboduino-v2/8.软件资源/软件工具/` | Windows 版 CH340 串口驱动 `CH341SER.zip`（里面是 EXE，Mac 不适用）、串口助手 UartAssist（Windows） |
| `vendor/roboduino-v2/8.软件资源/第三方库/` | 官方指定的 Arduino 库 zip（已解压的开源版本在仓库根的 `arduino-libs/`） |
| `vendor/roboduino-v2/9.硬件资源/` | 原理图、Uno 引脚图、`Roboduino-V2接口说明.xlsx`、`WiFi摄像头通讯协议.xlsx` |
| `vendor/roboduino-v2/apps/yahboomcam.apk` | YahboomCam 安卓 APP（iOS 在 App Store 搜索 YahboomCam） |
| `models/yolo26n.pt` | YOLO26n 预训练权重（Ultralytics 发布，AGPL-3.0；放进仓库是因为摄像头热点没有外网） |

## 没有放进仓库的（单文件超过 GitHub 100 MB 限制，或可另行下载）
| 文件 | 获取 |
|---|---|
| 小车 3D 模型 `Roboduino麦轮版.STEP`（约 260 MB） | 官方资料包 `10.小车3D模型`；需要时向吴嘉俊要 |
| Arduino IDE 安装包（Windows 版约 150 MB） | https://www.arduino.cc/en/software ；只用命令行的话可以不装，见 `docs/SETUP.md` |

## 官方资料原始来源
- 官网：https://www.yahboom.com/study/Roboduino-V2 ，说明书首页印有提取码 `roh8`，通过百度网盘下载
- 英文官网：https://www.yahboom.net/study/Roboduino-V2
- WiFi 摄像头资料：http://www.yahboom.net/study/ROS-WiFi （多数内容是 ROS 版，本项目用的是 APP 版）

## 本项目没有的官方信息
官方文档没有公开电脑端读视频流和发控制指令的接口。`docs/HARDWARE_PROTOCOL.md` 里的接口是从 `yahboomcam.apk` 的前端代码得来的，
复现方法见该文档第 7 节。
