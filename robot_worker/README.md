# 10.88 单臂整理 Worker

Worker 是唯一的真机动作执行者，由 `worker_supervisor.py` 守护。它从 TMS 领取一个单设备任务，在一个循环中完成：

1. 托盘容量预检（防止穴位已满仍抓取物体）。
2. 移动到抓取观察位，获取 RGB-D 快照并调用 YOLOX + 颜色阈值掩码抓取视觉。
3. 按掩码中心点移动、下潜 12 mm、闭合夹爪。
4. 在抓取位连续采样夹爪开度；无有效开度才判定抓取失败。
5. 保持夹持移动到托盘拍照位，调用 `aruco_tray` 定位穴位并判断占用。
6. 选择 EMPTY 穴位，按托盘 yaw 计算放置姿态和尺寸开度，抵达后释放。
7. 二次拍照复核放置结果，回到抓取观察位继续循环。
8. 桌面视觉明确返回 `NO_OBJECTS` 后完成 TMS 子任务。

托盘无空穴时进入 `WAITING_TRAY_SPACE`，不失败、不抓取第七个物体。收到释放通知后重新识别托盘；若 TMS 从前端取消任务，等待循环会主动读取 TMS 状态并退出。

配置文件：`config.example.json`。状态接口：`GET /api/status`；控制接口：`POST /api/control/tray-space-released`、`POST /api/control/cancel-task`。

真实动作要求同时设置 `simulate=false` 和 `allow_motion=true`。离线检查：

```powershell
python worker.py --offline-sim
```
