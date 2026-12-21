#!/usr/bin/env python
# -*- coding: utf-8 -*-
"""
live_window.py -- interactive YOLOX webcam window with an on-screen HUD.

Differences from `tools/demo.py webcam` (why this exists):
  * draws FPS / latency / object count on the frame (the stock demo shows none)
  * prints WHY the loop ended: quit-key vs camera failure vs window closed
  * detects the window being closed with the X button
  * ASCII-only HUD text so no font/encoding issues on Windows

Usage (from yolox):
    python scripts\\live_window.py                 # default: yolox_s, fuse on
    python scripts\\live_window.py --conf 0.4
    python scripts\\live_window.py --tsize 416     # faster, lower resolution
    python scripts\\live_window.py --fp16 --no-fuse

Press Q or ESC in the window to quit.
"""

import argparse
import os
import time
from collections import deque

import cv2
import torch

from yolox.data.datasets import COCO_CLASSES
from yolox.exp import get_exp
from yolox.utils import fuse_model


def make_parser():
    p = argparse.ArgumentParser("YOLOX live window")
    p.add_argument("-f", "--exp_file", default="exps/default/yolox_s.py")
    p.add_argument("-c", "--ckpt", default="pretrained/yolox_s.pth")
    p.add_argument("--camid", type=int, default=0)
    p.add_argument("--conf", type=float, default=0.35)
    p.add_argument("--nms", type=float, default=0.45)
    p.add_argument("--tsize", type=int, default=None)
    p.add_argument("--width", type=int, default=1920, help="capture width")
    p.add_argument("--height", type=int, default=1080, help="capture height")
    p.add_argument("--win-width", type=int, default=1400,
                   help="display window width, 0 = match capture size")
    p.add_argument("--fp16", action="store_true")
    p.add_argument("--no-fuse", dest="fuse", action="store_false", default=True)
    p.add_argument("--device", default="gpu", choices=["gpu", "cpu"])
    return p


def draw_hud(img, fps, ms, n_obj, n_classes, size):
    """HUD drawn at a scale proportional to the frame so it stays readable at 720p and 1080p."""
    h, w = img.shape[:2]
    k = max(w / 1280.0, 0.6)          # 1.0 at 1280 wide, 1.5 at 1920
    strip_h = int(38 * k)
    strip = img.copy()
    cv2.rectangle(strip, (0, 0), (w, strip_h), (0, 0, 0), -1)
    cv2.addWeighted(strip, 0.45, img, 0.55, 0, img)

    color = (0, 255, 0) if fps >= 20 else ((0, 200, 255) if fps >= 12 else (0, 0, 255))
    base = int(24 * k)
    cv2.putText(img, "FPS %5.1f" % fps, (int(12 * k), base),
                cv2.FONT_HERSHEY_SIMPLEX, 0.75 * k, color, max(1, int(2 * k)))
    cv2.putText(img, "model %5.1f ms" % ms, (int(190 * k), base),
                cv2.FONT_HERSHEY_SIMPLEX, 0.62 * k, (255, 255, 255), max(1, int(1 * k)))
    cv2.putText(img, "objects %d" % n_obj, (int(410 * k), base),
                cv2.FONT_HERSHEY_SIMPLEX, 0.62 * k, (255, 255, 255), max(1, int(1 * k)))
    cv2.putText(img, "%dx%d" % size, (int(570 * k), base),
                cv2.FONT_HERSHEY_SIMPLEX, 0.62 * k, (200, 200, 200), max(1, int(1 * k)))

    if n_classes:
        cv2.putText(img, n_classes[:64], (int(12 * k), h - int(12 * k)),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.6 * k, (0, 255, 255), max(1, int(1 * k)))
    cv2.putText(img, "Q / ESC to quit", (int(w - 210 * k), h - int(12 * k)),
                cv2.FONT_HERSHEY_SIMPLEX, 0.55 * k, (180, 180, 180), max(1, int(1 * k)))
    return img


def main():
    args = make_parser().parse_args()

    exp = get_exp(args.exp_file, None)
    exp.test_conf = args.conf
    exp.nmsthre = args.nms
    if args.tsize is not None:
        exp.test_size = (args.tsize, args.tsize)

    model = exp.get_model()
    model.load_state_dict(torch.load(args.ckpt, map_location="cpu", weights_only=False)["model"])
    model.eval()
    if args.fuse:
        model = fuse_model(model)
    if args.fp16:
        model = model.half()
    model = model.to("cuda" if args.device == "gpu" else "cpu")

    from yolox.tools.demo import Predictor

    predictor = Predictor(model, exp, cls_names=COCO_CLASSES, trt_file=None, decoder=None,
                          device=args.device, fp16=args.fp16, legacy=False)

    cap = cv2.VideoCapture(args.camid, cv2.CAP_DSHOW)
    if not cap.isOpened():
        cap = cv2.VideoCapture(args.camid)
    if not cap.isOpened():
        print("ERROR: cannot open camera %d (close other apps using the camera)" % args.camid)
        return 2

    cap.set(cv2.CAP_PROP_FRAME_WIDTH, args.width)
    cap.set(cv2.CAP_PROP_FRAME_HEIGHT, args.height)
    sw = int(cap.get(cv2.CAP_PROP_FRAME_WIDTH))
    sh = int(cap.get(cv2.CAP_PROP_FRAME_HEIGHT))
    print("camera %d: %dx%d | %s | fuse=%s fp16=%s conf=%.2f | window opened"
          % (args.camid, sw, sh, os.path.basename(args.ckpt), args.fuse, args.fp16, args.conf))
    print("press Q or ESC in the window to quit")

    win = "YOLOX live - press Q to quit"
    cv2.namedWindow(win, cv2.WINDOW_NORMAL)
    ww = args.win_width if args.win_width > 0 else sw
    wh = int(round(ww * sh / float(sw)))
    cv2.resizeWindow(win, ww, wh)
    print("display window: %dx%d (aspect preserved), capture %dx%d" % (ww, wh, sw, sh))

    fps_hist = deque(maxlen=30)
    ms_hist = deque(maxlen=30)
    fails = 0
    frames = 0
    last_t = None
    reason = "unknown"

    try:
        while True:
            ret, frame = cap.read()
            if not ret or frame is None:
                fails += 1
                if fails >= 30:
                    reason = "camera read failed %d times" % fails
                    break
                time.sleep(0.01)
                continue
            fails = 0

            t0 = time.perf_counter()
            outputs, img_info = predictor.inference(frame)
            out = outputs[0] if outputs else None
            ms_hist.append((time.perf_counter() - t0) * 1000)

            vis = predictor.visual(out, img_info, args.conf)
            names = ""
            if out is not None:
                seen = []
                for row in out:
                    c = COCO_CLASSES[int(row[6])]
                    if c not in seen:
                        seen.append(c)
                names = " ".join(seen)
            vis = draw_hud(vis, (sum(fps_hist) / len(fps_hist)) if fps_hist else 0.0,
                           (sum(ms_hist) / len(ms_hist)) if ms_hist else 0.0,
                           0 if out is None else out.shape[0], names, (sw, sh))

            cv2.imshow(win, vis)
            frames += 1

            now = time.perf_counter()
            if last_t is not None:
                fps_hist.append(1.0 / max(now - last_t, 1e-6))
            last_t = now

            ch = cv2.waitKey(1) & 0xFF
            if ch in (27, ord("q"), ord("Q")):
                reason = "quit key pressed (code %d)" % ch
                break
            # X button on the title bar
            if cv2.getWindowProperty(win, cv2.WND_PROP_VISIBLE) < 1:
                reason = "window closed by user"
                break
    finally:
        cap.release()
        cv2.destroyAllWindows()

    print("loop ended after %d frames: %s" % (frames, reason))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
