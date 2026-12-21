# 10.88 RGB-D 相机与 ArUco 托盘识别

`camera_server.py` 连接 10.88 的 D435，提供实时预览、RGB-D 快照和唯一的托盘识别接口。Worker 在抓取观察位和托盘拍照位分别携带实际 TCP 位姿创建快照。

## 接口

- `GET /health`
- `GET /api/cameras/pick/stream.mjpg`
- `GET /api/cameras/pick/depth.mjpg`
- `POST /api/cameras/pick/snapshots`
- `POST /api/vision/aruco_tray`

托盘只使用 ArUco 码定位，不再保留传统视觉或旧点云托盘检测路径。

## ArUco 穴位识别

`aruco_tray_vision.py` 使用 `DICT_4X4_100`、30 mm 标记边长和 ID 1–6 定位 2×3 托盘穴位。当前帧识别到某个 ID 时，该穴位判为 EMPTY；预期 ID 未识别到时判为 OCCUPIED。深度仍用于三维坐标换算和网格位置恢复，不参与占用状态判定。

部分标记不可见时，通过其余可见标记拟合 2×3 网格补全穴位坐标。若所有标记都不可见，则只在同一拍照位存在已验证缓存网格时提供穴位坐标；状态仍按“未识别到即占用”处理。没有坐标且所有穴位均判占用时，Worker 可安全等待人工释放穴位，不会尝试放置。

`camera_config.json` 中的 `aruco_tray.target_offsets_mm` 可为各 ID 配置“标记中心到穴位放置中心”的局部 XYZ 偏移，单位为 mm；默认偏移为零。手眼变换、深度反投影和坐标系转换由 `vision_common.py` 提供，与抓取视觉共用最新的 `handeye_calibration.json`。

相机颜色链保持 BGR；当前配置关闭 RealSense 自动白平衡，以保持已验证的画面表现。

## 相机选择（两台 D435）

现场电脑同时接入两台 D435（`254522074535`、`254522074364`），手眼标定用的是 `254522074364`。相机服务按 `camera_config.json` 的 `cameras.<角色>.serial` 固定设备，不会让 SDK 自己挑：

- 每次启动/重连先枚举在线序列号，配置的序列号不在线就报错并列出可用序列号，不回退到另一台相机；`pipeline.start()` 后还会复核实际设备序列号。
- `GET /health` 与 `GET /api/cameras` 返回 `device_serial`（实际打开）、`serial`（配置要求）、`device_name`、`firmware_version`、`serial_matches_config` 和 `attached_serial_numbers`，可直接确认连的是哪台。
- 换相机或换工位时只改 `camera_config.json` 的 `serial`，并同步重做 `handeye_calibration.json` 的手眼标定。

