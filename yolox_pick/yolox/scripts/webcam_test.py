#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
webcam_test.py -- run YOLOX on the local webcam, save annotated snapshots,
and report real throughput.

Why not just `tools/demo.py webcam`: that one opens an OpenCV window and blocks
until you press "q". This script is the non-interactive counterpart, so the run
can be scripted / verified, and it writes PNGs you can look at afterwards.

Usage (from yolox):
    python scripts\\webcam_test.py --fuse --frames 90
    python scripts\\webcam_test.py --camid 0 --conf 0.4 --frames 60 --no-save

For the live window version (press q to quit):
    python tools\\demo.py webcam -f exps/default/yolox_s.py -c pretrained/yolox_s.pth --device gpu --camid 0
"""

import argparse
import os
import time
from collections import Counter

import cv2
import torch

from yolox.data.datasets import COCO_CLASSES
from yolox.exp import get_exp
from yolox.utils import fuse_model


def make_parser():
    p = argparse.ArgumentParser("YOLOX webcam test")
    p.add_argument("-f", "--exp_file", default="exps/default/yolox_s.py", help="exp file")
    p.add_argument("-c", "--ckpt", default="pretrained/yolox_s.pth", help="checkpoint")
    p.add_argument("--camid", type=int, default=0, help="camera index")
    p.add_argument("--conf", type=float, default=0.3, help="confidence threshold")
    p.add_argument("--nms", type=float, default=0.45, help="nms threshold")
    p.add_argument("--tsize", type=int, default=None, help="test size, default from exp")
    p.add_argument("--fp16", action="store_true", help="half precision")
    p.add_argument("--fuse", action="store_true", help="fuse conv+bn (faster)")
    p.add_argument("--device", default="gpu", choices=["gpu", "cpu"])
    p.add_argument("--frames", type=int, default=90, help="frames to run")
    p.add_argument("--warmup", type=int, default=10, help="frames to drop (auto exposure)")
    p.add_argument("--save-dir", default="YOLOX_outputs/webcam_test", help="where to write pngs")
    p.add_argument("--no-save", action="store_true", help="do not write images")
    return p


def main():
    args = make_parser().parse_args()

    # ---------------------------------------------------------------- model
    exp = get_exp(args.exp_file, None)
    exp.test_conf = args.conf
    exp.nmsthre = args.nms
    if args.tsize is not None:
        exp.test_size = (args.tsize, args.tsize)

    model = exp.get_model()
    ckpt = torch.load(args.ckpt, map_location="cpu", weights_only=False)
    model.load_state_dict(ckpt["model"])
    model.eval()
    if args.fuse:
        model = fuse_model(model)
    if args.fp16:
        model.half()
    model = model.to("cuda" if args.device == "gpu" else "cpu")

    # reuse the exact preprocessing/postprocess of tools/demo.py
    from yolox.tools.demo import Predictor

    predictor = Predictor(
        model, exp, cls_names=COCO_CLASSES, trt_file=None, decoder=None,
        device=args.device, fp16=args.fp16, legacy=False,
    )

    # ---------------------------------------------------------------- camera
    cap = cv2.VideoCapture(args.camid, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap = cv2.VideoCapture(args.camid)
    if not cap.isOpened():
        print("ERROR: cannot open camera index %d. Try --camid 1, or close apps using the camera." % args.camid)
        return 2

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, 1280)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, 720)
    w = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    h = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print("camera %d opened: %dx%d" % (args.camid, w, h))
    print("model: %s | fuse=%s fp16=%s | conf=%.2f nms=%.2f | input %s"
          % (os.path.basename(args.exp_file), args.fuse, args.fp16, args.conf, args.nms, exp.test_size))

    for _ in range(args.warmup):
        cap.read()

    # ---------------------------------------------------------------- loop
    counter = Counter()
    infer_times = []
    read_times = []
    candidates = []
    kept = 0

    t_start = time.perf_counter()
    for idx in range(args.frames):
        t_r0 = time.perf_counter()
        ok, frame = cap.read()
        t_r1 = time.perf_counter()
        if not ok or frame is None:
            print("WARN: frame %d read failed, stopping" % idx)
            break

        # inference() returns (list_of_batch_outputs, img_info); batch == 1 here,
        # and each element is None when nothing passes the confidence threshold.
        outputs, img_info = predictor.inference(frame)
        t_i1 = time.perf_counter()
        output = outputs[0] if outputs else None
        read_times.append(t_r1 - t_r0)
        # skip the first few frames: cuDNN autotune makes frame 0 ~50x slower
        if idx >= 5:
            infer_times.append(t_i1 - t_r1)

        n = 0
        if output is not None:
            n = output.shape[0]
            for row in output:
                counter[COCO_CLASSES[int(row[6])]] += 1

        annotated = predictor.visual(output, img_info, args.conf)
        kept += 1

        # keep a few frames worth looking at, preferring ones with more objects
        if idx % 10 == 0:
            candidates.append((n, idx, annotated))

    cap.release()
    total = time.perf_counter() - t_start

    # ---------------------------------------------------------------- report
    if kept == 0:
        print("ERROR: no frame processed")
        return 3

    avg_infer = (sum(infer_times) / len(infer_times)) if infer_times else 0.0
    avg_read = (sum(read_times) / len(read_times)) if read_times else 0.0
    print("-" * 62)
    print("frames processed : %d in %.2fs" % (kept, total))
    print("camera grab      : %.2f ms  -> %.1f FPS source" % (avg_read * 1000, 1.0 / avg_read if avg_read else 0.0))
    print("model total      : %.2f ms  -> %.1f FPS (preprocess + forward + postprocess)"
          % (avg_infer * 1000, 1.0 / avg_infer if avg_infer else 0.0))
    print("end-to-end       : %.1f FPS (camera grab + model)" % (kept / total))
    print("objects detected : %d total" % sum(counter.values()))
    if counter:
        print("classes          : " + ", ".join("%s x%d" % (k, v) for k, v in counter.most_common(8)))
    else:
        print("classes          : none above conf %.2f" % args.conf)

    if not args.no_save and candidates:
        os.makedirs(args.save_dir, exist_ok=True)
        best = sorted(candidates, key=lambda x: (-x[0], x[1]))[:4]
        for rank, (n, idx, img) in enumerate(sorted(best, key=lambda x: x[1]), 1):
            path = os.path.join(args.save_dir, "webcam_%02d_frame%03d_objs%d.png" % (rank, idx, n))
            cv2.imwrite(path, img)
            print("saved: %s" % path)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
