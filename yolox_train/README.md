# dongmeng YOLOX 训练工作区

本目录用于 dongmeng（10.88 机械臂 + 序列号 `254522074364` 的 D435）YOLOX 抓取模型的数据采集、标注、转换与训练。**训练数据、标注和权重默认不进 Git**（见 `.gitignore`），只提交代码与配置。

## 目录

```text
yolox_train/
├── scripts/
│   ├── capture_dataset.py     # 数据采集（固定相机序列号）
│   └── start_labelimg.bat     # 用已安装的 labelImg 打开本数据集
├── dataset/
│   ├── classes.txt            # 类别名（每行一个，顺序 = 类别 id 顺序）
│   ├── JPEGImages/            # 采集的图片 scene_0001.jpg ...
│   ├── Annotations/           # labelImg 生成的 VOC XML
│   ├── capture_params.json    # 采集时自动记录的相机参数
│   └── coco/                  # voc_to_coco.py 生成（train2017 / val2017 / annotations）
├── training/
│   ├── yolox_dongmeng.py      # 实验配置（自动读取 classes.txt）
│   ├── voc_to_coco.py         # VOC XML -> COCO JSON
│   └── train.py               # 训练入口
└── models/                    # 训练完成后可把 best_ckpt.pth 放这里
```

## 1. 先填类别

编辑 `dataset/classes.txt`，每行一个类别名（**不要有空行之外的内容**，不要写注释），例如：

```text
mouse
plug
```

顺序就是 `num_classes` 的类别 id 顺序，labelImg、`voc_to_coco.py`、`yolox_dongmeng.py` 共用这个文件。改类别后需要重新训练。

## 2. 采集图片

相机服务和抓取视觉按正常方式运行时（相机服务持有 `254522074364` 这台 D435），用 **yolox 环境** 运行：

```powershell
cd D:\dongmeng\yolox_train
C:\Users\admin\miniconda3\envs\yolox\python.exe scripts\capture_dataset.py
```

- 采集脚本从正在运行的相机服务读取实时画面（640×480 BGR），与抓取推理使用同一套曝光/白平衡/彩色链路；启动时会校验 `/api/cameras` 返回的设备序列号必须等于 `camera_config.json` 中的 `254522074364`，不一致会拒绝采集。
- 窗口里：`SPACE` 保存一张，`A` 切换自动保存，`Q`/`ESC` 退出；图片保存到 `dataset/JPEGImages/scene_XXXX.jpg`，并写 `dataset/capture_params.json`。
- 也可自动保存：`--auto-interval 1.5`（每 1.5 秒保存一张）。
- 如果**相机服务没启动**（没有别的进程占用相机），可改用直接开相机：`python scripts\capture_dataset.py --source device`，同样按 `camera_config.json` 的序列号和颜色参数打开；device 模式默认 **1280×720@30**（这台 D435 的彩色模式只有 1280×720@30 / 1920×1080@30，没有 1280×960），可用 `--width 1920 --height 1080` 改更高分辨率；此时不要同时启动相机服务。
- 采集时多换物体姿态、位置、光照和背景，每个类别尽量覆盖不同角度。

## 3. labelImg 标注

双击 `scripts/start_labelimg.bat`（使用 `envs\yolo-obb` 里已安装的 labelImg），会自动打开：

- 图片目录：`dataset/JPEGImages`
- 预定义类别文件：`dataset/classes.txt`
- 保存目录：`dataset/Annotations`

用 labelImg 标注 VOC 格式 XML（默认 PascalVOC 格式），类别名必须与 `classes.txt` 一致。

流程：先标注 20–50 张，训练一个小模型；小模型用于其余图片的预标注（后续再补自动标注脚本），人工筛选修正后再做完整训练。

## 4. 生成 COCO 标注

```powershell
C:\Users\admin\miniconda3\envs\yolox\python.exe training\voc_to_coco.py --val-ratio 0.2
```

输出到 `dataset/coco/`。脚本按 `classes.txt` 的顺序生成 category id；标注中出现 `classes.txt` 未定义的类别会报错并停止。

## 5. 训练

小数据集先训练 **小模型**（用 COCO 预训练 `yolox_s.pth` 微调，减少 epoch）：

```powershell
cd D:\dongmeng\yolox_train
C:\Users\admin\miniconda3\envs\yolox\python.exe training\train.py ^
  -f training\yolox_dongmeng.py -d 1 -b 4 --fp16 ^
  -c ..\yolox_pick\yolox\pretrained\yolox_s.pth ^
  max_epoch 30 eval_interval 5
```

等待小模型完成、筛选并补齐全部标注后，再做完整训练（默认 `max_epoch 100`）：

```powershell
C:\Users\admin\miniconda3\envs\yolox\python.exe training\train.py ^
  -f training\yolox_dongmeng.py -d 1 -b 8 --fp16 ^
  -c ..\yolox_pick\yolox\pretrained\yolox_s.pth
```

- 输出在 `YOLOX_outputs/yolox_dongmeng/best_ckpt.pth`。
- `train.py` 的参数与 YOLOX `tools/train.py` 一致；末尾 `key value` 可覆盖 exp 字段。
- 训练环境使用 `yolox` conda 环境（torch 2.15.0+cu132、torchvision 0.29.0+cu132、yolox 源码）。

## 6. 接入抓取视觉

完整训练通过测试后：

1. 把 `YOLOX_outputs/yolox_dongmeng/best_ckpt.pth` 复制到 `grasp_vision/models/best_ckpt.pth`。
2. 把 `grasp_vision/vision_config.json` 的 `model.exp_file` 改为 `../yolox_train/training/yolox_dongmeng.py`（这样类别数/类别名与 `classes.txt` 一致）。
3. 重启 grasp 服务，`/health` 应显示新模型已加载、`class_names` 为训练类别。

本目录与 `yolox_pick/` 独立：`yolox_pick` 只提供 YOLOX 源码、预训练权重和参考流程；训练脚本、配置和数据都在本目录。
