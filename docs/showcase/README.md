# AURORA X · Rescue Rover

英文桌面展示页，适合用电脑或投影讲解。两份 HTML 均内嵌所需素材，保存单个文件即可在新版桌面 Chrome 中离线打开。交互式 3D 视图需要 WebGL。

| 文件 | 内容 |
| --- | --- |
| [Search-Car-Showcase.html](Search-Car-Showcase.html) | 完整版。先讲 CV 的四轮实验、技术栈和逐帧复核，再讲运动控制、实车录像及 3D 仿真 |
| [Computer-Vision.html](Computer-Vision.html) | CV 独立版，适合单独讲解视觉部分 |
| [AURORA-X-Preview.jpg](AURORA-X-Preview.jpg) | 最终封面预览 |

在已有的本地仓库内执行以下命令即可拉取展示分支。

```bash
git fetch origin html
git switch --track origin/html
```

如果本地已有 `html` 分支，用 `git switch html` 和 `git pull --ff-only origin html` 更新。切换后，在文件管理器打开 `docs/showcase/Search-Car-Showcase.html`。从 GitHub 网页也可以下载 HTML 后用 Chrome 打开。

完整页的三个封面人偶通往 Computer Vision、Motion Control 和 Film Archive。按 **F** 进入演示模式，**← / →** 切换章节，**P** 开启计时。
