#!/usr/bin/env python
# -*- coding:utf-8 -*-
"""Use the trained YOLOX model to pre-label images without an XML annotation.

Writes labelImg/PascalVOC XML files into ``dataset/Annotations`` for images
that do not have an annotation yet (existing hand-made XMLs are never touched
unless ``--overwrite`` is passed).  The output is meant for human review in
labelImg; a report with per-image detections is written to
``dataset/auto_label_report.json``.
"""

from __future__ import annotations

import argparse
import json
import sys
import xml.etree.ElementTree as ET
from collections import Counter
from pathlib import Path

import cv2
import numpy as np

TRAIN_ROOT = Path(__file__).resolve().parent.parent
DONGMENG_ROOT = TRAIN_ROOT.parent
DEFAULT_CHECKPOINT = TRAIN_ROOT / "YOLOX_outputs" / "yolox_dongmeng" / "best_ckpt.pth"
DEFAULT_EXP_FILE = TRAIN_ROOT / "training" / "yolox_dongmeng.py"
DEFAULT_IMAGES_DIR = TRAIN_ROOT / "dataset" / "JPEGImages"
DEFAULT_ANNOTATIONS_DIR = TRAIN_ROOT / "dataset" / "Annotations"
DEFAULT_REPORT = TRAIN_ROOT / "dataset" / "auto_label_report.json"


def load_predictor(checkpoint: Path, exp_file: Path, conf: float, nms: float, device: str):
    yolox_dir = DONGMENG_ROOT / "yolox_pick" / "yolox"
    if yolox_dir.is_dir() and str(yolox_dir) not in sys.path:
        sys.path.insert(0, str(yolox_dir))
    import torch
    from yolox.exp import get_exp
    from yolox.tools.demo import Predictor
    from yolox.utils import fuse_model

    exp = get_exp(str(exp_file), None)
    exp.test_conf = float(conf)
    exp.nmsthre = float(nms)
    model = exp.get_model()
    checkpoint_data = torch.load(str(checkpoint), map_location="cpu", weights_only=False)
    state = checkpoint_data.get("model", checkpoint_data) if isinstance(checkpoint_data, dict) else checkpoint_data
    if isinstance(state, torch.nn.Module):
        model = state
    else:
        model.load_state_dict(state)
    model.eval()
    model = fuse_model(model)
    if device == "gpu":
        if not torch.cuda.is_available():
            raise SystemExit("CUDA 不可用，改用 --device cpu")
        model = model.to("cuda")
    else:
        model = model.to("cpu")
    return Predictor(
        model, exp, cls_names=list(exp.classes_names), trt_file=None, decoder=None,
        device=device, fp16=False, legacy=False,
    )


def write_voc_xml(
    xml_path: Path,
    image_path: Path,
    width: int,
    height: int,
    detections: list[dict],
) -> None:
    root = ET.Element("annotation")
    ET.SubElement(root, "folder").text = "JPEGImages"
    ET.SubElement(root, "filename").text = image_path.name
    ET.SubElement(root, "path").text = str(image_path)
    source = ET.SubElement(root, "source")
    ET.SubElement(source, "database").text = "yolox_auto"
    size = ET.SubElement(root, "size")
    ET.SubElement(size, "width").text = str(width)
    ET.SubElement(size, "height").text = str(height)
    ET.SubElement(size, "depth").text = "3"
    ET.SubElement(root, "segmented").text = "0"
    for det in detections:
        obj = ET.SubElement(root, "object")
        ET.SubElement(obj, "name").text = det["name"]
        ET.SubElement(obj, "pose").text = "Unspecified"
        ET.SubElement(obj, "truncated").text = "0"
        ET.SubElement(obj, "difficult").text = "0"
        box = ET.SubElement(obj, "bndbox")
        ET.SubElement(box, "xmin").text = str(det["xmin"])
        ET.SubElement(box, "ymin").text = str(det["ymin"])
        ET.SubElement(box, "xmax").text = str(det["xmax"])
        ET.SubElement(box, "ymax").text = str(det["ymax"])
    ET.indent(root, space="  ")
    xml_path.write_bytes(ET.tostring(root, encoding="utf-8"))


def main() -> int:
    parser = argparse.ArgumentParser("YOLOX auto pre-label -> PascalVOC XML")
    parser.add_argument("--checkpoint", default=str(DEFAULT_CHECKPOINT))
    parser.add_argument("--exp-file", default=str(DEFAULT_EXP_FILE))
    parser.add_argument("--images-dir", default=str(DEFAULT_IMAGES_DIR))
    parser.add_argument("--output-dir", default=str(DEFAULT_ANNOTATIONS_DIR))
    parser.add_argument("--report", default=str(DEFAULT_REPORT))
    parser.add_argument("--conf", type=float, default=0.35)
    parser.add_argument("--nms", type=float, default=0.45)
    parser.add_argument("--device", choices=("gpu", "cpu"), default="gpu")
    parser.add_argument("--overwrite", action="store_true", help="覆盖已有 XML（默认只处理未标注图片）")
    args = parser.parse_args()

    checkpoint = Path(args.checkpoint)
    if not checkpoint.is_file():
        raise SystemExit(f"模型权重不存在: {checkpoint}")
    images_dir = Path(args.images_dir)
    output_dir = Path(args.output_dir)
    output_dir.mkdir(parents=True, exist_ok=True)
    predictor = load_predictor(checkpoint, Path(args.exp_file), args.conf, args.nms, args.device)

    images = sorted(p for p in images_dir.iterdir() if p.suffix.lower() in (".jpg", ".jpeg", ".png"))
    generated: list[str] = []
    skipped_existing: list[str] = []
    no_detection: list[str] = []
    class_counts: Counter[str] = Counter()
    per_image: dict[str, list[dict]] = {}

    for image_path in images:
        xml_path = output_dir / (image_path.stem + ".xml")
        if xml_path.exists() and not args.overwrite:
            skipped_existing.append(image_path.name)
            continue
        image = cv2.imread(str(image_path))
        if image is None:
            no_detection.append(image_path.name)
            continue
        height, width = image.shape[:2]
        outputs, img_info = predictor.inference(image)
        output = outputs[0] if outputs else None
        detections: list[dict] = []
        if output is not None and len(output) > 0:
            ratio = float(img_info.get("ratio") or 1.0)
            boxes = output[:, 0:4].detach().cpu().numpy() / ratio
            scores = (output[:, 4] * output[:, 5]).detach().cpu().numpy()
            classes = output[:, 6].detach().cpu().numpy().astype(int)
            names = list(predictor.cls_names)
            for index in range(len(boxes)):
                score = float(scores[index])
                if score < args.conf:
                    continue
                cls_index = int(classes[index])
                if not (0 <= cls_index < len(names)):
                    continue
                x1, y1, x2, y2 = [float(v) for v in boxes[index]]
                x1 = int(max(0, min(width - 1, round(x1))))
                y1 = int(max(0, min(height - 1, round(y1))))
                x2 = int(max(0, min(width, round(x2))))
                y2 = int(max(0, min(height, round(y2))))
                if x2 - x1 < 6 or y2 - y1 < 6:
                    continue
                name = names[cls_index]
                detections.append({
                    "name": name, "score": round(score, 4),
                    "xmin": x1, "ymin": y1, "xmax": x2, "ymax": y2,
                })
                class_counts[name] += 1
        if detections:
            write_voc_xml(xml_path, image_path, width, height, detections)
            generated.append(image_path.name)
            per_image[image_path.name] = detections
            print(f"{image_path.name}: {len(detections)} 个框")
        else:
            no_detection.append(image_path.name)
            print(f"{image_path.name}: 未检出")

    report = {
        "checkpoint": str(checkpoint),
        "conf": args.conf,
        "nms": args.nms,
        "images_total": len(images),
        "generated_count": len(generated),
        "skipped_existing_count": len(skipped_existing),
        "no_detection_count": len(no_detection),
        "class_counts": dict(sorted(class_counts.items())),
        "generated_files": generated,
        "skipped_existing": skipped_existing,
        "no_detection": no_detection,
        "per_image": per_image,
    }
    report_path = Path(args.report)
    report_path.write_text(json.dumps(report, ensure_ascii=False, indent=2), encoding="utf-8")
    print(
        f"完成: 生成 {len(generated)} 个 XML, 跳过已有 {len(skipped_existing)}, "
        f"无检出 {len(no_detection)}; 报告: {report_path}"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
