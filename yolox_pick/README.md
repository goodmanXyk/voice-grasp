# YOLOX 运行源码 / YOLOX runtime source

本目录只保留 `yolox/`：YOLOX v0.3.0 源码（Apache-2.0），供 `grasp_vision/grasp_service.py` 的
`model.yolox_dir = "../yolox_pick/yolox"` 加载，同时供 `yolox_train/` 训练脚本使用。

- 预训练 COCO 权重 `yolox/pretrained/yolox_s.pth` 约 68 MB，被 `.gitignore` 排除，不随仓库提交。
  需要时从上游 YOLOX Releases 下载，或修改训练命令的 `-c` 指向本机已有权重。
- dongmeng 训练好的权重放在 `grasp_vision/models/best_ckpt.pth`，同样不进入 Git。
- 原始 `lebai_yolox_pick` 的 `pick/` 参考流水线、`datasets/` 和 `models/` 不纳入本项目仓库；本项目的
  采集、标注、训练代码统一在 `../yolox_train/`。
