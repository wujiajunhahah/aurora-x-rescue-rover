# 现场清单：出发前 / 到现场 / 回来（一页）

细节和排错见 [EXPERIMENT_OOLONG.md](EXPERIMENT_OOLONG.md)；这一页只管「别漏东西」。
命令都写了完整路径，在哪个目录都能跑；一次复制一条（zsh 不认命令后面的 `#` 注释）。
**队友在自己电脑上先看 §0**（相对路径写法、权重怎么拿）。

## 0. 队友第一次上手（在自己电脑上，命令都在仓库根目录跑）
下面 §1~§4 的命令写的是吴嘉俊电脑上的完整路径；在你的电脑上，进仓库根目录后用这一节的相对路径写法。
1. 拿代码（分支 `feat/patrol-console`）：
   ```bash
   git fetch origin && git checkout feat/patrol-console && git pull
   ```
2. 装环境（在仓库里建 `.venv`，装依赖；可重复运行）：
   ```bash
   ./scripts/setup.sh
   ```
3. **拿演示权重**：`models/mannequin-v6.pt` 不入库（新权重都不入库），在仓库的 GitHub release
   [`vision-mannequin-v6-20261202`](https://github.com/wujiajunhahah/low-visibility-search-car/releases/tag/vision-mannequin-v6-20261202) 里
   （要有仓库权限、装好 `gh` 并登录）。在仓库根目录下载并核对：
   ```bash
   gh release download vision-mannequin-v6-20261202 --pattern mannequin-v6.pt --pattern SHA256SUMS --dir models
   ```
   ```bash
   cd models && shasum -a 256 -c SHA256SUMS && cd ..
   ```
   输出 `mannequin-v6.pt: OK` 就对了。没有 `gh` 就在网页上下载这两个文件放进 `models/`。
   没有它也能跑，但只能用对照目标：所有 `find.py` 命令后面加 `--target mannequin-cv`（识别差很多，12-02 家里认不出人偶）。
4. 出发前离线自检（断网沙盒里查依赖、模型、控制台、三个阶段演练、固件编译，约 4 min）：
   ```bash
   .venv/bin/python tools/ready_check.py
   ```
5. 到现场：关掉常用 WiFi 的「自动加入」，连 `Yahboom_ESP32_WIFI`，然后：
   ```bash
   .venv/bin/python tools/ready_check.py --car
   ```
   ```bash
   ./scripts/field_run.sh find.py --stage 1
   ```
   ```bash
   ./scripts/field_run.sh find.py --stage 3
   ```
   `--stage 1` 原地找；**`--stage 3` 就是「一个指令同时避障、识别、巡航扫描」**：固件避障巡航一直走，摄像头同时左右扫、一直识别，
   认出就停下对准、靠近、到达，靠近途中被障碍物挡住会横移绕开（D-052、D-053）。每轮自动录像、记运行记录、记实验总表一行。
6. 跑完复盘（不连车）：
   ```bash
   .venv/bin/python tools/replay.py all
   ```
   结果在 `captures/replays/<录像名>/`（`keys.jpg` 关键画面、`summary.md` 数字）；实验总表 `captures/experiments/LOG.md`。
   `captures/` 不入库，结果要发给大家就截图或打包。

## 1. 出发前（有网时，约 7 分钟）
```bash
"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/ready_check.py"
```
它在 macOS 断网沙盒里（除本机外不能外连、代理变量清空）检查：Python 依赖、每个目标的检测模型离线加载和推理（演示目标的权重缺了就不通过）、
控制台 + 真检测器 + 网页、方案 D 全流程模拟演练、固件 v3 离线编译、磁盘空间。**全绿 = 现场不需要任何下载。**
2026-12-02 16:22 实测全绿（约 4 min，7 个目标的模型含演示目标 `mannequin-v6`，D-050 / D-051 之后；记录 `captures/ready/ready_20261202_162258.txt`）；其中用模拟器把找人偶三个阶段各跑一轮（约 4 min，模拟器贴近人偶时照真车，会盲走）。

**要带的东西**（软件之外，脚本查不了）：
- [ ] 小车（电池充满）、木质人偶、模糊膜
- [ ] USB 线（Uno ↔ 电脑；烧录固件 v3 要用）
- [ ] 胶带：**白色和黑色各一卷**（虚拟墙要和地面反差大，到现场按地面颜色选；脚本会测对比度）
- [ ] 卷尺（贴 3×3 m 框、量距离）、剪刀、一个纸箱（避障测试当障碍物）
- [ ] 电脑充电器
- [ ] 演示权重 `models/mannequin-v6.pt` 在这台电脑上（不入库；换电脑从训练它的电脑拷，`ready_check` 会查）

## 2. 到现场
1. FlClash 开着没关系；**关掉常用 WiFi 的「自动加入」**（小车热点没外网，macOS 会自动跳回常用 WiFi，那时流量才会被代理接走）。
2. 小车摄像头串口线插好、电池打开（RGB 灯白色），电脑 WiFi 连 `Yahboom_ESP32_WIFI`。
3. 自检（车不会动；只做一次 WebSocket 握手，不发指令）：
   ```bash
   "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/ready_check.py" --car
   ```
   查：发往小车的流量不走代理 TUN、视频流真有画面、控制通道能握手、USB 串口。
4. 场地清一下：**梯子、白色弯管腿的椅子**这类像人腿的细长东西先挪开（12-02 家里：会被认成人偶，D-044）；**人站到车后面、镜头扫不到的地方**——人的腿和拖鞋也像人偶（12-02 13:16，D-048）；印着白字 / 标志的箱子（vita、bonaqua 饮料箱）也挪开（D-049）；**门上、墙上的竖条阳光**会被认成人偶，拉上窗帘或避开阳光直射的那面；人偶单独放在空处，别贴着家具。
5. 找人偶，按顺序（`field_run.sh` 包一层：每秒记网络状态，出问题能还原；回车一轮、q 结束；Ctrl+C 停车，控制台跟着退出，这一轮照样问、照样记进实验总表，接着跑就重新运行）：
   充完电第一次，先标定转速再原地找（标定时**车头对着东西多的方向**：对着白墙、家具特写或装着膜都可能标不出，标不出会说沿用的是什么值）：
   ```bash
   "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/scripts/field_run.sh" find.py --stage 1 --calibrate
   ```
   原地找几轮都到了，换走着找：
   ```bash
   "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/scripts/field_run.sh" find.py --stage 2
   ```
   摆上障碍物（纸箱），换避障找（**一个指令同时避障 + 识别 + 巡航扫描**：固件避障巡航一直走、摄像头一直扫着认，认出就停下靠近；靠近途中被挡住会横移绕开，D-052 / D-053）：
   ```bash
   "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/scripts/field_run.sh" find.py --stage 3
   ```
   每轮跑完如实答：真到了没有、车头离人偶几 cm（卷尺量）、stage 3 碰了几次。
   固件 v3 11-30 已烧好，现场不用再烧。要单独测避障 / 虚拟墙（每步开始前会说明怎么摆、要你确认安全；回车开始 / s 跳过 / q 结束；**Ctrl+C = 急停**）：
   ```bash
   "/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/offline_session.py" --steps lifted,avoid
   ```
   全套顺序：环境 → 烧录固件 v3（会提示拔摄像头串口线、车轮架空；上传由你在终端输入 yes 确认）+ USB 测胶带对比度
   → 架空试巡航 → 超声波避障 ×3 → 虚拟墙 ×3 → 3×3 m 找人偶 ×5 → 旧巡检基线 ×1。

随时停车：终端 Ctrl+C / 控制台 E-STOP / 最后手段关电池开关。

人偶停得太近或碰到：12-02 起框占满画面后只再走 2 小步（`final_steps`，原来 4 步在家里地板上撞上，D-047），第一步也按对准时的框选步长；还碰就看是哪条路——贴近后检测不到时会小步盲走（最多 6 步 × 250 ms，超声波测不到细腿时不会提前停）：在 `config/targets.json` 的 `mannequin` → `patrol` 里加 `"approach_blind_steps": <更小的数>`，重新运行 find.py（D-042）。

## 3. 演示（都不需要网）
| 内容 | 怎么打开 |
|---|---|
| **找人偶（唯一的指令，一步一步来）** | `"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/find.py" --stage 1`，跑稳了换 `--stage 2`（走着找）、`--stage 3`（避障找）；充完电第一次加 `--calibrate`。回车一轮、q 结束（标定前也会先问），每轮自动录像；跑完问真到了没有、离人偶几 cm、（stage 3）碰了几次，记进 `captures/experiments/LOG.md` |
| 网页上按按钮找人偶 | `./scripts/run_search.sh`，自动模式 →「Find the mannequin」选 1 / 2 / 3 → Start |
| 四轮点动（回车转 0.5 s，q 退出，先架空） | `"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/wheel_test.py"` |
| 网页控制台（实时画面 + 识别框 + 巡检） | `./scripts/run_console.sh --target mannequin-v6`，浏览器开终端里打印的地址；不连车演示加 `--mock` |
| 项目全过程页（含演示动画） | 仓库根目录 `python3 -m http.server 8001`，开 `http://localhost:8001/docs/history/` |
| 3D 回放平台（11-29 方案 A~D 避障巡航对比） | 同一个服务，开 `http://localhost:8001/tools/viz3d/` |
| 演示动画（回放 find.py 三个阶段在模拟器里的真实运行）/ 3D 零件 | 同一个服务，开 `http://localhost:8001/docs/viewer/demo.html`（加 `?scene=s2` 直接看走着找）、`/docs/viewer/`；线上 https://search-car-demo.vercel.app/demo.html |

线上版 https://search-car-demo.vercel.app/history/ 要网；本地版内容一样（视频从 `captures/recordings/mp4/` 读）。

## 4. 回来（有网时）
找人偶每轮一行在 `captures/experiments/LOG.md`（实验总表），详细记录在 `captures/sessions/find_s<阶段>_<时间>/`；方案 D 测试在 `captures/sessions/offline_<时间>/`（`report.md` 带验收判定）。
复盘（不用网；每轮出拼图、时间线和数字，在 `captures/replays/`）：
```bash
"/Users/wujiajun/Downloads/TLE- PD/.venv/bin/python" "/Users/wujiajun/Downloads/TLE- PD/low-visibility-search-car/tools/replay.py" all
```
告诉 Claude「看实验总表」或「测完了」，它会先复盘、再读这些记录，更新历史页和项目状态。录像不入库。
