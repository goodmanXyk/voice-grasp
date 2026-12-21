#!/usr/bin/env python
# -*- coding:utf-8 -*-
"""VOC (labelImg) -> YOLOX COCO for the dongmeng dataset.

Input  (relative to this file):
    ../dataset/JPEGImages/*.jpg
    ../dataset/Annotations/*.xml
    ../dataset/classes.txt     (one class name per line; category id order)

Output:
    ../dataset/coco/annotations/instances_train2017.json
    ../dataset/coco/annotations/instances_val2017.json
    ../dataset/coco/train2017/
    ../dataset/coco/val2017/

The class order in classes.txt is preserved so category ids are 1..N in that
order, which matches ``training/yolox_dongmeng.py`` reading the same file.
"""

from __future__ import annotations

import argparse
import json
import os
import random
import shutil
import xml.etree.ElementTree as ET


DATA_ROOT = os.path.join(
    os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "dataset"
)


def read_classes_file(path: str) -> list[str]:
    if not os.path.isfile(path):
        return []
    names: list[str] = []
    with open(path, encoding="utf-8") as handle:
        for raw in handle:
            name = raw.strip()
            if name and not name.startswith("#") and name not in names:
                names.append(name)
    return names


def parse_xml(xml_path: str):
    tree = ET.parse(xml_path)
    root = tree.getroot()
    size = root.find("size")
    width = int(size.find("width").text)
    height = int(size.find("height").text)
    objects = []
    for obj in root.findall("object"):
        name = (obj.find("name").text or "").strip()
        if not name or name.lower() == "difficult":
            continue
        box = obj.find("bndbox")
        x1 = float(box.find("xmin").text)
        y1 = float(box.find("ymin").text)
        x2 = float(box.find("xmax").text)
        y2 = float(box.find("ymax").text)
        if x2 <= x1 or y2 <= y1:
            continue
        objects.append((name, x1, y1, x2, y2))
    return width, height, objects


def main() -> int:
    parser = argparse.ArgumentParser("VOC -> COCO (dongmeng)")
    parser.add_argument("--data-root", default=DATA_ROOT)
    parser.add_argument("--val-ratio", type=float, default=0.2)
    parser.add_argument("--seed", type=int, default=0)
    args = parser.parse_args()

    image_dir = os.path.join(args.data_root, "JPEGImages")
    anno_dir = os.path.join(args.data_root, "Annotations")
    coco_root = os.path.join(args.data_root, "coco")
    os.makedirs(os.path.join(coco_root, "annotations"), exist_ok=True)

    classes_file = os.path.join(args.data_root, "classes.txt")
    ordered_classes = read_classes_file(classes_file)

    xml_files = sorted(f for f in os.listdir(anno_dir) if f.lower().endswith(".xml"))
    if not xml_files:
        print(f"没有找到标注文件: {anno_dir}")
        return 1
    print(f"找到 {len(xml_files)} 个标注文件")

    seen_classes: set[str] = set()
    records = []
    for xml_file in xml_files:
        width, height, objects = parse_xml(os.path.join(anno_dir, xml_file))
        image_name = os.path.splitext(xml_file)[0] + ".jpg"
        if not os.path.isfile(os.path.join(image_dir, image_name)):
            print(f"  跳过（找不到图）: {xml_file}")
            continue
        if not objects:
            print(f"  跳过（没有框）: {xml_file}")
            continue
        for obj in objects:
            seen_classes.add(obj[0])
        records.append((image_name, width, height, objects))

    if not records:
        print("没有有效样本")
        return 1

    if ordered_classes:
        unknown = sorted(seen_classes - set(ordered_classes))
        if unknown:
            print(f"标注中存在 classes.txt 未定义的类别: {unknown}")
            print(f"请先把这些类别加入 {classes_file} 后重试。")
            return 1
        class_names = ordered_classes
    else:
        class_names = sorted(seen_classes)
        print("未找到 classes.txt 或文件为空，按标注中出现过的类别字母序生成。")
    print(f"类别（按 id 顺序）: {class_names}（共 {len(class_names)} 类）")
    category_id = {name: index + 1 for index, name in enumerate(class_names)}

    random.seed(args.seed)
    random.shuffle(records)
    val_count = max(1, int(len(records) * args.val_ratio))
    if len(records) > 1:
        val_count = min(val_count, len(records) - 1)
    splits = {"val": records[:val_count], "train": records[val_count:]}
    print(f"训练 {len(splits['train'])} 张 / 验证 {len(splits['val'])} 张")

    for split_name, split_records in splits.items():
        target_dir = os.path.join(coco_root, split_name + "2017")
        os.makedirs(target_dir, exist_ok=True)
        for old in os.listdir(target_dir):
            old_path = os.path.join(target_dir, old)
            if os.path.isfile(old_path):
                os.remove(old_path)

        coco = {"images": [], "annotations": [], "categories": []}
        for name in class_names:
            coco["categories"].append(
                {"id": category_id[name], "name": name, "supercategory": "object"}
            )
        annotation_id = 1
        for image_id, (image_name, width, height, objects) in enumerate(split_records, start=1):
            coco["images"].append(
                {"id": image_id, "file_name": image_name, "width": width, "height": height}
            )
            shutil.copy(
                os.path.join(image_dir, image_name),
                os.path.join(target_dir, image_name),
            )
            for name, x1, y1, x2, y2 in objects:
                box_w = x2 - x1
                box_h = y2 - y1
                coco["annotations"].append(
                    {
                        "id": annotation_id,
                        "image_id": image_id,
                        "category_id": category_id[name],
                        "bbox": [x1, y1, box_w, box_h],
                        "area": box_w * box_h,
                        "iscrowd": 0,
                    }
                )
                annotation_id += 1
        json_path = os.path.join(
            coco_root, "annotations", f"instances_{split_name}2017.json"
        )
        with open(json_path, "w", encoding="utf-8") as handle:
            json.dump(coco, handle, ensure_ascii=False)
        print(
            f"  {split_name}: {len(coco['images'])} 张图, "
            f"{len(coco['annotations'])} 个框 -> {json_path}"
        )

    print(f"\n完成。类别数 = {len(class_names)}，顺序与 {classes_file} 一致。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
