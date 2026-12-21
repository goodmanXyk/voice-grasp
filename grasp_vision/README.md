# 快照式无序抓取视觉

该服务不打开 RealSense。Worker 先向 `camera_vision:8000` 创建不可变 RGB-D 快照，再把 `snapshot_id` 交给本服务。服务按原有 SAM3 + 深度点云流程返回 `TARGET` 或 `NO_OBJECTS`。

```powershell
python grasp_service.py
```

接口：`POST /api/vision/grasp`，请求 `{"snapshot_id":"..."}`。服务启动时加载并预热 SAM3；CUDA 推理使用 `bfloat16` autocast。

抓取识别 ROI 按当前工作台画面设置为图像全宽、纵向 `y=3%..74%`，只把 ROI 交给 SAM3，避免托盘区域成为抓取候选。SAM3 掩码随后用 RGB-D 有效深度与局部桌面深度比较，去除桌面/阴影像素；所有轮廓统一使用掩码中心对应的有效点云作为抓取点，角度使用原版最长凸包边算法。响应中的 `depth_filter`、`center_pixel` 和 `overlay_url` 可用于前端核对。
