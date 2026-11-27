# 识别模块对接说明（给视觉同学）

运动控制（扫描、对准、靠近、停车）已经能跑，现在用的是一个**临时基线检测器**：预训练 YOLO26n，原图直接推理，
没有增强、没有微调。识别模块只要实现下面这个接口，就能替换基线，巡检代码不用改。

负责人：识别 Guo Zhenxuan；运动控制 Wu Jiajun。接口字段要改，先在 issue 里 @ 对方。

## 1. 接口（`src/search_car/detection.py`）

```python
class Detector(Protocol):
    name: str                                         # 显示在控制台上，例如 "yolo26n · person @ 640"
    def detect(self, frame_bgr) -> list[Detection]: ...

@dataclass(frozen=True)
class Detection:            # src/search_car/detection.py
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
.venv/bin/python tools/calibrate_camera.py detect
```

## 5. 接进来的方法（只改配置，不改巡检和控制台）
所有目标都在 **`config/targets.json`**：每个目标 = 检测器配置 `detector` + 靠近参数 `patrol` + 说明 `note`。
启动时 `./scripts/run_console.sh --target <名字>`，名字就是 JSON 里的键。

| 想做的事 | 改哪里 |
|---|---|
| 换目标类别（瓶子 → 人偶） | `--target mannequin`；或在 targets.json 加一项（COCO 类别号写在 `classes`） |
| 换自己训练的模型 | `detector.weights` 改成 `models/<名字>.pt`，删掉 `classes`（`tools/train_target.py` 训练） |
| 检测前加增强（CLAHE、局部归一化…） | `detector.enhance: "search_car.enhance:函数名"`，函数签名 BGR → BGR |
| 增强改变了画面大小（缩放 + 补边） | 再加 `detector.letterbox: {"scale": s, "pad_x": 左补边, "pad_y": 上补边}`，框坐标会自动换回原图 |
| 用自己的检测器类 | `detector.kind: "包.模块:类名"`，其余字段作为构造参数；类只要有 `name` 和 `detect()` |
| 改靠近方式（框宽/框高、到达距离） | `patrol` 里写 `PatrolConfig` 的字段；写另一个目标的名字表示沿用它 |

例：把 `cv` 分支的 `mannequin_114_input`（局部归一化 + 缩放 0.65 + 左右补 60、上下补 35）接进巡检：
```json
"mannequin-cv": {
  "note": "cv 分支离线预设：114 号片段 40/40，126为9/41，其余三段为0；装膜人偶真车8轮3轮到达，D-025修改后待复测",
  "detector": {"kind": "yolo", "weights": "yolo26n.pt", "classes": [0], "label": "mannequin",
               "imgsz": 320, "conf": 0.25,
               "enhance": "search_car.enhance:mannequin_114_input",
               "letterbox": {"scale": 0.65, "pad_x": 60, "pad_y": 35}},
  "patrol": "mannequin"
}
```
接口和组装代码：`detection.py`（`Detection` / `Detector` / `Enhancer`）、`vision.py`（`build_detector`、`EnhancedDetector`）、
`targets.py`（读 targets.json）；测试 `tests/test_vision.py`。
