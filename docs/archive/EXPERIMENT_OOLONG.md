> **已归档（2026-12-02）**：操作和功能看 [../OPERATION.md](../OPERATION.md)。这一份保留当时的完整说明和实测记录，不再更新；里面的相对链接按原位置写的。

# 操作手册：小车自己找到目标并停在它面前（乌龙茶瓶 / 人偶）

流程：扫描 → 确认 →（转向没标定过才做）转向自检 → 对准 → 靠近 → 停车。默认开声音、最大音量（控制台每 5 s 发 `$S10#`；`--mute` 静音，网页有音量滑块；固件开机静音，直到控制台连上）。
**离线运行**：电脑只连小车热点，不需要外网（出发前用 `tools/ready_check.py` 在断网沙盒里验过，最近一次全绿见 [FIELD_CHECKLIST.md](FIELD_CHECKLIST.md) §1）。
**车上已是固件 v3**（2026-11-30 17:2x 最后一次烧录：人偶停车 10 cm、靠近时急停让位、灯光加亮、音量 1~10）：旧巡检和方案 D 都直接能用，现场不用再烧。
**出发前 / 到现场 / 回来的一页清单：[FIELD_CHECKLIST.md](FIELD_CHECKLIST.md)**（带什么、跑哪几条命令）。

最后更新：2026-12-02 下午。今天真车 12 轮：上午 `mannequin-cv` 在家里一次都认不出（D-044）；换专用人偶权重后能认出，但靠近第一步迈大步撞上 / 冲过（D-047 已修，之后 6 次到达都没撞）；换位置、下午的阳光和饮料箱又带来新误报，现在默认 `mannequin-v6`（振轩的训练数据 + 家里录像，D-049）：原地找 2/2 到达，走着找被门上的竖条阳光和饮料箱的字骗了 3 次。动作上：转速按录像实测改成 240°/s（D-045），扫描换扇区按标定转、不跟在线学习跳（D-050），走着找 / 避障找一个地方跟丢 2 次就换地方（D-051），舵机视点用满 35°~145°（D-045），Ctrl+C 那一轮也记进实验总表（D-046）。避障找真车还没跑过。

> **旧巡检（`real_car_session.py`）只能在空场地用**：不认识障碍物（会撞桌腿、椅子），先清出约 2 m × 2 m 的空地。
> 有障碍物的 3×3 m 搜索用 **`find.py --stage 3`**（12-01 起；走的那段就是方案 D 的固件 v3 超声波避障巡航，[NAVIGATION_PLAN.md](NAVIGATION_PLAN.md) §12，模拟器 20/20）。真车 2026-11-30：架空巡航通过；避障 3/3 在纸箱前停住（1 次转向后碰到底部悬空的书柜）；演示找人偶 4 轮到达。
> **不贴胶带**就加 `--wall 0`（= 方案 B：超声波 + 卡住兜底）。模拟器里 B 只有 11/20 找到、会开出框很远 → 场地四周必须用墙 / 纸箱围住。

**最快上手**：WiFi 连 `Yahboom_ESP32_WIFI`（FlClash 开着没关系）→ `tools/ready_check.py --car` 全绿 → 复制第 2 节的 `find.py` 命令 → 按回车开始。

## 0. 选目标
目标都定义在 `config/targets.json`（模型、类别、增强、靠近参数），启动时用 `--target <名字>` 选：

| 名字 | 找什么 | 怎么检测 | 状态 |
|---|---|---|---|
| `bottle` | 乌龙茶瓶（任何瓶子） | YOLO26n 预训练 bottle 类 | **真车 3/3 到达** |
| `mannequin` | 木质人偶，**不装模糊膜** | YOLO26n 预训练 person 类 | 未上真车 |
| `person` | 真人 | YOLO26n 预训练 person 类 | 未上真车 |
| `mannequin-v6` | 木质人偶，**装模糊膜**（**默认**） | 振轩第三轮的训练数据 + 家里 / 11-30 的真车录像合在一起练（D-049）；权重 `models/mannequin-v6.pt` 不入库 | 振轩 86 张测试图 68（门槛 0.45，v3 78）；没参与训练的 6 段录像人偶段 15/16；**12-02 14:58 真车：原地找 2/2 到达；走着找 0/3**（门上的竖条阳光、饮料箱的字被认成人偶） |
| `mannequin-v5` | 木质人偶，装模糊膜（12-02 13:40~14:30 的默认） | v4 再补家里另一个位置（逆光窗户、白袋凳子）的录像（D-048）；权重 `models/mannequin-v5.pt` 不入库 | 12-02 13:50 真车 3 轮 2 轮到达（原地找、走着找各 1）；人偶挨着深色凳子时认不出；振轩 86 张测试图只剩 32（退化，D-049） |
| `mannequin-v4` | 木质人偶，装模糊膜（12-02 上午～13:12 的默认） | 同一套增强预设 + 专用人偶权重（振轩第三轮 + 12-02 真车录像补训练，D-044）；权重 `models/mannequin-v4.pt` 不入库，换电脑要拷 | 12-02 11:38 真车能认出，靠近撞上 / 冲过（D-047 之前）；13:12 换位置后认不准；振轩 86 张测试图只剩 16（退化，D-049） |
| `mannequin-cv` | 木质人偶，**装模糊膜**（对照 / 兜底） | 振轩的增强预设（局部归一化 + 缩放补边）+ person 类，约 20 ms/帧 | **11-26 真车 8 轮 3 轮到达**（12.3 / 9.4 / 48.8 s）；**11-30 演示 4 轮到达**（13.3 / 28.3 / 7.4 / 16.3 s）；贴近时框会跳、超声波可能测不到细腿，见「已知限制」 |

换人偶建议按顺序：先不装膜跑 `mannequin`（确认搜索、靠近、停车距离），再装膜跑 `mannequin-v6`（默认）。
`mannequin-cv` 用的是 COCO「人」类：12-02 在家里认不出人偶（最高 0.27），却把梯子认成人，只留作对照。
这样失败时分得清是搜索的问题还是检测的问题。

## 1. 准备
- 场地：地面平整，小车四周至少留 **1 m** 空地（空场地版本，见开头），没有台阶和桌沿；地上的电线、排插拿开。
- 目标：瓶子放在车前方 **0.5~1 m**（竖着放；远于约 1.2 m 检测不到），附近不要有别的瓶子。人偶放在车周围 **1~2 m**，**单独放在空处**，别贴着凳子、柜子（挨着深色家具时认不出，D-048 / D-049）；放得很近也行：对准时已占满画面会直接走最后 2 小步（D-047）。
- **场地里先清掉会被认成人偶的东西**（12-02 真车踩过）：梯子、白色弯管腿的椅子；印着白色花体字 / 标志的箱子（vita、bonaqua 饮料箱）；**门上、墙上的竖条阳光**（拉上窗帘或避开阳光直射的那面）；**人站到车后面、镜头扫不到的地方**（腿和拖鞋也像人偶）。
- 摄像头串口线插回 J19，打开电池开关，RGB 灯应为**白色**（红色 = 误进红外模式，断电重开，开机 5 秒内别碰按键）。
- 电脑 WiFi 连 `Yahboom_ESP32_WIFI`。
- **FlClash 开着没关系**（2026-11-30 每秒网络记录：连着小车热点时，发往小车的流量照常走 `en0`；被 TUN 截获都发生在电脑**离开**小车热点之后，因为热点没外网，macOS 会自动连回常用 WiFi）。所以先在 WiFi 设置里关掉常用 WiFi 的「自动加入」。流量真被截获时脚本会报 `发往小车的流量走 utun…（代理 TUN）`，控制台会拒绝开始巡检（指令超时会让停车晚几秒）。检查方法，输出里 `interface:` 应该是 `en0`，不是 `utun…`：
  ```bash
  route -n get 192.168.4.1
  ```

## 2. 一键测试（推荐）
### 找人偶：唯一的指令（2026-12-01 起，一步一步来）
```bash
"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/find.py" --stage 1
```
| `--stage` | 做什么 | 场地 |
|---|---|---|
| **1 原地找** | 原地把**所有方向扫全**（舵机 4 个视点铺满 35°~145°，每处约 168° 宽 × 车身每次转 90°，相邻两次重叠约 78°；每个视点 4 帧），看到 → 对准（摄像头一直盯着它）→ 靠近 → 停 | 人偶在车周围 1~2 m |
| **2 走着找** | 一个地方扫满一整圈（约 20 s）→ 没有 → 走下一段（摄像头边走边左右扫，**两个不同的帧**都看到才停下）→ 下一个地方 … 路线是**扩展方形**：段长 0.75、0.75、1.5、1.5 m 之后一直 1.5 m，每段之间右转 90°，扫描点在起点和四周 ±0.75 m 的四个角，3×3 m 里任何一点离某个扫描点都 ≤ 1.1 m | 空地 |
| **3 避障找**（推荐） | **避障、识别、巡航扫描同时跑**（D-052）：固件避障巡航一直走（前方 20 cm 内有东西就后退、试探、转向空的一边；画面不动就让它马上避障），摄像头同时在 4 个角度左右扫、一直识别；1.5 s 内 2 帧认出就停车，原地确认 → 对准 → 靠近 → 到达；没确认住就接着巡航（头 5 s 不理识别结果）。靠近途中被障碍物挡住（人偶的框还小）→ 麦轮往人偶那侧横移绕开，最多 2 次（D-053） | 有障碍物 |

常用参数：`--leg 0.75`（扩展方形第一段）、`--area 3`（范围边长）、`--seconds 300`（一轮最多）、`--rounds N`、`--target`（默认 mannequin-v6）、
**`--calibrate`（充完电 / 换了地面先跑一次：重新标定转速，车身 90° 才真是 90°；11-30 晚上实测转速只有标定的 0.78 倍）**。模型加载完会先问你，回车才开始转（s 跳过）。标定时**车头对着东西多的方向**：装了膜、对着白墙或家具特写都可能标不出，标不出会说沿用的值（`config/patrol.json`，现在 240°/s，12-02 按录像实测，D-045）。

每轮：回车开始 / q 结束（**想结束就在下一轮的提示处按 q**）；Ctrl+C 停车，控制台跟着退出，这一轮照样问、照样记，然后结束（接着跑就重新运行，D-046）。每轮自动录像；跑完问你：车真的停在人偶前面没有、车头离人偶几 cm（**卷尺量；没量就回车跳过，别估**）、stage 3 碰了几次、一句备注。
都记进 `captures/experiments/LOG.md` 的一行（阶段、结果、真到达、用时、几秒看到、停车 cm、碰撞、备注、视频）。

**跑完复盘**（不连车，看真实画面里到底发生了什么；每段约 10 s）：
```bash
"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/replay.py" all
```
实验总表里每一轮出一个 `captures/replays/<录像名>/`（「离线重跑认得出的帧」只数检测器认出了几帧，**不分人偶还是误报**，要看 `keys.jpg` 框住的是什么）：`keys.jpg` 关键时刻拼图（绿框 = 当时控制台检到的，黄框 = 离线重跑）、`timeline.png`（阶段、转 / 走、置信度、框高、舵机）、`summary.md`（几秒检到、跟丢几次、指令有没有失败、每个地方哪些方向没看过）。不写参数 = 最新一段真车录像；`replay.py 3` = 第 3 行。
网页控制台（`./scripts/run_search.sh`）自动模式里的「Find the mannequin」面板是同一套逻辑：选 1 / 2 / 3，按 Start，实时看状态（阶段、在做什么、第几个地方、几秒看到）。
`tools/demo.py` 现在等于 `find.py --stage 3`。出发前 `tools/ready_check.py` 会用模拟器把三个阶段各跑一轮。

演练（不连车，不记进实验总表）：`find.py --mock --yes --stage 2`；想让人偶一开始看不到：
`SEARCH_CAR_MOCK_TARGET="-1.1,0.4" SEARCH_CAR_MOCK_RANGE_M=1.0 SEARCH_CAR_MOCK_ROTATE_DPS=200 …find.py --mock --yes --stage 2`
（人偶位置、认得出的距离、模拟车的转速：设成模拟控制台以为的 200°/s 转角才对得上；不设时按 224°/s，故意快 12%。模拟器不读真车标定）。stage 3 想要障碍物，再加 `SEARCH_CAR_MOCK_OBSTACLES="0.05,-0.45,0.12;0.45,-0.8,0.1"`（圆柱：x,z,半径，米）。
模拟器贴近人偶时照真车出框（占满画面后几乎检不到、偶尔冒出小一截的框，`SEARCH_CAR_MOCK_PARTIAL` 调概率，默认 5%），所以演练也会走到盲走和 D-042。

**其他工具**（完整路径，在哪个目录都能跑）：

四轮点动（车轮架空；回车 = 往前转 0.5 s，q 退出；`--motion backward --ms 300` 换方向 / 时长）：
```bash
"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/wheel_test.py"
```
旧的演示入口 `tools/demo.py` 现在就是 `find.py --stage 3`（参数一样；贴了胶带加 `--wall 150`）。
记录：点动在 `captures/sessions/wheels_<时间>/`；find.py 在 `captures/sessions/find_s<阶段>_<时间>/<第几轮>/`（画面、`events.txt`；控制台日志在上一层 `console_stdout.txt`），每轮一行进 `captures/experiments/LOG.md`。

**推荐用 `scripts/field_run.sh` 包一层跑**（每秒记一次 FlClash / WiFi / 路由 / 控制台，出问题 Claude 能还原）。第一个参数是 `tools/` 里的工具名，后面原样传给它（不写 = `demo.py` = `find.py --stage 3`）。找人偶：
```bash
"/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/scripts/field_run.sh" find.py --stage 1
```
四轮点动：
```bash
"/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/scripts/field_run.sh" wheel_test.py
```
记录在 `captures/field/<时间>/`（`terminal.txt` + `net.txt`）。
**每轮自动记录**：开始就录像（`captures/recordings/rec_<时间>.avi`），实验总表 `captures/experiments/LOG.md` 每轮一行：阶段、结果、真到达、用时、几秒看到、停车 cm、碰撞、你的备注、视频文件名。跑完告诉 Claude「看实验总表」或「看 field 记录」，它会读记录、更新历史页。

**几个数**（2026-11-30 真车）：
| 项 | 值 |
|---|---|
| 控制台启动到检测器就绪 | 约 2 s（以前偶尔 63 s：ultralytics 离线查 DNS 等超时，已设 `YOLO_OFFLINE=1`） |
| 旧演示直线一段（`--leg 3`；12-01 起换成扩展方形） | 约 19.5 s 掉头一次（估 18 s），转 135°，左右交替 |
| 转速 | 标定 240°/s（12-02 按录像实测：「转 90°」实际约 102°，从 213 改）；对准时每步「转 15°」实际 / 指令中位数 1.00（20 步）；扫描换扇区按标定转（D-050） |
| 人偶停车 | 超声波 10 cm 或框占满画面后再走 2 小步（`config/targets.json` 的 `arrive_cm` / `final_steps`；12-02 家里地板上 4 步撞上，改回 2，D-047）；还碰到就改 1；太近看不清时最多盲走 6 步（`approach_blind_steps`），盲走时碰到就把它调小 |
| 烧录 | 3~5 min（arduino-cli 启动 + 编译 2~4 min，写入 20~40 s）；串口号会变，用 `PORT=$(ls /dev/cu.wchusbserial* \| head -1)` |

（11-30 的旧演示：巡航直线约 3 m 掉头再偏 45°、看到人偶交给巡检、原地扫 8 s 没锁定就回巡航。12-01 起换成上面 find.py 的三个阶段；靠近途中跟丢先后退 0.3 s 再扫（D-034）保留。）

**跑不起来先查这三样**（2026-11-30 踩过；被截获其实都发生在电脑离开小车热点之后，先关常用 WiFi 的「自动加入」）：
1. 只能有一个控制台：摄像头同时只给一个连接发画面。`run_console.sh` 或上次没退干净的控制台开着 → 新脚本「等画面」30 s 后失败。
   查：`pgrep -fl search_car.server`，有就 `kill -INT <PID>`（会先停车）。
2. 流量有没有被代理接走：`route -n get 192.168.4.1` 的 `interface:` 要是 `en0`。FlClash 开着没关系；是 `utun…` 多半是电脑离开了小车热点（看第 3 条）。
3. 电脑会自动跳回别的 WiFi：`ifconfig en0 | grep "inet 192.168.4"` 要有输出。拔了摄像头线（烧录时）小车热点就没了。

**方案 D 真车测试（扫地机式避障巡航 + 胶带虚拟墙，NAVIGATION_PLAN §12；不需要外网）**：
```bash
cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ../.venv/bin/python tools/offline_session.py --steps avoid,search,patrol --wall 0
```
（固件已烧、不贴胶带时的现场用法；去掉 `--steps` 和 `--wall` = 全套。）
每一步开始前说明怎么摆、确认安全（回车开始 / s 跳过 / q 结束），需要你看的会提示输入；Ctrl+C = 急停，之后可以接着下一步。
步骤：烧录固件 v3 + 经 USB 测胶带红外对比度（拔摄像头线、车轮架空）→ 架空试巡航 → 超声波避障 ×3 → 虚拟墙 ×3 →
3×3 m 胶带框里找人偶 ×5 → 旧巡检基线 ×1。只跑其中几步：`--steps lifted,avoid`。旧的深度感知阶段 1~5：`--steps depth,brake,straight,...`。
要准备：USB 线、纸箱、胶带（贴 3×3 m 框，和地毯颜色反差大）、人偶、模糊膜。记录在 `captures/sessions/offline_<时间>/`
（`report.md` 带验收判定，`session.json` 全部数据，每步一个文件夹，巡航画面每 0.5 s 存一张）。演练：`--mock --yes --quick`。

只找目标（旧巡检，空地）：
找瓶子：
```bash
cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ../.venv/bin/python tools/real_car_session.py
```
找人偶（装模糊膜）：
```bash
cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ../.venv/bin/python tools/real_car_session.py --target mannequin-cv
```
一次只复制一条。终端（zsh）不认命令后面的 `#` 注释，会当成参数报 `unrecognized arguments`。
脚本：检查网络 → 启动控制台（自己选 8090 以上的空闲端口）→ 等检测模型加载 → **按回车** → 搜索、对准、靠近、停车
（最多 180 s）→ 打包结果到 `captures/sessions/<时间>/`。**不会重新标定**，用 `config/patrol.json` 里上次真车测的参数。

| 选项 | 作用 |
|---|---|
| `--trials 3` | 连跑 3 次，每次提示换个摆放角度（正前方、左前 45°、右侧 90°） |
| `--calibrate` | 先重新标定（换了电池、换了地面时） |
| `--profile` | 先测转动/前进曲线（排查用） |
| `--mock --yes` | 用模拟器演练，不动真车 |

任何时候 **Ctrl+C = 急停**并保存已有结果。

## 3. 用网页控制台（手动操作 / 演示）
```bash
cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ./scripts/run_console.sh --target bottle
```
找人偶就把最后的 `bottle` 换成 `mannequin-v6`（装膜，默认）或 `mannequin`（不装膜）。
浏览器打开 <http://localhost:8080>，应看到**正立**的画面。检测模型加载约 4 秒，之后显示例如 `yolo26n · bottle @ 640`。

1. 右上角 **Sensors → Preflight check**：前 5 项（Network、Camera、Commands、Firmware、Detector）全部打勾、显示 **READY**。
   Calibration 显示 `using saved values` 是正常的。
2. **看舵机中心**：画面中心应正对车头。不正就用画面下方的舵机滑块调正，点 **Set center**（立即生效并保存；现在是 72°）。
3. 建议先点 Capture → **Record** 录像（成功的实验要留录像，见第 8 节）。
4. 切到 Patrol，点 **Start**：直接开始搜索，不再先标定。需要重新标定时点 **Calibrate now**（车会原地左右小转几下）。

**第一次跑新固件**：先把车垫起来让轮子悬空，点 Forward / Turn left / Turn right（各 0.2 s）确认方向对，再放回地面。

## 4. 正常过程
1. **扫描**：车身不动，舵机依次停在几个角度，每个角度等画面稳定后看几帧（瓶子：5 个角度，以舵机中心为基准每隔 27°；人偶：4 个角度，铺满舵机 35°~145°，每个 4 帧）。
2. **转身**：几个角度都没看到，车身转一步（瓶子约 120°，人偶 90°；这一步**按标定转速**算脉冲，不跟对准时在线学到的走，D-050）；转身途中看到目标会立即刹车去确认。转完一圈没找到就接着找，直到按停止（find.py 走着找时：扫满一整圈没找到就走下一段）。
3. **确认**：看到候选就停下，8 帧内 3 帧检到才算确认。
4. **转向自检**：只在转向没标定过时做（真车 `config/patrol.json` 有 `rotate_sign` 就跳过，省 1~2 s，也少一次跟丢的机会）。
5. **对准**（D-020、D-040）：车身**每步最多转 15°、转完看一眼**；摄像头跟着目标转一半（`align_follow` 0.5，目标在侧面也不容易出画）；目标暂时在画面外，先转摄像头去看，够不着再朝它转车身；
   车头对着目标 ±6° 内、连续 2 帧看到，才算对准，然后摄像头回正。
6. **靠近**：一小步一小步前进，**每步都重新检测**，偏差超过 8° 先原地修正。
   瓶子：框高占画面 85%（约 25~30 cm）停车。
   人偶：按框高判断远近；框高**连续 2 帧 ≥ 95%** 就算到了（对准时就占满画面也算），再直走 2 小步停车（`final_steps`）；靠近的第一步按对准时看到的框选步长，很近就走小步（D-047）——人偶腿细，超声波常测不到，不能只靠它；超声波到达距离 10 cm 兜底（到达闸门开着时固件 15 cm 急停让位）。太近看不清时盲走几步，走完且之前的框已经够大，也算到达。
   很近之后突然小一截的框（比上一个框小到 70% 以下，`close_shrink`）当没看到、接着盲走，不按它改迈大步（11-30 17:54 就是这样冲到人偶腿上的，D-042）。
   很近时（框高 ≥ 85%）检测框中心会乱跳，方向按最近 3 帧的中位数修正，门槛放宽一半，不再每帧来回扭。
   **靠近途中被障碍物挡住**（固件闸门停住、画面不动，可人偶的框还没到 85%）：拦住车的是障碍物不是人偶，麦轮往人偶所在的一侧横移 0.8 s（约 10 cm），接着靠近；绕 2 次还过不去就算跟丢（D-053，`approach_detours` / `detour_ms`）。框已经够大时被拦住照旧算到达。只对人偶这类靠框高判到达的目标。
   想再近：`config/targets.json` 里 `mannequin` 的 `final_steps` 加 1（每步约 4 cm）；想远：减 1 或把 `arrive_box_h` 调小。超声波 `arrive_cm` 现在是 10（11-30 改，固件急停已让位）。
7. **丢失**：跟踪中 1.5 s 没看到目标 → 舵机在预计方位附近重扫。走着找 / 避障找时，**同一个地方跟丢 2 次就算扫完、换下一个地方**（`spot_max_losses`，D-051：12-02 一直追饮料箱上的字，一个地方永远扫不完）；原地找照旧一直找。
8. **保护停止**：指令连续 3 次发不出去（WiFi 断了）→ 自动停止巡检。

## 5. 看 Log 页判断走到了哪一步
**一句话逻辑**：摄像头扫一圈找目标 → 看到就停下确认 → 摄像头回正，车身一小步一小步转到正对目标 →
一小步一小步往前走、每步都重新看一眼、偏了就先转正 → 很近了看不清就慢慢蹭，超声波到距离停车。
任何时候看丢了，先在最后看到的地方附近找，找不到再转身重新扫。
另外：舵机或车身一动，要等画面真的变了才用（卡顿时迟到的旧画面不算，最多等 1.2 s）。


| Log 里的字样 | 含义 |
|---|---|
| `Target confirmed at -15 deg` | 确认找到，目标在车头左边 15° |
| `Turn direction OK (target moved +11 deg)` | 转向自检通过；`was reversed, corrected` = 方向接反已纠正 |
| `Turn model 216 deg/s + 0 deg coast (x0.90 vs calibration)` | 对准时按画面实测在线学到的转速，是标定值的几倍；**只用于对准和靠近的小步**，扫描换扇区按标定（D-050）。每步只转 15°、框一抖读数就跳，12-02 学出过 184~322°/s；差 0.5 倍以上的读数当测错丢掉 |
| `Target at +40 deg, turning +15 (step 2)` | 对准中：画面里看到目标在 +40°，这步转 +15° |
| `Out of view, looking at +66 deg` | 目标暂时在画面外，先把摄像头转过去看，车身不动（D-040） |
| `Out of view, expected at +66 deg, turning +15` | 目标在画面外、摄像头也够不着，按预计方位转车身 |
| `Target is at +16 deg, not +96 as expected` | 预计方位错了，但画面里稳稳看到目标：以画面为准 |
| `Lost it: looking where it was last seen, view 1/5` | 跟丢后，舵机先在最后看到的方向附近找，找不到才转身 |
| `Facing the target (-4 deg)` | 对准完成，开始靠近 |
| `Drifted … deg, correcting before moving on` | 靠近时偏了，先原地修正 |
| `Target lost while aligning` / `while approaching` | 1.5 s 没看到目标，回附近重扫 |
| `Lost it 2x here, moving on` | 走着找 / 避障找：这个地方跟丢 2 次了，换下一个地方（D-051） |
| `Target spotted while turning, stopped` | 转身途中发现目标并刹车 |
| `No target in a full sweep, searching again` | 转完一圈没找到，继续找 |
| `Scanned all directions 1x, no target` | find.py 走着找：这个地方扫满一整圈没有，走下一段 |
| `target seen while moving (2 frames, conf 0.67) -> stop and scan here` | find.py 走的途中两个不同的帧都看到，停下在这里扫 |
| `not confirmed here (…) -> cruise on` | 避障找：停下没确认住（误报 / 跟丢），接着巡航，头 5 s 不理识别结果（D-052） |
| `Blocked with the target still far (box 53%): sidestepping left (1/2)` | 靠近途中被障碍物挡住、人偶还远：往人偶那侧横移绕开（D-053） |
| `Blocked by an obstacle, could not get around it` | 绕了 2 次还过不去：算跟丢，回去扫 |
| `Car did not seem to turn` / `The car is not turning…` | 车身没转：轮子架空、没电或指令没送到 |
| `Commands are not reaching the car` | 指令发不出去（WiFi 断了），巡检已停 |
| `Target fills 97% of the frame` | 人偶视觉到达（框高连续 2 帧够了；对准时就占满画面也算，D-047） |
| `Very close, creeping forward` | 很近、看不清了，小步盲走（最多 `approach_blind_steps` 步），等超声波闸门停住 |
| `Almost there, 2 short step(s) to go` | 视觉到达后直走最后几小步（都是小步），不再看框 |
| `Ignored a box at 53% of the last size: …` | 已经很近，又来一个小一截的框（只框到一部分或误检）：不当真，接着小步走（D-042） |
| `Arrived: too close to see, crept the last steps` | 太近看不清，盲走几步走完，算到达 |
| `Arrived: stopped at the set distance` | 前进后画面不动了 = 固件超声波闸门在设定距离停住了；**对着误报也会这样「到达」**（12-02 门上的阳光） |
| `Arrived: …` | 到达停车 |

## 6. 常见问题

| 现象 | 原因 | 处理 |
|---|---|---|
| 一直扫、找不到 | 目标太远（> 1.2 m）、检测不到（装膜后的人偶、换了场地） | 拉近到 0.5~1 m；默认目标 `mannequin-v6`；还不行就 `replay.py` 复盘，看离线重跑认不认得出（12-02：`mannequin-cv` 在家里整段认不出） |
| 车去找梯子 / 椅子腿 | 像人腿的细长东西（梯子、白色弯管椅腿）会被认成人偶 | 场地里先挪开；复盘看是哪一帧，记下来补训练 |
| 车开到门 / 墙前停下、判了到达 | 门上、墙上的竖条阳光被认成人偶（12-02 15:00，置信度 0.89），超声波闸门在门前停住 | 拉窗帘、避开阳光直射的那面；复盘 `keys.jpg` 看框住的是不是亮条 |
| 车一直追一个箱子 | 箱子上的白色花体字、标志被认成人偶（vita、bonaqua 饮料箱） | 挪出场地；走着找时一个地方跟丢 2 次会自己换地方（D-051） |
| 车朝人开过去 | 人的腿和拖鞋像人偶 | 人站到车后面、镜头扫不到的地方 |
| 对准时反复「lost」 | 检测时有时无，或转速和标定差太多 | 看 `Turn model … (x… vs calibration)`；一直离 1 很远（0.7 以下 / 1.3 以上）就 `--calibrate` 重新标定 |
| 对准后车头仍偏 | 舵机中心不对 | 控制台调舵机到正对车头，点 Set center |
| 停得太远/太近 | 靠近参数不适合这个目标 | 改 `config/targets.json` 里该目标的 `patrol`（`arrive_cm`、`arrive_box_h`、`far_size`、`close_size`、`final_steps`、`approach_blind_steps`） |
| 贴近后还往前蹭、碰到人偶 | 看不清时会盲走（人偶最多 6 步 × 250 ms），超声波测不到细腿就不会提前停 | 先看复盘 `keys.jpg` 最后几张，确认是盲走那几步碰的；再在 `config/targets.json` 的 `mannequin` → `patrol` 加 `"approach_blind_steps": <更小的数>` |
| Preflight Firmware ✗、面板很久才更新 | 指令发不出去（电脑离开了小车热点、流量被代理接走） | WiFi 连回 `Yahboom_ESP32_WIFI`；`route -n get 192.168.4.1` 应是 `en0` |
| 脚本说 `发往小车的流量走 utun…（代理 TUN）` | 电脑离开了小车热点（自动连回了常用 WiFi），流量被 FlClash TUN 接走 | 关掉常用 WiFi 的「自动加入」，连回小车热点再运行；连着热点还是 `utun…` 才需要退出 FlClash |
| 车身转的角度明显不够（「90°」只有 70° 左右） | 电量低，转速变慢（11-30 晚只有标定值的 0.78 倍） | 充电；`find.py --calibrate` 重新标定转速 |
| 报 `unrecognized arguments: # …` | 复制命令时带上了 `#` 注释（zsh 当成参数） | 只复制命令本身，一次一条 |
| 脚本说 `控制台拒绝开始：emergency stop is active` | 急停没松开 | 控制台里松开 E-STOP |
| 脚本说 `检测模型没加载好` | 模型文件缺失或加载失败 | 看 `captures/sessions/<时间>/console_stdout.txt` |

## 7. 随时停车
- 控制台 **E-STOP**，或 Patrol 面板 Stop patrol；
- 终端 `Ctrl+C`（先发停车再退出）；
- 最后手段：关电池开关。

## 8. 记录与留痕
- 每次自动写**运行记录** `captures/runs/<启动时间>/`（配置、代码版本、每条指令、巡检事件、状态快照）。
- 看报告（不用联网）：
  最近一次的结果、各阶段用时、事件和自动标出的异常：
  ```bash
  cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ../.venv/bin/python tools/run_report.py
  ```
  所有记录，一行一次巡检：
  ```bash
  cd "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car" && ../.venv/bin/python tools/run_report.py --all
  ```
- 复盘（录像 + 运行记录对齐，出拼图、时间线、数字）：`tools/replay.py all`，见第 2 节「跑完复盘」。
- 录像在 `captures/recordings/`（转 mp4：`ffmpeg -i x.avi -c:v libx264 -pix_fmt yuv420p x.mp4`，放 `captures/recordings/mp4/`）。
- **每次实验都要在项目全过程页留痕**：`docs/history/index.html` 底部的 `RUNS`（真车运行）和 `EVENTS`（时间线）各加一条，
  然后 `./tools/publish_history.sh` 发布到 <https://search-car-demo.vercel.app/history/>。不会改的话，测完告诉 Claude「测完了」。

## 已知限制
- **旧巡检只适合空场地**：不认识障碍物（只有固件超声波急停，细腿常测不到）；有障碍物用 `find.py --stage 3`（固件 v3 避障：11-30 真车 3/3；**stage 3 本身真车还没跑过**；模拟器里 12-02 D-050 / D-051 之后 197 s 到达，最后小步盲走时车头碰到人偶 1 次——真车上看到 `Very close, creeping forward` 后碰到人偶，就把 `mannequin` 的 `approach_blind_steps` 调到 3）。
- **人偶被障碍物挡住时**：整个挡住就看不到，只能靠巡航换个位置从侧面看到；露出一部分时认出率低（训练数据里几乎没有被挡住的人偶）。横移绕障只管「看得到人偶、路被挡住」这一种。
- **识别看场地**：每换一个场地都可能冒出新的误报（12-02：梯子、窗户 / 门上的竖条阳光、饮料箱的字、人的腿）或认不出（人偶挨着深色家具）。只拿一个场地的录像补训练会把别的场景忘掉（v4 / v5 在振轩的测试图上 16 / 32 张，D-049）；补训练一定要和振轩的数据一起练、过他那 86 张测试图。
- **停车距离还没量过**：12-02 D-047 之后 6 次到达都没撞，距离是目测的约 5~10 cm。
- 侧面目标：12-02 真车人偶在 +81° 被认出，对准 5 步转过去、到达（D-040 的摄像头跟着目标起作用了）；瓶子只验证过车前方 −27°~−8°。
- 人偶（装膜）：11-26 真车 8 轮 3 轮到达，11-30 演示 4 轮到达。贴近时检测框忽宽忽窄、中心乱跳，车会来回修正；人偶腿细，超声波可能测不到，出现过框占满画面还在往前走（2026-11-26 19:27 第 2 轮；11-27 已加视觉到达，用那一轮的真实检测框回放：转 1 次、第 17 帧判到达，修后未上真车），旁边看着随时准备 Ctrl+C。11-30 17:54 贴近后被一个低置信度小框带偏、改迈大步冲到腿上（复盘查出），12-01 已修（D-042），真车未测。不装膜的 `mannequin` 没上真车；空场误检没测。
- 预训练模型认的是「任何瓶子 / 任何人」，旁边有别的瓶子或人可能被当成目标。
- 瓶子窄，超声波可能测不到，瓶子主要靠画面里框的高度判断到达；固件 15 cm 急停兜底。
