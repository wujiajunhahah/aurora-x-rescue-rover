# 团队与模块所有者

| 成员 | 方向 | 负责模块（来自《分工》） | 分支前缀 |
|---|---|---|---|
| Wu Jiajun（嘉俊） | 硬件与运动控制 | 组装与检查；装膜；验证电脑发送旋转/转向/前进/停车；确认或加装前向测距；编写「搜索→对准→靠近→停车」程序，加入目标丢失、遇障碍和人工急停处理 | `hw/` |
| Guo Zhenxuan（振轩） | 计算机视觉与编程 | 确认电脑读取视频；拍摄与标注规则；OpenCV 增强并选参；测试与（必要时）微调 YOLO26n；双画面界面；连续帧确认；检出率、误检、速度统计 | `vision/` |
| Chen Wenjie（文婕） | 数据标注与 PPT 内容 | 协调目标物体与测试场景；按要求拍摄、筛选、标注；整理测试记录；根据提纲撰写 PPT 内容并核对技术表述 | `data/` |
| Jiang Yue（江玥） | 演示与视频制作 | 准备场地、目标物体、拍摄设备；记录各阶段画面；剪辑演示视频、PPT 排版；讲解词、彩排；准备现场失败时的完整实录 | `demo/` |

原始分工文本：`docs/planning/roles.txt`；汇报提纲：`docs/planning/presentation-outline.txt`。

## 接口约定（跨人协作点）
| 接口 | 提供方 | 使用方 | 变更要求 |
|---|---|---|---|
| `protocol.py`（指令编码） | Wu Jiajun | Guo Zhenxuan | 改动需 @ 所有人 |
| 运动命令对象（forward/yaw/ttl…）与 `CarAdapter` | Wu Jiajun | Guo Zhenxuan | 先在 issue 里定字段再写代码 |
| 标注规则与数据目录（`docs/DATA.md`） | Chen Wenjie / Guo Zhenxuan | 全体 | 变更需通知 |
| 演示脚本与状态文案（搜索中/对准中/靠近中/已到达） | Jiang Yue / Guo Zhenxuan | 全体 | 文案以界面为准 |
