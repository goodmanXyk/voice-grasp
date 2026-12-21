# 乐白语音抓取 V2.0（展会单臂桌面整理系统）

本目录是当前正式单臂联调版本（**V2.0**），Agent、相机视觉、抓取视觉、Worker、TMS 和 ASR 均从本项目运行。

## 版本与分支

本仓库与 `UnorderPick` 一样保留两个版本分支，可随时切换：

| 分支 | 版本 | 内容 |
|---|---|---|
| `main` | **V2.0** | YOLOX 抓取视觉 + 颜色聚类掩码 + YOLOX 训练工作区 + 交融半径/夹爪动作优化（当前正式版） |
| `v1.0` | **V1.0** | 原始版本：SAM3 抓取视觉 + ArUco 托盘放置 + 相机序列号固定 |

切换：

```powershell
git checkout main      # V2.0
git checkout v1.0      # V1.0
```

训练数据、标注、预训练权重和模型权重不进入 Git；权重放置位置见 `grasp_vision/models/README.md` 和 `yolox_train/README.md`。

## V2.0 更新内容（2026-12-16）

- 抓取视觉由 V1.0 的 SAM3 文本提示分割切换为 **YOLOX 检测 + 框内 Lab 颜色聚类分割（k-means）**；掩码长边给出抓取角度，掩码中心结合深度和手眼标定给出基座系抓取点。
- 新增 `yolox_train/` 训练工作区：按相机序列号 `254522074364` 的数据采集脚本、labelImg 启动脚本、VOC→COCO 转换、YOLOX 训练/自动预标注脚本；6 类物体：`red_cube / green_cube / blue_cube / white_cube / luckin_blue / luckin_orange`。
- 抓取模型由 `yolox` conda 环境加载 `grasp_vision/models/best_ckpt.pth`，文件变化后自动热加载；`/health` 返回实际 checkpoint 和类别；`POST /api/vision/reload_model` 可手动重载。
- 托盘放置流程保持 V1.0 的 ArUco 4x4_100 方案，不受 YOLOX 影响；托盘拍照位、穴位坐标和放置姿态仍由 ArUco 计算。
- Worker 动作优化：连续接近→下潜、抬起→回拍照位、接近→释放使用 `motion.blend_radius_m`（默认 0.02 m）交融半径；无携带物时回拍照点同时将夹爪全开。
- v1.0 已有的相机序列号固定、`/health` 设备序列号字段和手眼标定保持一致。
- `white_cube` 抓取点通过 `vision_config.json` 的 `class_grasp_z_offsets_m` 额外抬高 15 mm。

## 当前闭环

```text
用户文字/浏览器麦克风
  -> Agent :8200（Qwen3 + 工具调用）
  -> TMS FastAPI :8100（单设备任务）
  -> 10.88 Worker :8500（监督器守护）
  -> 10.88 D435 :8000（RGB-D 快照）
  -> YOLOX/颜色聚类抓取视觉 :1233
  -> 抓取并采样夹爪开度确认
  -> 托盘拍照位调用 ArUco 4x4_100 标记可见性识别（深度用于坐标换算）
  -> 选择 EMPTY 穴位，按托盘方向放置并复核
  -> 回到抓取观察位循环
  -> NO_OBJECTS 后完成 TMS 任务
```

Worker 在第一次抓取前先做托盘容量预检，避免六穴已满时抓取第七个物体。抓取后依次执行夹爪反馈、托盘识别、放置和放置复核；托盘满时任务保持运行并等待人工释放，释放后重新拍摄托盘，再重新观察桌面。

## 正式模块

- `agent/`：Qwen3 工具调用、自然语言查询/控制、任务创建和前端。
- `camera_vision/`：10.88 D435 相机服务、RGB-D 快照和 ArUco 六穴识别。
- `grasp_vision/`：YOLOX 检测、框内 Lab 颜色聚类分割、长边角度与掩码中心 3D 点计算；模型权重槽位见 `grasp_vision/models/README.md`。
- `yolox_train/`：dongmeng 专用 YOLOX 数据采集、labelImg 标注、VOC→COCO、训练和自动预标注脚本（数据/权重默认不进 Git；见 `yolox_train/README.md`）。
- `yolox_pick/yolox/`：YOLOX v0.3.0 源码（抓取视觉运行时需要；源码中的权重文件 `.pth` 不入 Git）。
- `robot_worker/`：单臂动作状态机、夹爪反馈、TMS 领取/回报和异常恢复；`worker_supervisor.py` 负责进程级自动重启。
- `tms/`：正式 FastAPI + Next.js 调度系统。
- `voice/asr_service.py`：WSL `/opt/offline-ai` 的离线 ASR 接入。
- `scripts/`：联调启动和停止脚本。

## 运行环境

- **grasp 抓取视觉**：conda 环境 `yolox`（`C:\Users\admin\miniconda3\envs\yolox\python.exe`，torch 2.15.0+cu132 / torchvision 0.29.0+cu132 / YOLOX 0.3.0）。
- **相机、Agent、Worker、TMS**：原共享环境（`scripts/start_pick_demo.ps1` 默认使用 `C:\Users\admin\miniconda3\envs\sam3\python.exe`，该名称是历史遗留，环境内包含 Agent/Worker 依赖）；TMS 使用 `.venv-tms`。
- 启动脚本已按服务分别指定 Python：grasp 使用 `yolox` 环境，其余服务保持原环境。

## 启停

最简单的方式是直接双击项目根目录下的 `一键启动.bat`（英文别名：`start_demo.bat`）。它会启动全部正式服务，并自动打开 Agent 与 TMS 页面；需要停止时双击 `一键停止.bat`（英文别名：`stop_demo.bat`）。

也可以在 PowerShell 中运行下面的脚本：

```powershell
D:\dongmeng\scripts\start_pick_demo.ps1
D:\dongmeng\scripts\stop_pick_demo.ps1
```

启动后访问：

- Agent：`http://192.168.10.243:8200/`
- TMS 前端：`http://192.168.10.243:3100/`
- TMS API 文档：`http://192.168.10.243:8100/docs`

## 端口

| 服务 | 地址 |
|---|---|
| 相机/托盘视觉 | `192.168.10.243:8000` |
| YOLOX 抓取视觉 | `192.168.10.243:1233` |
| TMS API | `192.168.10.243:8100` |
| TMS 前端 | `192.168.10.243:3100` |
| Agent | `192.168.10.243:8200` |
| Worker 状态 | `192.168.10.243:8500` |
| WSL ASR | `127.0.0.1:8300` |

## 关键运行约束

- 当前只使用 10.88 机械臂和序列号 `254522074364` 的 D435。
- 手眼矩阵统一读取 `camera_vision/handeye_calibration.json`。
- 抓取视觉：YOLOX 检测框内用颜色聚类生成掩码、长边角度和掩码中心有效点云；模型权重放 `grasp_vision/models/best_ckpt.pth`（`vision_config.json` 的 `model.checkpoint` 可改路径），服务自动热加载。放置仍按托盘 ArUco 码。
- 抓取角度：颜色掩码最小外接矩形长边，按快照拍照位姿态换算为 `rz`；方形物体的 90° 等效朝向由夹爪对称性接受。
- 抓取下潜：低位/电池类目标 12 mm，普通目标 14 mm；`white_cube` 通过 `class_grasp_z_offsets_m` 额外抬高 15 mm；夹爪反馈在返回初始拍照位后确认，放置开度由实际物体尺寸计算。
- Worker 动作支持 `motion.blend_radius_m`（默认 0.02 m）交融半径：抓取接近→下潜、抓取抬起→回拍照位、放置接近→释放三条连续动作在拐点圆滑过渡；设为 0 恢复逐段停顿。无携带物回拍照点时夹爪同时全开。
- 相机颜色输入保持 BGR，白平衡按当前展会配置关闭。
- 真实动作配置在 `robot_worker/config.example.json` 中由 `simulate=false`、`allow_motion=true` 控制。
- 语音输入只启动 ASR；语音合成不属于当前运行流程。

## 训练与模型更新

```powershell
cd D:\dongmeng\yolox_train
C:\Users\admin\miniconda3\envs\yolox\python.exe scripts\capture_dataset.py   # 默认从相机服务采集；--source device 直接开相机
C:\Users\admin\miniconda3\envs\yolox\python.exe training\voc_to_coco.py --val-ratio 0.2
C:\Users\admin\miniconda3\envs\yolox\python.exe training\train.py -f training\yolox_dongmeng.py -d 1 -b 8 --fp16 -c ..\yolox_pick\yolox\pretrained\yolox_s.pth
```

- 训练完成后把 `YOLOX_outputs/yolox_dongmeng/best_ckpt.pth` 复制到 `grasp_vision/models/best_ckpt.pth`，grasp 服务会自动热加载（也可 `POST http://192.168.10.243:1233/api/vision/reload_model`）。
- 当前模型在 150 张 6 类标注上训练：验证集最佳 AP@50-95 约 89.8；模型权重不入 Git。
- 只新增类别时同步更新 `yolox_train/dataset/classes.txt`（每行一个类别，顺序即类别 id）和 `grasp_vision/vision_config.json` 的类别偏移（如需要）。

托盘运行路径只保留 ArUco 接口。临时快照、NPZ、历史日志和旧托盘识别脚本不属于正式源码。
