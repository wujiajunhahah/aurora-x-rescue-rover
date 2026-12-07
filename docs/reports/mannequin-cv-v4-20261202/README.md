# 视觉组第四轮装膜人偶模型

本版本从视觉第三轮最佳权重继续训练。目标名为 `mannequin-cv-v4`，与巡检组既有的 `mannequin-v4` 分开命名。
权重随 [cv 分支对应的 GitHub Release](https://github.com/wujiajunhahah/low-visibility-search-car/releases/tag/vision-mannequin-cv-v4-20261202) 分发。

在仓库根目录执行以下命令，安装并校验模型。

```bash
gh release download vision-mannequin-cv-v4-20261202 --repo wujiajunhahah/low-visibility-search-car --pattern mannequin-cv-v4.pt --dir models
printf '%s  %s\n' '81bd14680d062fd965a9c6efeecae552bc6f751bfc7ecb2b1595e24a6d3b9355' 'models/mannequin-cv-v4.pt' | shasum -a 256 -c -
```

在没有小车时，下面的命令用模拟画面加载实际的第四轮检测器。

```bash
./scripts/run_console.sh --mock --detector yolo --target mannequin-cv-v4 --host 127.0.0.1
```

## 同口径比较

两版都使用固定 OpenCV 增强和 CPU、imgsz 320，在同一环境重算。下表使用置信度 0.45、IoU 0.50；AP 用置信度 0.001 以上的候选计算。

| 集合 | 版本 | 图 / 人偶 | 正确框 | 漏检 | 多余框 | 精确率 | 召回率 | F1 | AP50 | AP50–95 |
|---|---|---:|---:|---:|---:|---:|---:|---:|---:|---:|
| 历史留出 | v3 | 86 / 86 | 78 | 8 | 3 | 96.3% | 90.7% | 0.934 | 0.946 | 0.588 |
| 历史留出 | v4 | 86 / 86 | 48 | 38 | 1 | 98.0% | 55.8% | 0.711 | 0.889 | 0.508 |
| 新片时间留出 | v3 | 138 / 131 | 77 | 54 | 12 | 86.5% | 58.8% | 0.700 | 0.727 | 0.517 |
| 新片时间留出 | v4 | 138 / 131 | 66 | 65 | 5 | 93.0% | 50.4% | 0.653 | 0.757 | 0.483 |

本轮定位为实验版本。0.45 扫描门槛下，V4 在新片上减少了多余框，同时两组测试均有更多漏检。巡检建议继续使用 V3。

整段新片来自一次采集。新片测试覆盖预留的两段时间，训练与测试之间另隔开 42 帧。该结果用于比较同场录像。实际跨场景巡检、持续跟踪及停车成功率需要独立实车测量。

新增 605 张训练图片。本轮使用 1625 张训练图、127 张原验证图，保留 86 张历史测试图。标注由助手辅助目视复核，重影、遮挡边界仍有估计误差。

[分阈值与空场统计](metrics.json) · [视觉实验全记录](https://zeus-mannequin-vision-record.yuej16806.chatgpt.site/#fourth)
