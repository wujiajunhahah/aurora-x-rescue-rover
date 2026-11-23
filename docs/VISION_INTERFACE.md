# 识别模块对接说明（给视觉同学）

运动控制（扫描、对准、靠近、停车）已经能跑，现在用的是一个**临时基线检测器**：预训练 YOLO26n，原图直接推理，
没有增强、没有微调。识别模块只要实现下面这个接口，就能替换基线，巡检代码不用改。

负责人：识别 Guo Zhenxuan；运动控制 Wu Jiajun。接口字段要改，先在 issue 里 @ 对方。

## 1. 接口（`src/search_car/vision.py`）

```python
class Detector(Protocol):
    name: str                                         # 显示在控制台上，例如 "yolo26n · person @ 640"
    def detect(self, frame_bgr) -> list[Detection]: ...

@dataclass
class Detection:            # src/search_car/patrol.py
    cx: float               # 框中心 x，0~1（画面左 → 右）
    cy: float               # 框中心 y，0~1（画面上 → 下）
    w: float                # 框宽，占画面宽度的比例
    h: float                # 框高，占画面高度的比例
    conf: float             # 0~1
    label: str = "person"
```

- 输入：`frame_bgr` 是 OpenCV 的 BGR `numpy` 数组，**320×240**，已经转正（摄像头装反了，服务端按 `config/camera.json` 转 180°）。
- 输出：画面里所有可能的目标，**不用自己做阈值筛选**。返回 conf ≥ 0.2 的框即可，取舍由巡检做：
  扫描时 `min_conf`（人 0.45 / 瓶子 0.35），确认之后跟踪用 `track_conf` 0.25。
- 只返回目标类别（人 / 人偶 / 瓶子），不要混入其他类别。
- 坐标一律归一化，不要用像素。

## 2. 巡检怎么用这些字段（决定了哪些字段必须准）

| 字段 | 用途 | 精度要求 |
|---|---|---|
| `cx` | 方位 = 舵机角度 + (cx − 0.5) × 64.4°（视场角） | **最重要**。cx 偏 0.01 ≈ 0.6°；对准死区 ±6° |
| `w` / `h` | 判断远近：人用框宽，瓶子用框高 | 稳定比绝对准重要，框忽大忽小会让步长乱跳 |
| `conf` | 扫描门槛 / 跟踪门槛 | 同一目标连续帧之间别跳太大 |
| 连续帧 | 8 帧内 3 帧检到才算确认；跟踪时连续 6 帧检不到算丢失 | 单帧检出率越高越好（见第 4 节） |

## 3. 运行环境与时间预算
- 摄像头约 **6.6 帧/秒**（每帧 150 ms）。检测线程只处理最新一帧，算不过来会丢帧，不会积压。
- 基线（YOLO26n，`imgsz=640`，Mac MPS）：**约 24 ms/帧**（2026-11-23 实测，随机图，10 次平均）。
  增强 + 检测合计控制在 **100 ms 以内**，否则有效帧率会下降、对准变慢。
- 设备：`mps`（Mac）或 `cpu`，别写死 `cuda`。

## 4. 验收指标（换上新检测器前请给出这几个数）
在小车摄像头画面上（不是手机照片），目标放在 0.5 m、1 m、2 m 三个距离：
1. **单帧检出率**：目标在画面里时，多少帧检到了。巡检的 `detect_prob` 按它来设（每个视点看几帧由它决定）。
2. **误检**：没有目标时，平均每帧几个框。
3. **cx 抖动**：目标不动时，cx 的标准差。
4. **耗时**：增强 + 检测，每帧多少 ms。

可以直接用标定工具测 1（控制台开着，目标放在 1~3 m）：
```bash
../.venv/bin/python tools/calibrate_camera.py detect
```

## 5. 接进来的方法
1. 在 `vision.py` 里写一个类，实现 `name` 和 `detect()`。增强（CLAHE 等）放在 `detect()` 里面，先增强再检测。
2. 在 `server.py` 里 `make = lambda: YoloDetector(target)` 这一行换成你的类，或在 `TARGETS` 里加一项。
3. 启动并看画面上的框：
   ```bash
   cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car"
   ./scripts/run_console.sh --target person            # 真车（电脑连小车热点，关掉代理的 TUN）
   ./scripts/run_console.sh --mock                     # 没有车：模拟器（用模拟检测，不跑你的模型）
   ```
4. 跑测试：`PYTHONPATH=src ../.venv/bin/python -m pytest -q`（巡检逻辑的仿真，不依赖模型）。

离线调试不需要车：控制台 Capture → Record 录下的视频在 `captures/recordings/*.avi`（不进仓库，向 Wu Jiajun 要），
逐帧读出来调用 `detect()` 就能算第 4 节的指标。

## 6. 现在要先回答的问题：人偶认不认得出来？
最终演示的目标是**木质关节人偶**（约 44 cm 高）。顺序：
1. **真人**：`--target person`，人站在小车前 1~3 m，看控制台上有没有 `person` 框。预训练 COCO 里有 person 类，预期能检到。
2. **人偶**：同样 `--target person`，人偶放在 0.5~1.5 m。
   - 检得到、检出率够（第 4 节）→ **不用训练**，直接用预训练 person 类。
   - 检不到或很不稳 → 自己做数据：用小车录人偶视频（不同距离、角度、背景，再录一些没有人偶的画面当负样本），
     `tools/autolabel.py --cls 0` 先用 person 类自动标，检不到的帧要手工补框，再 `tools/train_target.py --name doll` 微调，
     得到 `models/doll.pt`，在 `TARGETS` 里加 `"doll"`。
3. 近距离的已知问题：摄像头离地约 10 cm，离人 1 m 时只拍到大腿以下，40 cm 时只拍到脚踝。
   所以**最后一段靠超声波**（固件 40 cm 停车），视觉只负责远处的找人和对准；近处检测不到时巡检会盲走最多 6 步。
   人偶矮，离 0.7 m 以外就能拍到全身，问题小一些。

## 7. 还没做、需要识别侧决定的
- 双画面界面：原图 / 增强图并排显示（控制台目前只显示原图 + 框）。如果需要，`Detector` 可以多给一个 `last_view`（增强后的画面），界面再接。
- 装模糊膜后的对照实验（原图 vs 增强）。
- 跟踪：现在巡检只取每帧置信度最高的框，没有跨帧关联。多个目标同时出现时可能跳。
