# 操作手册：怎么跑、有哪些功能

只讲操作和功能。为什么这样设计看 [DECISIONS.md](DECISIONS.md)，实测数字看 [PROJECT_STATUS.md](PROJECT_STATUS.md)，
出发前带什么看 [FIELD_CHECKLIST.md](FIELD_CHECKLIST.md)。旧的长版手册在 [archive/EXPERIMENT_OOLONG.md](archive/EXPERIMENT_OOLONG.md)（12-02 归档，不再更新）。

命令都在**仓库根目录**跑，一次复制一条（zsh 不认命令后面的 `#` 注释）。

## 1. 第一次在这台电脑上用
```bash
./scripts/setup.sh
```
```bash
gh release download vision-mannequin-v6-20261202 --pattern mannequin-v6.pt --pattern SHA256SUMS --dir models
```
```bash
cd models && shasum -a 256 -c SHA256SUMS && cd ..
```
第三条输出 `mannequin-v6.pt: OK` 就对了（要有仓库权限、`gh auth login` 过）。权重不入库，别 `git add` 它。

出发前离线自检一次（断网沙盒里查依赖、模型、控制台，三个阶段在模拟器里各跑一轮，约 4 min）：
```bash
.venv/bin/python tools/ready_check.py
```

## 2. 每次开跑前（约 2 分钟）
1. 电脑：关掉常用 WiFi 的「自动加入」，连 `Yahboom_ESP32_WIFI`（没外网，正常；FlClash 开着没关系）。
2. 小车：摄像头线插好，开电池开关，RGB 灯应为**白色**（红色 = 进了红外模式，断电重开，开机 5 s 内别碰按键）。
3. 现场自检，全绿再往下：
   ```bash
   .venv/bin/python tools/ready_check.py --car
   ```
4. 摆场地：人偶**单独放在空处**（别贴着深色凳子、柜子）。这些东西会被认成人偶，先挪开或挡住：
   梯子、白色弯管腿的椅子、印着白色字 / 标志的箱子、门上墙上的竖条阳光、**人的腿**（人站到车后面）。

## 3. 找人偶：一条命令
```bash
./scripts/field_run.sh find.py --stage 3
```
`field_run.sh` 顺带每秒记网络状态（出问题能还原），不想要就直接 `.venv/bin/python tools/find.py --stage 3`。

| `--stage` | 车怎么动 | 用在 |
|---|---|---|
| `1` 原地找 | 车不挪窝：摄像头扫 4 个角度、车身每次转 90°，扫满一圈；看到 → 对准 → 靠近 → 停 | 人偶在车周围 1~2 m |
| `2` 走着找 | 一个地方扫满一圈，没有就走下一段（边走边扫，2 帧认出就停），路线绕着起点走扩展方形 | 空地 |
| `3` 避障找（推荐） | 固件避障巡航一直走、摄像头一直左右扫一直认；1.5 s 内 2 帧认出就停车确认 → 对准 → 靠近 → 到达；没确认住就接着巡航。靠近途中被障碍物挡住会横移绕开（最多 2 次） | 有障碍物的 3×3 m，四周用墙或纸箱围住（不贴胶带、不用虚拟墙） |

常用参数：

| 参数 | 默认 | 作用 |
|---|---|---|
| `--stage` | 1 | 阶段，见上表 |
| `--seconds` | 300 | 一轮最多跑多久 |
| `--area` | 3 | stage 2/3：搜索范围边长（米，起点为中心） |
| `--leg` | 0.75 | stage 2/3：扩展方形第一段多长（米） |
| `--rounds` | 0 | 跑几轮就结束（0 = 一直到按 q） |
| `--calibrate` | 关 | 充完电 / 换了地面先重新标定转速（车原地小转几下；车头对着东西多的方向） |
| `--target` | `mannequin-v6` | 换目标；没权重时用 `mannequin-cv`（识别差很多） |
| `--mock --yes` | | 模拟器演练一轮，不提问、不记进实验总表 |

### 每一轮怎么操作
1. 提示 `第 1 轮：…回车开始 · q 结束` → 人站开，**回车**。
2. 车自己跑，终端实时打印它在做什么（字样含义见 §6）。
3. 结束（到达 / 找不到 / 超时）后回答 4 个问题：车真的停在人偶前面没有、车头离人偶几 cm（**卷尺量，没量就回车跳过，别估**）、stage 3 碰了几次、一句备注。
4. 回到第 1 步跑下一轮；想结束就在提示处按 **q**。

**停车**：任何时候 `Ctrl+C`（先停车再退出，这一轮照样问、照样记）；网页 **急停**；最后手段关电池开关。

## 4. 网页控制台（手机 / 电脑上看画面、手动开）
```bash
./scripts/run_search.sh
```
浏览器打开终端打印的地址（本机 <http://localhost:8080>，手机连同一个热点用电脑的 IP）。模拟器：`./scripts/run_search.sh --mock`。
**同一时间只能开一个控制台**（摄像头只给一个连接发画面），用网页就别同时跑 `find.py`。

| 位置 | 按钮 / 显示 | 作用 |
|---|---|---|
| 顶栏 | 小车 / 画面 | 指令延迟、帧率；变红 = 连不上 |
| 顶栏 | 手动 / 自动 | 切换模式；切回手动会停掉巡检 |
| 顶栏 | ☰ | 打开侧栏（传感器 / 录制 / 日志 / 设置） |
| 画面下方 | 摄像头滑块、回中、设为中心 | 转摄像头；画面中心不正对车头时调正后点「设为中心」（立即保存） |
| 手动 | 左摇杆 / 右摇杆 | 前后左右平移 / 原地转；键盘 W S A D 平移、Q E 转、空格急停 |
| 手动 | ⟲ ▲▲ ⟳ | 小步：左转、前进、右转 0.15 s |
| 中间 | **急停** | 锁住所有运动，再点一次解除 |
| 自动 | **找人偶**面板 | 选阶段 1 / 2 / 3，填范围、第一段、时长，点「开始」；显示阶段、用时、几秒看到、第几个地方、运行记录（中文） |
| 自动 | 开始巡检 | 旧的原地巡检（只找不挪窝，空场地用），一般用上面的找人偶 |
| 侧栏 · 传感器 | 开车前检查 | 网络、摄像头、指令、固件、检测器 5 项全绿才开；车轮架空时点「前进 / 左转 / 右转」看方向（0.2 s）；「重新标定」= 同 `--calibrate` |
| 侧栏 · 传感器 | 灯光和声音 | 试各种灯语；蜂鸣器开关、音量 1~10 |
| 侧栏 · 录制 | 抓拍、录像 | 手动存一帧 / 录一段；**找人偶每轮自动录像，不用手动点** |
| 侧栏 · 日志 | | 发给小车的每条指令 |
| 侧栏 · 设置 | | 摄像头方向反转、左右手互换、震动 |

网页上跑的找人偶和 `find.py` 是同一套逻辑，每轮也自动录像、记进实验总表（不问那 4 个问题，事后在表里补）。

## 5. 记录和复盘
每轮自动留下：

| 东西 | 在哪 |
|---|---|
| 录像（摄像头原画，装膜后的模糊画面） | `captures/recordings/rec_<时间>.avi`（+ 同名 `.times` 每帧时间） |
| 实验总表（一轮一行：阶段、结果、真到达、用时、几秒看到、停车 cm、碰撞、备注、视频） | `captures/experiments/LOG.md` |
| 这一轮的事件、关键画面 | `captures/sessions/find_s<阶段>_<时间>/<轮次>/`（网页跑的在 `web_<时间>/`） |
| 网络记录（用 `field_run.sh` 时） | `captures/field/<时间>/` |

复盘（不连车；录像和运行记录对齐，每轮出 `captures/replays/<录像名>/`：`keys.jpg` 带框的关键时刻拼图、`timeline.png`、`summary.md`）：
```bash
.venv/bin/python tools/replay.py all
```
录像和 `captures/` 都不入库；要汇总就把 `captures/` 整个发给吴嘉俊。

## 6. 运行时的字样是什么意思
| 字样 | 含义 |
|---|---|
| `target seen while moving (2 frames …) -> stop and scan here` | 走的途中认出来了，停下确认 |
| `Target confirmed at -15 deg` | 确认找到，在车头左边 15° |
| `Target at +40 deg, turning +15 (step 2)` | 对准中，每步最多转 15° |
| `Facing the target` | 对准完成，开始靠近 |
| `Target fills 97% of the frame` | 人偶占满画面，再走最后 2 小步就停 |
| `Very close, creeping forward` | 太近看不清，小步往前蹭 |
| `Blocked with the target still far … sidestepping left (1/2)` | 靠近途中被障碍物挡住，横移绕开 |
| `Blocked by an obstacle, could not get around it` | 绕 2 次还过不去，回去重新找 |
| `not confirmed here (…) -> cruise on` | 停下没确认住（误报或跟丢），接着巡航，头 5 s 不理识别 |
| `Lost it 2x here, moving on` | 这个地方跟丢 2 次，换地方 |
| `Arrived: …` | 到达停车（**对着误报也可能「到达」**，看一眼框住的是不是人偶） |
| `Car did not seem to turn` | 车身没转：轮子架空、没电或指令没送到 |
| `Commands are not reaching the car` | WiFi 断了，已自动停 |

网页上这些会翻成中文显示。

## 7. 出问题先查这里
| 现象 | 处理 |
|---|---|
| 开避障找车不往前走、只原地后退转向 | 12-02 修了（上一轮到达后的锁定没解，D-054）；还这样就重开控制台，再不行告诉吴嘉俊 |
| 等画面 30 s 后失败 | 上次的控制台没退：`pgrep -fl search_car.server`，有就 `kill -INT <PID>`（会先停车） |
| 报 `发往小车的流量走 utun…` | 电脑离开了小车热点：关常用 WiFi 的「自动加入」，连回 `Yahboom_ESP32_WIFI` |
| 缺 `models/mannequin-v6.pt` | 按 §1 下载，或加 `--target mannequin-cv` |
| 一直扫、找不到 | 人偶拉近到 1~2 m、别贴着家具；跑完 `replay.py` 看认没认出 |
| 车去找梯子 / 箱子 / 门 | 误报：挪开那样东西、拉窗帘；复盘 `keys.jpg` 记下是哪一帧 |
| 车身转的角度明显不够 | 电量低：充电，`--calibrate` 重新标定 |
| 贴近后还在往前蹭、碰到人偶 | 旁边随时准备 `Ctrl+C`；告诉吴嘉俊（要调 `approach_blind_steps`） |
| `控制台拒绝开始：emergency stop is active` | 网页上解除急停 |
| `unrecognized arguments: # …` | 复制命令时带上了注释，只复制命令本身 |
