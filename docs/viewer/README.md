# 3D 查看器与最终演示动画（three.js）

- `demo.html`：**最终演示的模拟动画**。真实车模在限定区域里按我们设计的方式完成 搜索 → 对准 → 靠近 → 停车，
  下方两块屏对应演示时的双画面：左边是装模糊膜后的原始画面，右边是增强画面和检测框，顶部显示 搜索中 / 对准中 / 靠近中 / 已到达。
  按钮：Replay、Obstacle test（前方出现障碍，超声波安全停车）、Remove target（目标消失，停车后重新搜索）、三种镜头、速度。
  **这是示意动画，不是真实检测输出**：车载视图、检测框、偏差和 6.6 fps 都是模拟的，30 cm 停车距离只是示例。
- `index.html`：3D 零件查看器（旋转、按类别显示、点击看零件作用、爆炸视图）。


交互式 3D 模型：旋转、缩放、平移；按类别显示或隐藏零件；点击零件看名称和在项目里的作用；
传感器标签；爆炸视图；示意的模糊膜位置。

## 打开
浏览器不允许双击打开本地的 ES 模块和 GLB，需要本地服务（无需联网，three.js 已随仓库提供）：
```bash
./tools/serve_viewer.sh        # 然后打开 http://localhost:8000/demo.html （零件查看器是 http://localhost:8000）
```

## 文件
| 文件 | 说明 |
|---|---|
| `index.html` | 查看器（three.js + GLTFLoader + OrbitControls + CSS2DRenderer） |
| `car.glb` | 由官方 STEP 模型转换并简化的模型（约 13 MB，约 59 万三角面，Z 向上、单位米） |
| `vendor/three/` | three.js 0.187 的所需文件（MIT） |

## 重新生成 `car.glb`
STEP 原文件（约 260 MB）不在仓库里，向吴嘉俊要。
```bash
python3 -m venv /tmp/occ && /tmp/occ/bin/pip install cadquery-ocp trimesh numpy fast-simplification
/tmp/occ/bin/python tools/step_to_glb.py <Roboduino麦轮版.STEP> docs/viewer/car.glb 0.2
```
转换约 1 分钟。脚本按零件和面颜色分组、简化，节点名为 `G##|零件号.颜色号`。

## 注意
- 零件分组 `G00`~`G30` 的中文/英文名称是根据装配名、位置和尺寸**推断**的（STEP 里的中文名在读取时已乱码），
  对应关系在 `index.html` 顶部的 `G` 表里，发现不对直接改。
- 车头方向为模型的 +Y，摄像头和超声波在车头；查看器里转成 Y 向上后车头朝 -Z。
- 「模糊膜」只是示意：位置取摄像头模块前方 6 mm，大小取摄像头包围盒，**不代表真实安装位置**。
