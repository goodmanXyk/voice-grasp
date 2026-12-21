"""Create a 3-image COCO-format dataset used only to smoke-test the training path."""
import json
import os
import shutil

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.join(HERE, "..", "datasets", "mini")
SRC = os.path.join(HERE, "..", "assets", "dog.jpg")

IMG_W, IMG_H = 768, 576
# rough box around the dog in assets/dog.jpg
BOX = [120.0, 215.0, 200.0, 315.0]

for split, names in (("train2017", ["a.jpg", "b.jpg"]), ("val2017", ["a.jpg"])):
    d = os.path.join(ROOT, split)
    os.makedirs(d, exist_ok=True)
    for n in names:
        shutil.copyfile(SRC, os.path.join(d, n))

def write_json(split, names):
    images = [{"id": i + 1, "file_name": n, "width": IMG_W, "height": IMG_H} for i, n in enumerate(names)]
    anns = [{
        "id": i + 1, "image_id": i + 1, "category_id": 1,
        "bbox": BOX, "area": BOX[2] * BOX[3], "iscrowd": 0,
        "segmentation": [],
    } for i in range(len(names))]
    doc = {
        "info": {"description": "yolox smoke test"},
        "licenses": [],
        "images": images,
        "annotations": anns,
        "categories": [{"id": 1, "name": "dog", "supercategory": "animal"}],
    }
    p = os.path.join(ROOT, "annotations", "instances_%s.json" % split)
    os.makedirs(os.path.dirname(p), exist_ok=True)
    with open(p, "w", encoding="utf-8") as f:
        json.dump(doc, f)
    print("wrote", p, len(images), "images")

write_json("train2017", ["a.jpg", "b.jpg"])
write_json("val2017", ["a.jpg"])
print("mini dataset ready at", ROOT)
