# 快照式无序抓取视觉（YOLOX + 颜色阈值掩码）

该服务不打开 RealSense。Worker 先向 `camera_vision:8000` 创建不可变 RGB-D 快照，再把 `snapshot_id` 交给本服务。服务返回 `TARGET` 或 `NO_OBJECTS`。

```powershell
python grasp_service.py
```

## 识别流程

1. **YOLOX 检测**：加载 `vision_config.json` 的 `model.exp_file` + `model.checkpoint`，得到类别与检测框。权重槽位见 `models/README.md`（默认找 `models/best_ckpt.pth`；不存在时先用仓库自带的 4 类演示模型跑通）。
2. **框内颜色分割**：默认 `segmentation.method = "kmeans"`，把 YOLOX 框外扩一点后整块做 Lab 空间两簇聚类，取离桌面色更远的一簇作为物体掩码；这样不会因为桌面反光让掩码变成整个矩形框（原 `color_distance` 阈值法仍保留为 `"lab_threshold"` 或 k-means 失败时的回退）。形状与角度只由颜色掩码决定，深度不参与抠形状。
3. **角度**：颜色掩码最小外接矩形的长边角度，按抓取拍照位姿态约定换算为 `theta_rad`，`target_base.rz = snapshot.robot_pose.rz + theta_rad`。
4. **3D 抓取点**：掩码质心（质心处无有效深度时取最近有效点）的窗口深度中位数，结合快照里的实际 `robot_pose` 和 `camera_vision/handeye_calibration.json`（10.88 机械臂与序列号 `254522074364` 相机）变换到基座系。没有引入 YOLOX 项目的机械臂坐标或手眼矩阵。
5. **过滤**：检测框中心必须在 `grasp_roi` 内；掩码不能贴图像边缘；基座系 z 高于 `segmentation.max_object_z_m`（例如画面里的机械臂/夹爪）不作为抓取目标；同类多个目标按 YOLOX 置信度选最高。
6. **放置不变**：托盘定位与占用判断仍由 `camera_vision` 的 ArUco 接口完成。

## 接口

- `POST /api/vision/grasp`，请求 `{"snapshot_id":"..."}`。
- `GET /api/vision/grasp/<snapshot_id>/overlay.png`：叠加图（检测框、颜色掩码、中心点、长边方向）。
- `GET /health`：返回 `status`、`model_loaded`、`model_warmed`、`engine=yolox`、`checkpoint`、`class_names`、`error`。权重缺失时 `status=degraded`。
- `POST /api/vision/reload_model`：强制重新加载权重（服务运行中也可以直接覆盖 `models/best_ckpt.pth`，下次请求/health 会按文件修改时间自动重载）。

## 换成自己训练的模型

1. 用 YOLOX 训练出 `best_ckpt.pth`，放到 `grasp_vision/models/best_ckpt.pth`；或修改 `vision_config.json` 的 `model.checkpoint` / 设置环境变量 `YOLOX_GRASP_CHECKPOINT`。
2. 训练用的 exp 文件（类别数、类别名）与权重匹配；默认 `../yolox_pick/pick/training/yolox_s_multiclass.py`，可改 `model.exp_file`，或只覆盖 `model.class_names`。
3. `model.allowed_classes` 为空接受全部类别；填类别名列表可只抓指定类别。
4. 不需要改 Worker、TMS 或放置代码。

## 配置说明（`vision_config.json`）

- `model`：`yolox_dir`、`exp_file`、`checkpoint`、`fallback_checkpoint`、`use_fallback_if_missing`、`device`、`fp16`、`fuse`、`conf_threshold`、`nms_threshold`、`class_names`、`allowed_classes`、`preload`。
- `segmentation`：`method`（`kmeans`/`lab_threshold`）、`kmeans_clusters`、`mask_pad_ratio`、`mask_pad_min_px`、`kmeans_open_px`、`kmeans_close_px`、`color_distance`、`min_mask_area_px`、`min_box_px`、`box_pad_ratio`、`min_box_pad_px`、`min_ring_pixels`、`table_border_px`、`min_ring_depth_points`、`table_percentile`、`morph_close_px`、`morph_open_px`、`max_object_z_m`。
- `grasp_z_offset_m`：所有目标统一抬高量（米）；`class_grasp_z_offsets_m`：按类别追加的抬高量，例如 `{"white_cube": 0.005}` 表示 white_cube 抓取点再抬高 5 mm（所有其他类别不加）。该偏移已体现在返回的 `target_base.z` 中。
- `grasp_roi`：识别 ROI（当前全宽、纵向 3%–74%）。
- `depth_filter`：深度有效范围、桌面参考环、中心深度窗口、边缘排除余量。

运行时环境：本服务由 `yolox` conda 环境运行（`C:\Users\admin\miniconda3\envs\yolox\python.exe`，torch 2.15.0+cu132、torchvision 0.29.0+cu132、yolox 0.3.0 已可编辑安装）；`yolox` 源码目录通过 `model.yolox_dir` 加入 `sys.path`。相机/Agent/Worker 仍使用原共享 conda 环境（`envs\sam3`，名称是历史遗留，包含 Agent/Worker 依赖）。
