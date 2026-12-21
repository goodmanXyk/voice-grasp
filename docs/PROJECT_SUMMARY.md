# 乐白语音抓取 V2.0（FrontierAI 展会单臂桌面整理系统）

版本整理日期：2026-12-16

## 1. 版本定位

这是当前可联调的 **V2.0** 单臂正式版本（Git 分支 `main`；原始 `v1.0` 分支保留 V1.0 的 SAM3 抓取流程）。只使用 10.88 机械臂和序列号 `254522074364` 的 RealSense D435，不再包含 10.89 放置臂和交接平台流程。用户可以在 Agent 中用文字或浏览器麦克风发起任务；Qwen3 8B 负责理解请求并调用查询/控制工具，TMS 负责创建和追踪一个单设备任务，Worker 负责真实动作。V2.0 的抓取视觉使用 YOLOX 检测 + 颜色聚类掩码，训练工作区在 `yolox_train/`。

## 2. 运行拓扑

| 模块 | 地址/入口 | 责任 |
|---|---|---|
| Agent | `192.168.10.243:8200` | 对话、工具调用、任务创建、状态解释、前端 |
| TMS API | `192.168.10.243:8100` | 任务、子任务、设备锁、状态回报 |
| TMS 前端 | `192.168.10.243:3100` | 调度管理界面 |
| 相机服务 | `192.168.10.243:8000` | RGB-D 实时预览、快照、ArUco 托盘识别 |
| YOLOX 抓取视觉 | `192.168.10.243:1233` | YOLOX 检测 + 框内颜色聚类掩码、抓取姿态 |
| Worker | `192.168.10.243:8500` | 10.88 动作状态机和设备回报 |
| ASR | `127.0.0.1:8300` | WSL 离线语音转文字 |

语音输入使用 WSL ASR；当前版本不包含 TTS 服务或 Agent TTS 接口。

## 3. 正式代码边界

- `agent/agent_server.py`、`agent/intent_queue.py`、`agent/templates/index.html`：Qwen 工具调用、自然语言控制和 Agent 前端。
- `camera_vision/camera_server.py`、`camera_vision/aruco_tray_vision.py`、`camera_vision/vision_common.py`：相机采集、BGR 颜色链、RGB-D 快照、ArUco 穴位定位与标记可见性占用判断、坐标变换。
- `grasp_vision/grasp_service.py`：YOLOX 检测、框内 Lab 颜色聚类分割（k-means）、长边角度、掩码中心 3D 点和深度诊断；权重槽位见 `grasp_vision/models/README.md`。
- `robot_worker/worker.py`、`robot_worker/robot_adapter.py`、`robot_worker/status_server.py`、`robot_worker/tms_client.py`：动作、夹爪反馈、TMS 领取/回报、取消和恢复。
- `robot_worker/worker_supervisor.py`：Worker 异常退出后的进程级自动重启。
- `tms/backend/`、`tms/frontend/`：用户提供的正式 FastAPI + Next.js TMS，不使用简化替代版。
- `voice/asr_service.py`：WSL ASR 接入。
- `scripts/start_pick_demo.ps1`、`scripts/stop_pick_demo.ps1`：统一启停。

临时图像、NPZ、运行日志、本地数据库、环境文件和依赖缓存均由 `.gitignore` 排除，不进入源码提交。旧点云/传统托盘识别实现已从正式仓库移除。

## 4. 实际动作状态机

1. Worker 从 TMS 领取单设备任务并确认机械臂、相机、夹爪状态。
2. 先移动到托盘拍照位做容量预检，防止六穴已满时抓取第七个物体。
3. 移动到抓取观察位，创建最新 RGB-D 快照，YOLOX 只在抓取 ROI 内做检测，框外扩后用 Lab 颜色聚类（k-means）生成物体掩码。
4. 掩码形状和长边角度只由颜色决定；抓取点固定使用掩码中心的有效深度点云。
5. 机械臂按接近→下潜（支持 `motion.blend_radius_m` 交融半径）到达抓取点，下潜 12 mm，闭合夹爪。
6. 在抓取位连续采样夹爪开度；至少两次有效正开度才确认抓取成功，失败则回到观察位重试。
7. 保持夹持移动到托盘拍照位，调用 `POST /api/vision/aruco_tray`。
8. 识别到穴位 ArUco ID 时标为 EMPTY，未识别到时标为 OCCUPIED；深度只用于坐标换算和网格定位。
9. 按托盘 yaw 计算放置姿态，按物体实际最大尺寸计算放置开度，抵达释放高度后才打开夹爪。
10. 放置后重新拍照复核；成功后回到抓取观察位继续循环。
11. 若托盘没有 EMPTY 穴位，Worker 进入 `WAITING_TRAY_SPACE`，保持任务运行，不抓取新物体；收到释放通知后重新识别托盘，再重新识别桌面。
12. 桌面视觉明确返回 `NO_OBJECTS` 且夹爪无未完成携带物时，Worker 完成 TMS 子任务，Agent 回复用户。

## 5. 历史异常与解决方案

### 托盘穴位定位与占用判断

- 托盘几何定位统一使用 `DICT_4X4_100` 的 1–6 号 ArUco 标记，不再调用传统图像检测或旧点云托盘几何算法。
- 当前帧识别到某个 ArUco ID 时对应穴位标为 EMPTY，未识别到的 ID 标为 OCCUPIED，不再使用深度噪声判定占用。
- 深度仍用于标记中心的三维坐标转换；部分标记被遮挡时，通过其余可见标记拟合 2×3 网格补全位置。所有标记都不可见时，缓存网格仅提供位置，不改变“未识别到即占用”的状态规则。
- 穴位坐标、托盘朝向和叠加图均由 ArUco 流程生成；放置使用标记对应穴位和托盘方向，不再回退到旧固定放置点。

### 错误抓取托盘或第七个物体

- 抓取视觉固定使用 `grasp_roi`，当前覆盖图像全宽、纵向 3%-74%，不把下方托盘区域作为抓取候选；同时拒绝基座系 z 高于 `segmentation.max_object_z_m` 的候选（如画面里的机械臂/夹爪）。
- 首次抓取前做托盘容量预检；放置前再次确认 EMPTY。满穴时不抓取、不回旧固定点。

### 抓取判断和夹爪状态

- 抓取完成后在抓取位连续读取开度，避免单次滞后读数把成功抓取误判为失败。
- 任务启动时只将“Worker 自己记录的携带物”作为未完成放置依据；中间开度但没有携带记录时不阻塞新任务。
- 放置开度不再固定为 60，按 `object_max_span_m` 等实际尺寸映射到 0-100，并叠加安全余量；抓取仍固定 0/100。

### 放置过深、碰撞和固定点污染

- 抓取下潜当前为 12 mm；放置使用穴位底部深度、物体高度和释放阈值计算，保留释放抬升量。
- 抓取/放置到达点使用完整一次 movel；抓取接近阶段保留安全垂直下潜。
- 任何托盘识别或放置异常都不再跳转旧固定投放点；保持真实夹持状态并回报异常。

### 相机颜色和白平衡

- 服务端颜色链统一 BGR，前端不再重复交换通道。
- 当前展会配置关闭 RealSense 自动白平衡，因为已验证该画面和托盘点云识别组合更稳定。

### 相机序列号选择

- 现场电脑接入两台 D435（`254522074535`、`254522074364`），手眼标定对应 `254522074364`。
- 相机服务按 `camera_config.json` 的 `cameras.<角色>.serial` 固定设备：启动前核对在线序列号，缺失即报错并列出可用序列号，`pipeline.start()` 后再复核实际序列号。
- `/health`、`/api/cameras` 返回实际设备序列号、名称、固件版本和在线序列号列表，便于直接确认当前连的是哪台相机。

### YOLOX 抓取视觉

- 识别模型与掩码算法来自内网 GitLab `lebai_yolox_pick`：YOLOX 检测类别/框；默认把框外扩后用 Lab 两簇 k-means 分割物体，长边角度取掩码最小外接矩形长边；原 Lab 距离阈值法保留为可切换的回退方式（dongmeng 桌面反光时阈值法容易把整个框判成物体，导致 yaw 恒为 0/90）。
- 形状与角度只由颜色掩码决定，深度不参与抠形状；深度只用于掩码中心有效点、桌面高度参考和物体尺寸诊断。
- 坐标仍使用 10.88 机械臂快照 `robot_pose` 与 `camera_vision/handeye_calibration.json`，不使用 YOLOX 示例项目的机械臂坐标或手眼矩阵。
- 模型权重槽位：`grasp_vision/models/best_ckpt.pth`（或 `vision_config.json` 的 `model.checkpoint`），文件变化后自动热加载；权重缺失时先用仓库自带 4 类演示模型，健康检查会标出实际使用的 checkpoint 与类别。
- `GET /health` 返回 `engine=yolox`、`model_loaded`、`checkpoint`、`class_names`、`error`；`POST /api/vision/reload_model` 可手动重载。

### Worker 断线、卡死和任务状态不一致

- `worker_supervisor.py` 在 Python 进程异常退出后自动重启。
- Worker 外部服务异常采用退避轮询，不因一次 TMS、相机或网络异常退出。
- TMS 取消任务时，Worker 的托盘等待循环会主动读取 TMS 权威状态，自动退出 `WAITING_TRAY_SPACE`，不再出现 TMS 已取消但 Worker 永久等待。
- 重启 Worker 前必须把正在运行的子任务回退到待领取，避免产生 TMS `running` 僵尸任务；本次已按该顺序执行并验证。

### Agent 交互和查询错配

- Qwen3 通过工具定义自主选择查询或控制，不再只靠固定问答。
- 已区分显存查询、系统内存、夹爪控制、夹爪状态、TMS 设备管理、任务明细、托盘状态等入口。
- Agent 回复任务进度时读取 Worker 当前节点、循环、抓取/放置计数、夹爪和托盘状态，而不是用固定模板猜测。

## 6. 当前验证结论

- 当前三项服务链路（相机、Agent、Worker）均可访问，Worker 监督器和子进程正常。
- Worker 已验证在托盘满时保持任务运行并等待，不会抓取第七个物体。
- 已验证释放复核后可以继续动作；当前若穴位再次全满，状态应为 `WAITING_TRAY_SPACE`，这不是进程故障。
- 新增的 TMS 状态同步代码已通过 Python 编译检查，并在真实 Worker 进程中加载。

## 7. 联调命令

```powershell
D:\dongmeng\scripts\start_pick_demo.ps1
D:\dongmeng\scripts\stop_pick_demo.ps1
```

开始任务：在 Agent 输入“收拾桌面”。释放穴位后输入“我已经释放了穴位”。查询状态可以直接问 Agent，例如“当前任务进行到哪一步”“托盘穴位现在什么状态”“10.88 当前位姿”。
