# 协作流程

> 公开仓库只有 `main` 一个长期分支，外部贡献按 [`CONTRIBUTING.md`](../CONTRIBUTING.md) 提 PR 到 `main`。
> 下面是 2026 年 11~12 月团队开发期间用的流程，保留作记录。

4 个人、约一个月，目标是简单、不踩硬件。所以只用 `main` + `dev` + 短命分支。

## 1. 分支
| 分支 | 作用 | 谁能合并 |
|---|---|---|
| `main` | 随时可演示的稳定版，只接收 `dev` 的里程碑合并，打标签 `v0.x` | 吴嘉俊（硬件负责人）确认 |
| `dev` | 集成分支，所有 PR 的目标 | 经 1 人 review 后合并 |
| `<area>/<简述>` | 短命功能分支，从 `dev` 切出，合并后删除 | 作者 |

`<area>` 前缀：`hw/`（固件、协议、运动）· `vision/`（增强、检测、跟踪、界面）· `data/`（采集、标注、实验）· `demo/`（视频、演示、PPT）· `docs/`（只改文档）。
例：`hw/firmware-watchdog`、`vision/enhance-clahe`、`data/annotation-rules`。

```bash
git switch dev && git pull
git switch -c vision/enhance-clahe
# ...开发、提交...
git push -u origin vision/enhance-clahe
gh pr create --base dev          # 或在网页上开 PR
```

## 2. 提交信息
`<type>(<scope>): <说明>`，type 用 `feat` `fix` `docs` `test` `refactor` `chore`，scope 用模块名。
例：`feat(enhance): 增加 CLAHE 与可配置锐化`、`fix(protocol): 舵机角度补零`。
一个提交只做一件事；提交前跑 `pytest` 和 `ruff check .`。

## 3. Pull Request
- 目标分支 `dev`；用 PR 模板，写清做了什么、怎么验证、哪些没验证。
- 改了模块状态，就更新 `docs/PROJECT_STATUS.md`（同一个 PR）。
- 动了 `protocol.py`、命令对象、固件引脚或串口协议：必须在 PR 里 @ 所有人。
- 合并方式：功能分支 → `dev` 用 squash；`dev` → `main` 用普通 merge commit 并打标签。
- 冲突在自己的分支里解决：`git fetch && git rebase origin/dev`（已推送的共享分支用 merge，别 rebase）。

## 4. 同一时间只有一个人动硬件
小车和摄像头只有一套。要上传固件或跑运动测试，先在群里说一声，别两个人同时占串口或热点。
运动测试前：车轮架空、先发短促指令、手放在电源开关上。

## 5. 数据与大文件
- 图片、视频、标注、权重**不进 git**（`.gitignore` 已排除）。放共享网盘，仓库里只放 `docs/DATA.md` 记录目录结构、命名、划分和下载位置（由 Chen Wenjie 维护）。
- 训练/测试划分按**拍摄片段**，同一段视频的相邻帧必须在同一集合；测试集封闭，不参与调参。
- 需要入库的小样例（< 200 KB）放 `docs/assets/`。

## 6. 给 AI 代理的约定
- 开工先读 `AGENTS.md` 指向的文档；结束前更新 `PROJECT_STATUS.md`。
- 不要因为 CI 失败就删测试；先弄清失败原因。
- 不确定的硬件行为，写成「未验证」，不要写成事实。

## 7. 仓库设置（吴嘉俊在 GitHub 网页上完成）
- Settings → Collaborators：邀请其他三位组员（Write 权限）。
- 默认分支设为 `dev`，这样组员 clone 后默认在集成分支上。
- 若账号/套餐支持分支保护：`main` 和 `dev` 要求 PR、至少 1 次 approve、CI 通过；不支持时靠本文约定。
