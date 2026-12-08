# AURORA X · Rescue Rover

英文桌面展示页，适合用电脑或投影讲解。两份 HTML 均内嵌所需素材，保存单个文件即可在新版桌面 Chrome 中离线打开。交互式 3D 视图需要 WebGL。

| 文件 | 内容 |
| --- | --- |
| [Search-Car-Showcase.html](Search-Car-Showcase.html) | 完整版。依次讲项目背景、计算机视觉和动作控制，含团队分工、实车录像、逐帧复核和 3D 仿真 |
| [Computer-Vision.html](Computer-Vision.html) | CV 独立版，适合单独讲解视觉部分 |
| [AURORA-X-Preview.jpg](AURORA-X-Preview.jpg) | 三个人偶的封面入口 |
| [Project-Background-Preview.jpg](Project-Background-Preview.jpg) | 项目背景中的烟尘遮挡示意图 |

在已有的本地仓库内执行以下命令即可拉取展示分支。

```bash
git fetch origin html
git switch --track origin/html
```

如果本地已有 `html` 分支，用 `git switch html` 和 `git pull --ff-only origin html` 更新。切换后，在文件管理器打开 `docs/showcase/Search-Car-Showcase.html`。从 GitHub 网页也可以下载 HTML 后用 Chrome 打开。

三个封面人偶从左到右进入 **Project Background**、**Computer Vision** 和 **Motion Control**。影片库仍可从顶部的 **Film Archive** 打开。

背景章共 8 页。在标题页点击 **Watch project film** 可直接播放第 02 页的项目主片（约 2 分 05 秒），支持离线播放、拖动进度、静音和全屏。影片库第一项也可播放主片。

点击底部进度条可直接跳转，第 01 页和第 03 至 07 页的 **Notes & sources** 可查看原讲者备注和出处。外部参考链接需要联网，其中两处团队素材库链接需对应账户权限。现场演示的图片和影片已内嵌，可离线打开。

背景第 07 页的实拍短片在画面内静音循环，播放器下方可暂停或继续。第 08 页的组员照片保持彩色，悬停时在原框内放大。

按 **F** 进入演示模式，**← / →** 切换章节，**P** 开启计时。
