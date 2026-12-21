# 抓取视觉模型存放位置 / Grasp model drop-in folder

把训练好的 YOLOX 权重放到这里即可，无需改代码：

```text
grasp_vision/
  models/
    best_ckpt.pth      <- 训练好的权重（建议名字固定）
```

`grasp_vision/vision_config.json` 的 `model.checkpoint` 默认就是
`models/best_ckpt.pth`（相对 `grasp_vision/` 解析）。

- **自动热加载**：权重文件不存在时，如果仓库自带的
  `yolox_pick/pick/models/best_ckpt.pth`（4 类演示模型）存在，服务会先用它跑通链路
  （`use_fallback_if_missing: true`）；当你把新 `best_ckpt.pth` 放进本目录后，
  下一次请求或 `POST /api/vision/reload_model` 会自动切换过去。
- **实验配置**：类别数/类别名由 `model.exp_file` 指向的 YOLOX exp 文件决定
  （默认 `yolox_pick/pick/training/yolox_s_multiclass.py`）。自己训练时请使用
  与你权重匹配的 exp（`num_classes`、`classes_names` 要对应）；也可以在
  `vision_config.json` 的 `model.class_names` 里覆盖显示/过滤用的类别名。
- **只加载目标类别**：`model.allowed_classes` 为空表示接受全部类别；填入类别名
  列表（如 `["mouse", "plug"]`）可只抓指定类别。
- **路径覆盖**：也可以用环境变量 `YOLOX_GRASP_CHECKPOINT` / `YOLOX_GRASP_EXP_FILE`
  指向任意路径（优先级高于 `vision_config.json`）。

权重文件 `*.pth` 已在 `.gitignore` 中，不会随代码上传。
