# 新人接手指南

团队日常开发使用 `dev` 集成分支。本页于 2026-11-30 核对，最新实车进展见[项目状态](PROJECT_STATUS.md)，第三轮人偶检测结果、权重和数据集见[实验报告](reports/mannequin-v3-20261130/README.md)。

## 先认识项目

摄像头贴膜后，人偶的轮廓和背景更难分开。电脑取得摄像头视频，分别让原画和增强画面经过YOLO，比较正确目标框、漏检、误框和连续性。选出的预设已经接进巡检目标`mannequin-cv`。小车根据视觉结果搜索、对准、接近，停车由当前巡检与固件共同实现，具体到达逻辑见 [PATROL.md](PATROL.md)。

实物为Roboduino V2。早期计划中的Zeus Car、颜色块、ArUco和水瓶示意分别是历史平台或阶段目标。接线与协议使用 [HARDWARE_PROTOCOL.md](HARDWARE_PROTOCOL.md)，最终演示围绕人偶搜索。瓶子和人偶试验各自保留条件与结果。

## 推荐阅读顺序

1. [项目状态](PROJECT_STATUS.md)，先看模块状态和未解决问题。
2. [视觉实验](VISION_EXPERIMENTS.md)，理解为什么选固定参数，以及114、126等录像的差异。
3. [数据与素材](DATA.md)，取得五段原片、对照录像、数值日志和截图。
4. [架构](ARCHITECTURE.md)，按实际文件找到视觉、取流、巡检和固件。
5. [控制台](APP.md)、[识别接口](VISION_INTERFACE.md)，了解组装方式。
6. [展示交接](reports/视觉展示交接.md)与[全过程](history/index.html)，准备PPT、剪辑和讲解。
7. [协作流程](WORKFLOW.md)，了解分支、PR和评审。

## 安装与检查

在有外网时安装Python 3.10+、Git并克隆仓库，私有仓库需要组员访问权限。

```bash
git clone --branch dev https://github.com/wujiajunhahah/low-visibility-search-car.git
cd low-visibility-search-car
./scripts/setup.sh
.venv/bin/pytest -q
.venv/bin/ruff check .
```

Windows PowerShell可用以下路径创建环境和检查，后续命令将`.venv/bin/python`替换为`.venv\Scripts\python.exe`。当前验证平台为Apple Silicon macOS，Windows实车运行仍待组员确认。

```powershell
py -3 -m venv .venv
.venv\Scripts\python.exe -m pip install -r requirements.txt pytest ruff
.venv\Scripts\python.exe -m pytest -q
.venv\Scripts\python.exe -m ruff check .
```

## 先看效果再改代码

### 离线视觉实验

打开 [技术图解版](https://vision-car-lab-114-126.gimson.chatgpt.site)，先播放114与126的完整对照。展开手动参数截图，查看误检和失败方法。该页下载区提供五段AVI与逐帧CSV。

将原片保存在任意本地目录，把下列占位路径替换为实际文件路径。

```bash
.venv/bin/python tools/check_person_videos.py "/你的素材目录/rec_20261126_140114.avi" --loop --compare --preset mannequin-114 --conf 0.25
```

左右分别显示原画和增强检测。顶部列出完整参数，Q或Esc退出。看126时替换文件名。批处理导出的摘要统计“出现person框”的帧数，正确身份需结合框位置和人工复核。114原始逐帧IoU评分和配置摘要见 [数值证据](reports/vision-20261126/README.md)。

手动实验入口如下，详细快捷键和自动日志字段见 [SETUP.md](SETUP.md)。

```bash
.venv/bin/python tools/tune_enhancement.py "/你的素材目录/rec_20261126_140114.avi"
```

### 模拟控制台

Mac/Linux运行下列命令后，打开终端打印的网址。

```bash
./scripts/run_console.sh --mock --target mannequin-v6
```

Windows等价入口如下。

```powershell
$env:PYTHONPATH = "src"
.venv\Scripts\python.exe -m search_car.server --mock --target mannequin-v6
```

模拟模式用于熟悉操作和状态变化，其画面、距离与成功率属于模拟条件。实际测试依据来自全过程中的真车运行记录。

### 真实摄像头双画面

电脑连接`Yahboom_ESP32_WIFI`（FlClash 开着没关系，先关掉常用 WiFi 的自动加入），镜头摆正后运行。

```bash
.venv/bin/python tools/preview_live_compare.py
```

该入口仅接收视频。后台持续读流，推理取最新帧，左右检测同一张画面。完整参数对应`src/search_car/enhance.py`的`mannequin_114_input`。断流会报错退出，按Q或Esc退出。

### 整车巡检

先看 [APP.md](APP.md) 的最快上手和 [PATROL.md](PATROL.md)。`--target mannequin-v6`（默认）是贴膜人偶：固定增强 + 专用人偶权重，权重 `models/mannequin-v6.pt` 不入库，换电脑要拷；`--target mannequin-cv`是同一套增强配 COCO「人」类，留作对照；`--target mannequin`为原画人偶，操作见 [OPERATION.md](OPERATION.md)，瓶子相关试验见 [archive/EXPERIMENT_OOLONG.md](archive/EXPERIMENT_OOLONG.md)。运行涉及运动前核对固件、安全状态与场地，新的运动代码首次架空车轮测试。固件v2含保护逻辑，其各项独立实车验收见项目状态。

## 后续视觉工作怎样接续

当前建议先冻结已选CV参数，记录扫描、停稳、靠近及空场全过程，统计正确发现、误报、丢失和停车。按这些结果决定是否调整确认规则或微调人偶模型。讨论中的“最近5个新帧有3次同目标命中”是候选评估规则，其对126离线记录在第22帧首次满足计数条件；实车应用还要检查位置关联和帧间时间。它尚待独立试验。

后续训练应覆盖贴膜、远近、角度、背景、运动与无目标场景，按拍摄片段拆分训练/验证/测试。当前已有`tools/autolabel.py`与`tools/train_target.py`，训练产物和数据位置遵守 [DATA.md](DATA.md)。新模型完成独立评估后再改目标配置。

## 保存记录和交付

每次开发更新项目状态、全过程时间线，并保留失败结果。新设计写进决策记录，新增硬件事实写进硬件协议。修改推送到个人功能分支，通过目标为`dev`的PR评审。代码和报告从仓库读取，媒体从素材入口获取。
