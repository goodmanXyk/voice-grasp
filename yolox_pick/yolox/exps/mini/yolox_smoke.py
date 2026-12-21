#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""
Training smoke test config -- 1 class, 3 images, 1 epoch, 320x320.

Purpose: prove the whole training pipeline works on this machine (dataset
loading, mosaic augmentation, loss, AMP, EMA, checkpoint saving, COCO eval)
without needing the real COCO/VOC dataset.

Build the tiny dataset first, then:
    python tools/train.py -f exps/mini/yolox_smoke.py -d 1 -b 2 --fp16 -o
"""
import os

from yolox.exp import Exp as MyExp


class Exp(MyExp):
    def __init__(self):
        super().__init__()
        self.depth = 0.33
        self.width = 0.50
        self.exp_name = "yolox_smoke"

        # 相对本文件定位到 yolox/datasets/mini，换机器不用改
        self.data_dir = os.path.join(
            os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__)))),
            "datasets", "mini")
        self.train_ann = "instances_train2017.json"
        self.val_ann = "instances_val2017.json"
        self.num_classes = 1

        self.max_epoch = 1
        self.warmup_epochs = 1
        self.no_aug_epochs = 0
        self.eval_interval = 1
        self.print_interval = 1

        # 320 keeps the smoke test fast and is still a multiple of 32.
        self.input_size = (320, 320)
        self.test_size = (320, 320)

        # Windows uses spawn for dataloader workers; 0 avoids the overhead
        # and any pickling issues with only 2 images.
        self.data_num_workers = 0

        # keep the mosaic but drop the heavier mixup for a 2-image set
        self.mosaic_prob = 1.0
        self.mixup_prob = 0.0
        self.flip_prob = 0.5
        self.hsv_prob = 0.0
