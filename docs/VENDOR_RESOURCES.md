# 厂商资料与获取方式

厂商资料有版权且体积大，不放进仓库。需要时自行下载到本地的 `vendor/` 目录（已被 `.gitignore` 排除）。

| 资料 | 获取 |
|---|---|
| Roboduino V2 官方资料（说明书、课程 PDF、示例代码、接口表、3D 模型、软件工具） | 官网 https://www.yahboom.com/study/Roboduino-V2 ，说明书首页印有提取码 `roh8`，通过百度网盘下载 |
| 英文官网 | https://www.yahboom.net/study/Roboduino-V2 |
| WiFi 摄像头资料 | http://www.yahboom.net/study/ROS-WiFi （注意其中大部分是 ROS 版，本项目用的是 APP 版） |
| YahboomCam 手机 APP | 说明书二维码或应用商店搜索 YahboomCam |

仓库里已有、可以直接用的：
- `firmware/car_wifi_control/car_wifi_control.ino`：来自官方 `Multi_Functional_Control_Car.ino`，作为固件起点（改动记在 `DECISIONS.md`）。
- `arduino-libs/`：官方课程指定版本的开源库（BSD/MIT 类许可证，各目录内有 LICENSE）。

官方课程里值得看的：
- `3.小车基础课程/11.WIFI摄像头配置`：摄像头串口配置指令（出厂设置无需改）。
- `9.硬件资源/Roboduino-V2接口说明.xlsx`：引脚表。
- `9.硬件资源/WiFi摄像头通讯协议.xlsx`：串口帧格式。
