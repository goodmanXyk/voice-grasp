#!/usr/bin/env python3
# -*- coding:utf-8 -*-
"""YOLOX experiment config for the dongmeng (10.88) dataset.

Class names and num_classes are read from ``yolox_train/dataset/classes.txt``
(one class name per line, same file used by labelImg and voc_to_coco.py), so
changing classes does not require editing this file.
"""

from pathlib import Path

from yolox.exp import Exp as MyExp

HERE = Path(__file__).resolve().parent
TRAIN_ROOT = HERE.parent
DATASET_ROOT = TRAIN_ROOT / "dataset"
CLASSES_FILE = DATASET_ROOT / "classes.txt"
COCO_ROOT = DATASET_ROOT / "coco"


def load_classes() -> list[str]:
    if not CLASSES_FILE.is_file():
        raise RuntimeError(f"缺少类别文件: {CLASSES_FILE}")
    names: list[str] = []
    for raw in CLASSES_FILE.read_text(encoding="utf-8").splitlines():
        name = raw.strip()
        if name and not name.startswith("#") and name not in names:
            names.append(name)
    if not names:
        raise RuntimeError(
            f"{CLASSES_FILE} 为空；请每行写一个类别名（与 labelImg 标注保持一致）"
        )
    return names


class Exp(MyExp):
    def __init__(self):
        super().__init__()
        classes = load_classes()
        # yolox_s network width/depth
        self.depth = 0.33
        self.width = 0.50
        self.exp_name = "yolox_dongmeng"

        self.data_dir = str(COCO_ROOT)
        self.train_ann = "instances_train2017.json"
        self.val_ann = "instances_val2017.json"

        self.num_classes = len(classes)
        self.classes_names = tuple(classes)

        self.max_epoch = 100
        self.batch_size = 8
        self.input_size = (640, 640)
        self.test_size = (640, 640)
        self.data_num_workers = 4
        self.basic_lr_per_img = 0.01 / 64.0
        self.warmup_epochs = 3
        self.eval_interval = 10
        self.print_interval = 20
        self.mosaic_prob = 0.5
        self.mixup_prob = 0.0
        self.enable_mixup = False
        self.flip_prob = 0.5
        self.hsv_prob = 1.0
