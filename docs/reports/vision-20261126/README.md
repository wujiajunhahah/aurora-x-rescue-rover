# 2026-11-26 视觉实验数值证据

这里收录离线实验原始输出的轻量CSV/JSON/TXT副本，供GitHub直接阅读。图像、录像与完整手动会话由 [DATA.md](../../DATA.md) 的链接获取。

| 文件 | 内容 |
|---|---|
| [114-summary.json](114-summary.json) | 参数、软件版本、模型和原片SHA-256、IoU参考框、完整验证摘要 |
| [114-frames.csv](114-frames.csv) | 40帧坐标、正确框置信度、相邻帧变化、IoU、连续命中及CPU耗时 |
| [five-clips.csv](five-clips.csv) | 五段195帧的框坐标、分数和额外框 |
| [114-ablation.json](114-ablation.json) | 原画、灰度/彩色缩放补边、仅归一化及完整组合的输出 |
| [114-edge-window-summary.txt](114-edge-window-summary.txt) | 边缘滑窗候选的命中、连续性及额外框 |

114参考范围为原图(108,29,175,185)，只用于检测结束后的评分。将输入框按x=(x−60)/0.65、y=(y−35)/0.65还原，IoU≥0.50记正确命中。CSV中无框的置信度和差值留空。完整参数及统计解释见 [VISION_EXPERIMENTS.md](../../VISION_EXPERIMENTS.md)。

这些结果由当时静止录像产生。114参与选参，其余四段为同背景换片复测。人工参考框和模型分数的含义不同。推理耗时是当次CPU处理的记录，读流、网络与显示延迟需另外测量。114-ablation.json末项使用当时初步参考框的重合度，正式摘要及114-frames.csv以(108,29,175,185)评分为准。
