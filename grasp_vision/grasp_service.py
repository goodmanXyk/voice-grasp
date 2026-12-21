"""YOLOX detection + colour-threshold mask grasp vision for the 10.88 arm.

The grasp vision flow:

1. YOLOX (``best_ckpt.pth`` + experiment config) finds the object class and
   bounding box on the immutable camera snapshot.
2. Inside a slightly padded box the object mask is built by two-colour k-means
   in Lab space (table colour from the box ring), then the largest contour's
   minimum-area rectangle gives the long-edge angle.  The original single
   Lab-distance threshold is kept as ``segmentation.method = "lab_threshold"``
   / fallback.  Depth never cuts the mask shape; it only gives the 3D grasp
   point and the object dimensions.
3. The grasp angle is the long edge of the mask's minimum-area rectangle.
4. Coordinates still use THIS project's hand-eye calibration
   (``camera_vision/handeye_calibration.json``) and the snapshot's
   ``robot_pose``; nothing from the other robot is imported.

The trained weights are a drop-in slot: put ``best_ckpt.pth`` at
``grasp_vision/models/best_ckpt.pth`` (preferred) or point
``model.checkpoint`` in ``vision_config.json`` at any checkpoint.  The service
loads the model lazily and reloads it automatically when the file changes.
"""

from __future__ import annotations

import io
import json
import math
import os
import sys
import threading
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import requests
from flask import Flask, Response, jsonify, request

HERE = Path(__file__).resolve().parent
PROJECT_ROOT = HERE.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from camera_vision.vision_common import handeye_for_serial, pose_to_matrix, transform_point

CONFIG = json.loads((HERE / "vision_config.json").read_text(encoding="utf-8"))
MODEL_CONFIG = CONFIG.get("model", {}) or {}
SEGMENT_CONFIG = CONFIG.get("segmentation", {}) or {}
DEPTH_CONFIG = CONFIG.get("depth_filter", {}) or {}


def _resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (HERE / path).resolve()


def handeye_path() -> Path:
    configured = Path(
        str(CONFIG.get("handeye_file") or "../camera_vision/handeye_calibration.json")
    )
    return configured if configured.is_absolute() else (HERE / configured).resolve()


def load_handeye() -> dict[str, Any]:
    """Load the shared, latest calibration used by all coordinate paths."""
    return json.loads(handeye_path().read_text(encoding="utf-8"))


MODEL_LOCK = threading.Lock()
MODEL: Any = None
PREDICTOR: Any = None
CLASS_NAMES: list[str] = []
MODEL_WARMED = False
MODEL_ERROR: str | None = None
MODEL_CHECKPOINT: str | None = None
MODEL_EXP_FILE: str | None = None
MODEL_CHECKPOINT_MTIME: float | None = None
MODEL_FAILED_KEY: tuple[str, float | None, str] | None = None
OVERLAY_LOCK = threading.Lock()
OVERLAYS: dict[str, bytes] = {}

app = Flask(__name__)


def _model_settings() -> dict[str, Any]:
    """Resolve the model paths; environment variables win over config.json."""
    settings = dict(MODEL_CONFIG)
    if os.environ.get("YOLOX_GRASP_CHECKPOINT"):
        settings["checkpoint"] = os.environ["YOLOX_GRASP_CHECKPOINT"]
    if os.environ.get("YOLOX_GRASP_EXP_FILE"):
        settings["exp_file"] = os.environ["YOLOX_GRASP_EXP_FILE"]
    checkpoint = _resolve_path(
        str(settings.get("checkpoint") or "models/best_ckpt.pth").strip()
    )
    configured_checkpoint = checkpoint
    if not checkpoint.is_file() and settings.get("fallback_checkpoint"):
        fallback = _resolve_path(str(settings["fallback_checkpoint"]).strip())
        if fallback.is_file() and bool(settings.get("use_fallback_if_missing", True)):
            checkpoint = fallback
    settings["_checkpoint_path"] = checkpoint
    settings["_configured_checkpoint_path"] = configured_checkpoint
    settings["_exp_path"] = _resolve_path(
        str(settings.get("exp_file") or "../yolox_pick/pick/training/yolox_s_multiclass.py")
    )
    settings["_yolox_dir"] = _resolve_path(
        str(settings.get("yolox_dir") or "../yolox_pick/yolox")
    )
    return settings


def _ensure_yolox_on_path(settings: dict[str, Any]) -> None:
    yolox_dir = str(settings["_yolox_dir"])
    if yolox_dir not in sys.path:
        sys.path.insert(0, yolox_dir)


def _warmup_predictor(predictor: Any, settings: dict[str, Any]) -> None:
    """Run one inference on a small image so the first real snapshot is fast."""
    warmup_path = _resolve_path(str(settings.get("warmup_image") or ""))
    if warmup_path.is_file():
        image = cv2.imread(str(warmup_path), cv2.IMREAD_COLOR)
    else:
        image = np.zeros((480, 640, 3), dtype=np.uint8)
    if image is None:
        image = np.zeros((480, 640, 3), dtype=np.uint8)
    try:
        predictor.inference(image)
    except Exception as exc:  # warm-up must not block model loading
        print(f"[YOLOX] 预热失败，将在首次请求时重试: {exc}", flush=True)


def load_model(force: bool = False) -> Any:
    """Load (or reload) the YOLOX predictor and return it.

    Raises ``RuntimeError`` with a clear message when the checkpoint is
    missing or cannot be loaded, so ``/health`` and the Worker report the exact
    problem instead of silently using a wrong model.
    """
    global MODEL, PREDICTOR, CLASS_NAMES, MODEL_WARMED, MODEL_ERROR
    global MODEL_CHECKPOINT, MODEL_EXP_FILE, MODEL_CHECKPOINT_MTIME, MODEL_FAILED_KEY
    with MODEL_LOCK:
        settings = _model_settings()
        checkpoint = settings["_checkpoint_path"]
        exp_file = settings["_exp_path"]
        checkpoint_exists = checkpoint.is_file()
        mtime = checkpoint.stat().st_mtime if checkpoint_exists else None
        key = (str(checkpoint), mtime, str(exp_file))
        if not force:
            if MODEL_FAILED_KEY == key:
                raise RuntimeError(f"YOLOX 模型加载失败: {MODEL_ERROR}")
            if (
                PREDICTOR is not None
                and MODEL_CHECKPOINT == str(checkpoint)
                and MODEL_EXP_FILE == str(exp_file)
                and MODEL_CHECKPOINT_MTIME == mtime
            ):
                return PREDICTOR
        try:
            if not checkpoint_exists:
                raise RuntimeError(
                    f"YOLOX 权重不存在: {checkpoint}。请把训练好的 best_ckpt.pth 放到 "
                    f"grasp_vision/models/best_ckpt.pth，或在 vision_config.json 的 "
                    f"model.checkpoint 中指定路径。"
                )
            if not exp_file.is_file():
                raise RuntimeError(f"YOLOX 实验配置文件不存在: {exp_file}")
            _ensure_yolox_on_path(settings)
            import torch
            from yolox.exp import get_exp
            from yolox.tools.demo import Predictor
            from yolox.utils import fuse_model

            device = str(settings.get("device", "gpu")).lower()
            use_gpu = device in ("gpu", "cuda", "cuda:0")
            if use_gpu and not torch.cuda.is_available():
                raise RuntimeError("YOLOX 配置为 GPU 推理，但 torch.cuda.is_available() 为 False")
            device_name = "gpu" if use_gpu else "cpu"

            exp = get_exp(str(exp_file), None)
            exp.test_conf = float(settings.get("conf_threshold", 0.80))
            exp.nmsthre = float(settings.get("nms_threshold", 0.45))
            config_classes = [str(name) for name in (settings.get("class_names") or [])]
            class_names = config_classes or [str(name) for name in (getattr(exp, "classes_names", ()) or [])]

            model = exp.get_model()
            checkpoint_data = torch.load(str(checkpoint), map_location="cpu", weights_only=False)
            state = checkpoint_data.get("model", checkpoint_data) if isinstance(checkpoint_data, dict) else checkpoint_data
            if isinstance(state, dict) or hasattr(state, "load_state_dict"):
                model.load_state_dict(state)
            else:
                model = state
            model.eval()
            if bool(settings.get("fuse", True)):
                model = fuse_model(model)
            model = model.to("cuda" if use_gpu else "cpu")
            if bool(settings.get("fp16", False)) and use_gpu:
                model = model.half()
            predictor = Predictor(
                model, exp, cls_names=class_names or None, trt_file=None, decoder=None,
                device=device_name, fp16=bool(settings.get("fp16", False)), legacy=False,
            )
            _warmup_predictor(predictor, settings)

            MODEL = model
            PREDICTOR = predictor
            CLASS_NAMES = class_names
            MODEL_WARMED = True
            MODEL_ERROR = None
            MODEL_FAILED_KEY = None
            MODEL_CHECKPOINT = str(checkpoint)
            MODEL_EXP_FILE = str(exp_file)
            MODEL_CHECKPOINT_MTIME = mtime
            print(
                f"[YOLOX] 模型已加载: {checkpoint} 类别={class_names} 设备={device_name}",
                flush=True,
            )
            return predictor
        except Exception as exc:
            MODEL = None
            PREDICTOR = None
            MODEL_WARMED = False
            MODEL_ERROR = f"{type(exc).__name__}: {exc}"
            MODEL_FAILED_KEY = key
            MODEL_CHECKPOINT = str(checkpoint)
            MODEL_EXP_FILE = str(exp_file)
            MODEL_CHECKPOINT_MTIME = mtime
            raise RuntimeError(f"YOLOX 模型加载失败: {MODEL_ERROR}") from exc


def model_status() -> dict[str, Any]:
    settings = _model_settings()
    return {
        "engine": "yolox",
        "model_loaded": PREDICTOR is not None,
        "model_warmed": MODEL_WARMED,
        "checkpoint": MODEL_CHECKPOINT or str(settings["_checkpoint_path"]),
        "configured_checkpoint": str(settings["_configured_checkpoint_path"]),
        "exp_file": MODEL_EXP_FILE or str(settings["_exp_path"]),
        "class_names": list(CLASS_NAMES),
        "device": str(settings.get("device", "gpu")),
        "error": MODEL_ERROR,
    }


def _roi_bounds(shape: tuple[int, int] | tuple[int, int, int]) -> tuple[int, int, int, int]:
    """Return the configured image ROI as ``(y1, y2, x1, x2)``.

    This is a visual recognition ROI only; it is deliberately not a robot
    workspace check.  It keeps the tray and other non-pickable image regions
    out of the grasp detectors.
    """
    height, width = int(shape[0]), int(shape[1])
    roi = CONFIG.get("grasp_roi", CONFIG.get("roi", {})) or {}
    if not bool(roi.get("enabled", True)):
        return 0, height, 0, width
    top = float(roi.get("top", 0.03))
    bottom = float(roi.get("bottom", 0.74))
    left = float(roi.get("left", 0.0))
    right = float(roi.get("right", 1.0))
    top = min(max(top, 0.0), 1.0)
    bottom = min(max(bottom, 0.0), 1.0)
    left = min(max(left, 0.0), 1.0)
    right = min(max(right, 0.0), 1.0)
    if bottom <= top or right <= left:
        return 0, height, 0, width
    y1, y2 = int(round(height * top)), int(round(height * bottom))
    x1, x2 = int(round(width * left)), int(round(width * right))
    return max(0, y1), min(height, y2), max(0, x1), min(width, x2)


def download_snapshot(snapshot_id: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    base = str(CONFIG["camera_base_url"]).rstrip("/")
    response = requests.get(f"{base}/api/snapshots/{snapshot_id}/rgbd.npz", timeout=20)
    response.raise_for_status()
    with np.load(io.BytesIO(response.content), allow_pickle=False) as data:
        color = data["color_bgr"].copy()
        depth = data["depth_raw"].copy()
        metadata = json.loads(str(data["metadata_json"].item()))
    return color, depth, metadata


def _angle_from_long_edge_deg(long_angle_deg: float) -> float:
    """Convert the image long-edge angle to the dongmeng robot theta offset.

    This is the same convention as the previous SAM path: the theta offset is
    added to the snapshot photo pose's ``rz`` and then normalised by the
    Worker.  ``long_angle_deg`` is the YOLOX mask long-edge angle in image
    coordinates, already folded into (-90, 90].
    """
    angle_rad = -(math.radians(float(long_angle_deg)) + math.pi / 2.0)
    while angle_rad > math.pi / 2.0:
        angle_rad -= math.pi
    while angle_rad < -math.pi / 2.0:
        angle_rad += math.pi
    return angle_rad


def _normalise_angle(angle: float) -> float:
    while angle > math.pi:
        angle -= 2.0 * math.pi
    while angle < -math.pi:
        angle += 2.0 * math.pi
    return angle


def _rect_geometry(contour: np.ndarray, offset: tuple[int, int]) -> tuple[float, float, float, list, list]:
    """Return (yaw_deg, long_side_px, short_side_px, box_points, rect_center_px)."""
    rect = cv2.minAreaRect(cv2.convexHull(contour))
    (rect_cx, rect_cy), _, _ = rect
    box_points = cv2.boxPoints(rect)
    edges = []
    for index in range(4):
        p0 = box_points[index]
        p1 = box_points[(index + 1) % 4]
        edges.append(
            (
                float(np.linalg.norm(p1 - p0)),
                float(math.degrees(math.atan2(p1[1] - p0[1], p1[0] - p0[0]))),
            )
        )
    edges.sort(key=lambda item: -item[0])
    long_side_px, long_angle = edges[0]
    short_side_px = edges[-1][0]
    while long_angle <= -90.0:
        long_angle += 180.0
    while long_angle > 90.0:
        long_angle -= 180.0
    ox, oy = offset
    return (
        long_angle,
        long_side_px,
        short_side_px,
        (box_points + np.asarray([ox, oy], dtype=np.float32)).tolist(),
        [float(rect_cx + ox), float(rect_cy + oy)],
    )


def _depth_diagnostics(
    depth_m: np.ndarray | None,
    color_shape: tuple[int, int],
    region: tuple[int, int, int, int],
    mask_crop: np.ndarray,
) -> tuple[float | None, float | None]:
    """Return (table_depth_m, object_depth_m) for a crop-local mask."""
    if depth_m is None or depth_m.shape[:2] != color_shape:
        return None, None
    x1, y1, x2, y2 = region
    crop_depth = depth_m[y1:y2, x1:x2].astype(np.float32)
    border = int(SEGMENT_CONFIG.get("table_border_px", 12))
    ring_depths = np.concatenate(
        [
            crop_depth[:border].ravel(),
            crop_depth[-border:].ravel(),
            crop_depth[:, :border].ravel(),
            crop_depth[:, -border:].ravel(),
        ]
    )
    ring_depths = ring_depths[ring_depths > 0]
    table_depth = None
    if ring_depths.size >= int(SEGMENT_CONFIG.get("min_ring_depth_points", 20)):
        table_depth = float(
            np.percentile(ring_depths, float(SEGMENT_CONFIG.get("table_percentile", 75.0)))
        )
    mask_bool = mask_crop > 0
    depths = crop_depth[mask_bool & (crop_depth > 0)]
    object_depth = float(np.median(depths)) if depths.size else None
    return table_depth, object_depth


def _segment_in_box_lab(
    color_bgr: np.ndarray,
    depth_m: np.ndarray | None,
    box: list[float] | np.ndarray,
) -> dict[str, Any] | None:
    """Original Lab-distance threshold inside the tight YOLOX box.

    Kept as a fallback: on the dongmeng work surface the table has strong
    specular texture, so a single distance threshold can include the whole
    tight box (mask == rectangle -> yaw 0/90).
    """
    height, width = color_bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(value)) for value in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(width, x2), min(height, y2)
    min_box = int(SEGMENT_CONFIG.get("min_box_px", 15))
    if x2 - x1 < min_box or y2 - y1 < min_box:
        return None

    crop = color_bgr[y1:y2, x1:x2]
    crop_lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    pad = max(
        int(SEGMENT_CONFIG.get("min_box_pad_px", 12)),
        int(float(SEGMENT_CONFIG.get("box_pad_ratio", 0.25)) * max(x2 - x1, y2 - y1)),
    )
    cx1, cy1 = max(0, x1 - pad), max(0, y1 - pad)
    cx2, cy2 = min(width, x2 + pad), min(height, y2 + pad)
    outer = color_bgr[cy1:cy2, cx1:cx2]
    outer_lab = cv2.cvtColor(outer, cv2.COLOR_BGR2LAB).astype(np.float32)
    keep = np.ones(outer_lab.shape[:2], dtype=bool)
    keep[y1 - cy1:y2 - cy1, x1 - cx1:x2 - cx1] = False
    ring_pixels = outer_lab[keep]
    if ring_pixels.shape[0] < int(SEGMENT_CONFIG.get("min_ring_pixels", 50)):
        return None
    table_color = np.median(ring_pixels, axis=0)

    color_distance = float(SEGMENT_CONFIG.get("color_distance", 12.0))
    distance = np.linalg.norm(crop_lab - table_color[None, None, :], axis=2)
    mask = ((distance > color_distance).astype(np.uint8)) * 255
    close_size = max(1, int(SEGMENT_CONFIG.get("morph_close_px", 9)))
    open_size = max(1, int(SEGMENT_CONFIG.get("morph_open_px", 3)))
    if close_size > 1:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((close_size, close_size), np.uint8))
    if open_size > 1:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((open_size, open_size), np.uint8))

    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < float(SEGMENT_CONFIG.get("min_mask_area_px", 120)):
        return None

    long_angle, long_side_px, short_side_px, box_points, rect_center = _rect_geometry(
        contour, (x1, y1)
    )
    table_depth, object_depth = _depth_diagnostics(
        depth_m, color_bgr.shape[:2], (x1, y1, x2, y2), mask
    )
    full_mask = np.zeros((height, width), dtype=np.uint8)
    full_mask[y1:y2, x1:x2] = mask
    return {
        "mask": full_mask,
        "bbox": [float(x1), float(y1), float(x2), float(y2)],
        "yaw_deg": long_angle,
        "long_side_px": long_side_px,
        "short_side_px": short_side_px,
        "rect_center_px": rect_center,
        "box_points": box_points,
        "object_depth_m": object_depth,
        "table_depth_m": table_depth,
    }


def _segment_in_box_kmeans(
    color_bgr: np.ndarray,
    depth_m: np.ndarray | None,
    box: list[float] | np.ndarray,
) -> dict[str, Any] | None:
    """Two-colour k-means segmentation on a padded box (robust to table glitter).

    The tight YOLOX box clips the rotated corners of the object and contains
    almost no table, which made the old Lab-distance rule fill the whole box.
    We expand the box a little, cluster the padded crop into object/table in
    Lab space, take the cluster farthest from the table colour, keep the
    largest contour and fit its rotated rectangle for the long-edge angle.
    """
    height, width = color_bgr.shape[:2]
    x1, y1, x2, y2 = [int(round(value)) for value in box]
    x1, y1 = max(0, x1), max(0, y1)
    x2, y2 = min(width, x2), min(height, y2)
    min_box = int(SEGMENT_CONFIG.get("min_box_px", 15))
    if x2 - x1 < min_box or y2 - y1 < min_box:
        return None
    pad = max(
        int(SEGMENT_CONFIG.get("mask_pad_min_px", 6)),
        int(float(SEGMENT_CONFIG.get("mask_pad_ratio", 0.2)) * max(x2 - x1, y2 - y1)),
    )
    ex1, ey1 = max(0, x1 - pad), max(0, y1 - pad)
    ex2, ey2 = min(width, x2 + pad), min(height, y2 + pad)
    crop = color_bgr[ey1:ey2, ex1:ex2]
    if crop.size == 0:
        return None
    lab = cv2.cvtColor(crop, cv2.COLOR_BGR2LAB).astype(np.float32)
    crop_h, crop_w = lab.shape[:2]
    inner = np.zeros((crop_h, crop_w), dtype=bool)
    inner[y1 - ey1:y2 - ey1, x1 - ex1:x2 - ex1] = True
    ring = lab[~inner]
    if ring.shape[0] < int(SEGMENT_CONFIG.get("min_ring_pixels", 30)):
        return None
    table_color = np.median(ring.reshape(-1, 3), axis=0)
    clusters = max(2, int(SEGMENT_CONFIG.get("kmeans_clusters", 2)))
    criteria = (cv2.TERM_CRITERIA_EPS + cv2.TERM_CRITERIA_MAX_ITER, 20, 0.5)
    _, labels, centers = cv2.kmeans(
        lab.reshape(-1, 3), clusters, None, criteria, 5, cv2.KMEANS_PP_CENTERS
    )
    labels = labels.reshape(crop_h, crop_w)
    distances = [float(np.linalg.norm(center - table_color)) for center in centers]
    object_cluster = int(np.argmax(distances))
    mask = ((labels == object_cluster).astype(np.uint8)) * 255
    open_size = max(1, int(SEGMENT_CONFIG.get("kmeans_open_px", 3)))
    close_size = max(1, int(SEGMENT_CONFIG.get("kmeans_close_px", 5)))
    if open_size > 1:
        mask = cv2.morphologyEx(mask, cv2.MORPH_OPEN, np.ones((open_size, open_size), np.uint8))
    if close_size > 1:
        mask = cv2.morphologyEx(mask, cv2.MORPH_CLOSE, np.ones((close_size, close_size), np.uint8))
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return None
    contour = max(contours, key=cv2.contourArea)
    if cv2.contourArea(contour) < float(SEGMENT_CONFIG.get("min_mask_area_px", 120)):
        return None
    clean = np.zeros_like(mask)
    cv2.drawContours(clean, [contour], -1, 255, thickness=cv2.FILLED)
    long_angle, long_side_px, short_side_px, box_points, rect_center = _rect_geometry(
        contour, (ex1, ey1)
    )
    table_depth, object_depth = _depth_diagnostics(
        depth_m, color_bgr.shape[:2], (ex1, ey1, ex2, ey2), clean
    )
    full_mask = np.zeros((height, width), dtype=np.uint8)
    full_mask[ey1:ey2, ex1:ex2] = clean
    return {
        "mask": full_mask,
        "bbox": [float(x1), float(y1), float(x2), float(y2)],
        "yaw_deg": long_angle,
        "long_side_px": long_side_px,
        "short_side_px": short_side_px,
        "rect_center_px": rect_center,
        "box_points": box_points,
        "object_depth_m": object_depth,
        "table_depth_m": table_depth,
    }


def segment_in_box(
    color_bgr: np.ndarray,
    depth_m: np.ndarray | None,
    box: list[float] | np.ndarray,
) -> dict[str, Any] | None:
    """Segment the object in one YOLOX box using the configured method.

    ``segmentation.method = "kmeans"`` (default) uses the padded two-colour
    cluster split; ``"lab_threshold"`` forces the original reference rule.
    If k-means finds too little foreground, the Lab rule is tried as fallback.
    """
    method = str(SEGMENT_CONFIG.get("method", "kmeans")).lower()
    if method == "lab_threshold":
        return _segment_in_box_lab(color_bgr, depth_m, box)
    result = _segment_in_box_kmeans(color_bgr, depth_m, box)
    if result is None:
        result = _segment_in_box_lab(color_bgr, depth_m, box)
    return result


def classify_grasp_shape(mask: np.ndarray) -> tuple[str, dict[str, float | int]]:
    """Classify the mask shape (diagnostics only; centre policy is unchanged)."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        return "IRREGULAR", {"contour_vertices": 0}
    contour = max(contours, key=cv2.contourArea)
    area = float(cv2.contourArea(contour))
    perimeter = float(cv2.arcLength(contour, True))
    hull_area = float(cv2.contourArea(cv2.convexHull(contour)))
    rect_width, rect_height = cv2.minAreaRect(contour)[1]
    rectangle_area = max(float(rect_width) * float(rect_height), 1.0)
    circularity = (4.0 * math.pi * area / (perimeter * perimeter)) if perimeter > 1e-6 else 0.0
    rectangularity = area / rectangle_area
    solidity = area / hull_area if hull_area > 1e-6 else 0.0
    approximation = cv2.approxPolyDP(contour, max(1.0, 0.04 * perimeter), True)
    vertices = int(len(approximation))
    metrics: dict[str, float | int] = {
        "contour_vertices": vertices,
        "contour_area_px": area,
        "circularity": circularity,
        "rectangularity": rectangularity,
        "solidity": solidity,
    }
    if vertices == 4 and rectangularity >= 0.78 and solidity >= 0.90:
        return "RECTANGLE", metrics
    if circularity >= 0.80 and solidity >= 0.90:
        return "CIRCLE", metrics
    return "IRREGULAR", metrics


def target_from_mask(
    mask: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, tuple[int, int], np.ndarray, dict[str, Any]]:
    """Compute the 3D grasp point from the colour mask and snapshot depth.

    The mask itself is not modified by depth (black/glossy objects keep their
    colour outline).  Depth is sampled at the mask centroid (nearest valid
    pixel when the centre is a depth hole) with a small neighbourhood median,
    and the surrounding depth gives the table reference / object height.
    """
    if mask.shape != depth_raw.shape:
        raise ValueError("掩码和深度图尺寸不一致")
    depth_scale = float(metadata["depth_scale_m"])
    if depth_scale <= 0:
        raise ValueError("无效深度比例")
    depth_m_all = depth_raw.astype(np.float64) * depth_scale
    valid = np.isfinite(depth_m_all) & (depth_raw > 0)
    valid &= depth_m_all <= float(DEPTH_CONFIG.get("max_depth_m", 1.2))
    mask_bool = mask.astype(bool)
    ys_mask, xs_mask = np.where(mask_bool)
    minimum_points = int(CONFIG.get("minimum_depth_points", 30))
    if len(xs_mask) < minimum_points:
        raise RuntimeError("目标掩码像素不足")

    moments = cv2.moments(mask.astype(np.uint8), binaryImage=True)
    center_u = int(round(float(moments["m10"]) / max(float(moments["m00"]), 1.0)))
    center_v = int(round(float(moments["m01"]) / max(float(moments["m00"]), 1.0)))
    center_u = int(np.clip(center_u, 0, depth_raw.shape[1] - 1))
    center_v = int(np.clip(center_v, 0, depth_raw.shape[0] - 1))
    valid_object = mask_bool & valid
    ys_object, xs_object = np.where(valid_object)
    if len(xs_object) < minimum_points:
        raise RuntimeError("目标掩码内有效深度点不足")
    if not valid_object[center_v, center_u]:
        nearest = np.argmin((xs_object - center_u) ** 2 + (ys_object - center_v) ** 2)
        center_u, center_v = int(xs_object[nearest]), int(ys_object[nearest])

    window = max(1, int(DEPTH_CONFIG.get("center_depth_window_px", 5)))
    half = window // 2
    y0, y1 = max(0, center_v - half), min(depth_raw.shape[0], center_v + half + 1)
    x0, x1 = max(0, center_u - half), min(depth_raw.shape[1], center_u + half + 1)
    local_valid = valid_object[y0:y1, x0:x1]
    local_depths = depth_m_all[y0:y1, x0:x1][local_valid]
    min_samples = int(DEPTH_CONFIG.get("center_depth_min_samples", 5))
    center_depth = (
        float(np.median(local_depths))
        if len(local_depths) >= min_samples
        else float(depth_m_all[center_v, center_u])
    )
    intr = metadata["intrinsics"]
    center_camera = np.asarray(
        [
            (float(center_u) - float(intr["ppx"])) * center_depth / float(intr["fx"]),
            (float(center_v) - float(intr["ppy"])) * center_depth / float(intr["fy"]),
            center_depth,
        ],
        dtype=np.float64,
    )
    base_t_camera = pose_to_matrix(metadata["robot_pose"]) @ handeye_for_serial(
        load_handeye(), metadata["serial"]
    )
    center_base = transform_point(base_t_camera, center_camera)

    # Table reference: a narrow ring around the mask, falling back to the area
    # below the recognition ROI and finally to all pixels outside the mask.
    table_depth = None
    kernel_size = max(3, int(DEPTH_CONFIG.get("table_ring_dilate_px", 21)))
    if kernel_size % 2 == 0:
        kernel_size += 1
    dilated = cv2.dilate(
        mask_bool.astype(np.uint8), np.ones((kernel_size, kernel_size), np.uint8), iterations=1
    ).astype(bool)
    ring = dilated & ~mask_bool & valid
    ring_values = depth_m_all[ring]
    minimum_table_points = int(DEPTH_CONFIG.get("minimum_table_points", 200))
    if len(ring_values) < minimum_table_points:
        _, roi_y2, _, _ = _roi_bounds(depth_raw.shape)
        yy = np.indices(depth_raw.shape, dtype=np.int32)[0]
        lower_table = ~mask_bool & valid & (yy >= roi_y2)
        ring_values = depth_m_all[lower_table]
        if len(ring_values) < minimum_table_points:
            ring_values = depth_m_all[~mask_bool & valid]
    if len(ring_values) >= minimum_table_points:
        table_depth = float(np.median(ring_values))

    object_points_camera = np.column_stack(
        (
            (xs_object - float(intr["ppx"])) * depth_m_all[ys_object, xs_object] / float(intr["fx"]),
            (ys_object - float(intr["ppy"])) * depth_m_all[ys_object, xs_object] / float(intr["fy"]),
            depth_m_all[ys_object, xs_object],
        )
    )
    low = np.percentile(object_points_camera[:, :2], 2.0, axis=0)
    high = np.percentile(object_points_camera[:, :2], 98.0, axis=0)
    extent_x = max(0.0, float(high[0] - low[0]))
    extent_y = max(0.0, float(high[1] - low[1]))
    top_depth = float(np.min(object_points_camera[:, 2]))
    base_points = (base_t_camera[:3, :3] @ object_points_camera.T).T + base_t_camera[:3, 3]
    base_z_span = max(
        0.0,
        float(np.percentile(base_points[:, 2], 98.0) - np.percentile(base_points[:, 2], 2.0)),
    )
    object_height = (
        max(0.0, float(table_depth) - top_depth) if table_depth is not None else base_z_span
    )
    shape_type, shape_metrics = classify_grasp_shape(mask)
    diagnostics: dict[str, Any] = {
        "table_depth_m": table_depth,
        "minimum_object_height_m": float(DEPTH_CONFIG.get("minimum_object_height_m", 0.003)),
        "highest_depth_m": top_depth,
        "highest_band_m": float(DEPTH_CONFIG.get("highest_band_m", 0.08)),
        "mask_valid_depth_points": int(valid_object.sum()),
        "depth_filtered_mask_area_px": int(valid_object.sum()),
        "mask_area_px": int(mask_bool.sum()),
        "table_depth_estimated": table_depth is not None,
        "center_depth_samples": int(len(local_depths)),
        "center_depth_median_m": center_depth,
        "grasp_point_method": "MASK_CENTER",
        "selected_grasp_depth_m": float(center_camera[2]),
        "object_top_depth_m": top_depth,
        "object_height_m": object_height,
        "object_height_base_m": base_z_span,
        "object_width_m": extent_x,
        "object_length_m": extent_y,
        "object_max_span_m": max(extent_x, extent_y),
        "mask_bbox_px": [
            int(xs_mask.min()), int(ys_mask.min()),
            int(xs_mask.max() - xs_mask.min() + 1), int(ys_mask.max() - ys_mask.min() + 1),
        ] if len(xs_mask) else None,
        "shape_type": shape_type,
        "shape_metrics": shape_metrics,
    }
    return center_camera, center_base, (center_u, center_v), mask, diagnostics


def surface_normal(mask: np.ndarray, depth_raw: np.ndarray, metadata: dict[str, Any]) -> np.ndarray:
    """Estimate a camera-frame surface normal from valid masked depth points."""
    ys, xs = np.where((mask > 0) & (depth_raw > 0))
    if len(xs) < 3:
        raise RuntimeError("目标掩码内有效深度点不足，无法估计法向量")
    intr = metadata["intrinsics"]
    depth = depth_raw[ys, xs].astype(np.float64) * float(metadata["depth_scale_m"])
    points = np.column_stack(
        (
            (xs - float(intr["ppx"])) * depth / float(intr["fx"]),
            (ys - float(intr["ppy"])) * depth / float(intr["fy"]),
            depth,
        )
    )
    centered = points - np.median(points, axis=0)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    normal = vh[-1]
    normal /= max(float(np.linalg.norm(normal)), 1e-9)
    if normal[2] > 0:
        normal = -normal
    return normal


def detect_objects(
    color_bgr: np.ndarray,
    depth_raw: np.ndarray | None,
    metadata: dict[str, Any],
) -> list[dict[str, Any]]:
    """Run YOLOX and return the valid candidate objects sorted by score."""
    predictor = load_model()
    outputs, img_info = predictor.inference(color_bgr)
    output = outputs[0] if outputs else None
    if output is None or len(output) == 0:
        return []
    ratio = float(img_info.get("ratio") or 1.0)
    boxes = output[:, 0:4].detach().cpu().numpy() / ratio
    scores = (output[:, 4] * output[:, 5]).detach().cpu().numpy()
    classes = output[:, 6].detach().cpu().numpy().astype(int)
    height, width = color_bgr.shape[:2]
    roi_y1, roi_y2, roi_x1, roi_x2 = _roi_bounds(color_bgr.shape)
    allowed = {str(name) for name in (MODEL_CONFIG.get("allowed_classes") or [])}
    minimum_score = float(MODEL_CONFIG.get("conf_threshold", 0.80))
    maximum_object_z = float(SEGMENT_CONFIG.get("max_object_z_m", 0.06))
    edge_margin = max(0, int(DEPTH_CONFIG.get("mask_edge_margin_px", 0)))
    depth_scale = float(metadata.get("depth_scale_m") or 0.0)
    depth_m = depth_raw.astype(np.float32) * depth_scale if depth_raw is not None else None
    candidates: list[dict[str, Any]] = []
    for index in range(len(boxes)):
        score = float(scores[index])
        if score < minimum_score:
            continue
        class_index = int(classes[index])
        class_name = (
            CLASS_NAMES[class_index]
            if 0 <= class_index < len(CLASS_NAMES)
            else f"class_{class_index}"
        )
        if allowed and class_name not in allowed:
            continue
        box = [float(value) for value in boxes[index]]
        box_center_x = (box[0] + box[2]) / 2.0
        box_center_y = (box[1] + box[3]) / 2.0
        if not (
            roi_x1 <= box_center_x < roi_x2
            and roi_y1 <= box_center_y < roi_y2
        ):
            continue
        geometry = segment_in_box(color_bgr, depth_m, box)
        if geometry is None:
            continue
        mask = geometry["mask"]
        if edge_margin > 0:
            ys, xs = np.where(mask > 0)
            if (
                len(xs) == 0
                or int(xs.min()) <= edge_margin
                or int(ys.min()) <= edge_margin
                or int(xs.max()) >= width - 1 - edge_margin
                or int(ys.max()) >= height - 1 - edge_margin
            ):
                continue
        if depth_raw is None:
            continue
        try:
            center_camera, center_base, center_px, filtered_mask, diagnostics = target_from_mask(
                mask, depth_raw, metadata
            )
        except RuntimeError:
            continue
        if float(center_base[2]) > maximum_object_z:
            # The arm/gripper is high above the tabletop; never grasp it.
            continue
        theta = _angle_from_long_edge_deg(geometry["yaw_deg"])
        candidates.append(
            {
                "class_name": class_name,
                "class_index": class_index,
                "score": score,
                "bbox": geometry["bbox"],
                "yaw_deg": float(geometry["yaw_deg"]),
                "yaw_rad": _normalise_angle(math.radians(float(geometry["yaw_deg"]))),
                "theta_rad": float(theta),
                "long_side_px": float(geometry["long_side_px"]),
                "short_side_px": float(geometry["short_side_px"]),
                "box_points": geometry["box_points"],
                "rect_center_px": geometry["rect_center_px"],
                "center_px": center_px,
                "center_camera": center_camera,
                "center_base": center_base,
                "mask": filtered_mask,
                "mask_area_px": int(np.count_nonzero(filtered_mask)),
                "geometry_mask_area_px": int(np.count_nonzero(mask)),
                "diagnostics": diagnostics,
                "object_depth_m": geometry.get("object_depth_m"),
                "table_depth_m": geometry.get("table_depth_m"),
            }
        )
    candidates.sort(key=lambda item: float(item["score"]), reverse=True)
    return candidates


def make_overlay(
    color_bgr: np.ndarray,
    mask: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
    normal: np.ndarray,
    center_px: tuple[int, int] | None = None,
    diagnostics: dict[str, Any] | None = None,
    *,
    bbox: list[float] | None = None,
    label: str | None = None,
    yaw_deg: float | None = None,
) -> bytes:
    """Draw YOLOX box, threshold mask, long-edge angle and grasp point."""
    canvas = color_bgr.copy()
    mask_bool = mask.astype(bool)
    if mask_bool.any():
        alpha = 0.5
        green = np.asarray((0, 255, 0), dtype=np.uint8)
        canvas[mask_bool] = (
            canvas[mask_bool].astype(np.float32) * (1.0 - alpha)
            + green.astype(np.float32) * alpha
        ).astype(np.uint8)
    contours, _ = cv2.findContours(mask, cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    cv2.drawContours(canvas, contours, -1, (40, 255, 90), 3)
    ys, xs = np.where(mask > 0)
    if center_px is None:
        if len(xs):
            cx, cy = int(np.median(xs)), int(np.median(ys))
        else:
            cx, cy = 0, 0
    else:
        cx, cy = int(center_px[0]), int(center_px[1])
    if bbox is not None:
        x1, y1, x2, y2 = [int(round(value)) for value in bbox]
        cv2.rectangle(canvas, (x1, y1), (x2, y2), (0, 255, 255), 2)
    if yaw_deg is not None:
        length = 48.0
        dx = math.cos(math.radians(yaw_deg)) * length
        dy = math.sin(math.radians(yaw_deg)) * length
        cv2.line(
            canvas,
            (int(round(cx - dx)), int(round(cy - dy))),
            (int(round(cx + dx)), int(round(cy + dy))),
            (0, 140, 255),
            3,
            cv2.LINE_AA,
        )
    cv2.circle(canvas, (cx, cy), 8, (0, 0, 255), -1)
    cv2.circle(canvas, (cx, cy), 11, (255, 255, 255), 2)
    if normal is not None:
        intr = metadata["intrinsics"]
        center_depth_raw = (
            int(depth_raw[cy, cx])
            if 0 <= cy < depth_raw.shape[0] and 0 <= cx < depth_raw.shape[1]
            else 0
        )
        depth = (
            float(center_depth_raw) * float(metadata["depth_scale_m"])
            if center_depth_raw > 0
            else (float(np.median(depth_raw[ys, xs])) * float(metadata["depth_scale_m"]) if len(xs) else 0.5)
        )
        endpoint = np.asarray([cx, cy], dtype=np.float64)
        projected = np.asarray(
            [
                float(intr["fx"]) * normal[0] / max(depth, 1e-6),
                float(intr["fy"]) * normal[1] / max(depth, 1e-6),
            ]
        )
        endpoint += projected * 0.08
        end = (
            int(np.clip(round(endpoint[0]), 0, color_bgr.shape[1] - 1)),
            int(np.clip(round(endpoint[1]), 0, color_bgr.shape[0] - 1)),
        )
        cv2.arrowedLine(canvas, (cx, cy), end, (0, 80, 255), 3, cv2.LINE_AA, tipLength=0.22)
    if label:
        cv2.putText(
            canvas, label, (max(8, cx - 70), max(24, cy - 18)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.62, (0, 255, 255), 2, cv2.LINE_AA,
        )
    cv2.putText(
        canvas, "YOLOX + COLOR MASK", (10, 24),
        cv2.FONT_HERSHEY_SIMPLEX, 0.62, (40, 255, 90), 2, cv2.LINE_AA,
    )
    cv2.putText(
        canvas, "GRASP CENTER", (max(10, cx - 70), min(color_bgr.shape[0] - 12, cy + 34)),
        cv2.FONT_HERSHEY_SIMPLEX, 0.55, (0, 0, 255), 2, cv2.LINE_AA,
    )
    roi_y1, roi_y2, roi_x1, roi_x2 = _roi_bounds(color_bgr.shape)
    if bool((CONFIG.get("grasp_roi", CONFIG.get("roi", {})) or {}).get("enabled", True)):
        cv2.rectangle(
            canvas, (roi_x1, roi_y1),
            (max(roi_x1, roi_x2 - 1), max(roi_y1, roi_y2 - 1)),
            (255, 80, 0), 2,
        )
        cv2.putText(
            canvas, "PICK ROI", (roi_x1 + 8, min(color_bgr.shape[0] - 8, roi_y1 + 24)),
            cv2.FONT_HERSHEY_SIMPLEX, 0.58, (255, 80, 0), 2, cv2.LINE_AA,
        )
    if diagnostics:
        method = str(diagnostics.get("grasp_point_method", ""))
        if method:
            cv2.putText(
                canvas, f"center: {method}", (12, color_bgr.shape[0] - 14),
                cv2.FONT_HERSHEY_SIMPLEX, 0.52, (255, 255, 255), 1, cv2.LINE_AA,
            )
    ok, encoded = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("抓取叠加图编码失败")
    return encoded.tobytes()


def analyze_snapshot(
    color: np.ndarray,
    depth: np.ndarray,
    metadata: dict[str, Any],
    snapshot_id: str = "",
) -> dict[str, Any]:
    """Core YOLOX grasp analysis shared by the HTTP route and tests."""
    candidates = detect_objects(color, depth, metadata)
    if not candidates:
        return {
            "status": "NO_OBJECTS",
            "snapshot_id": snapshot_id,
            "reason": "YOLOX_NO_VALID_TARGET",
            "model": model_status(),
        }
    best = candidates[0]
    theta = float(best["theta_rad"])
    center_base = best["center_base"]
    diagnostics = best["diagnostics"]
    mask_area = int(np.count_nonzero(best["mask"]))
    normal = surface_normal(best["mask"], depth, metadata)
    label = f"{best['class_name']} {best['score']:.2f} yaw={best['yaw_deg']:.0f}"
    overlay = make_overlay(
        color, best["mask"], depth, metadata, normal,
        center_px=best["center_px"], diagnostics=diagnostics,
        bbox=best["bbox"], label=label, yaw_deg=best["yaw_deg"],
    )
    if snapshot_id:
        with OVERLAY_LOCK:
            OVERLAYS[snapshot_id] = overlay
            while len(OVERLAYS) > 30:
                OVERLAYS.pop(next(iter(OVERLAYS)), None)
    rz = _normalise_angle(float(metadata["robot_pose"]["rz"]) + theta)
    global_z_offset = float(CONFIG.get("grasp_z_offset_m", 0.0))
    class_z_offsets = CONFIG.get("class_grasp_z_offsets_m") or {}
    class_z_offset = float(class_z_offsets.get(best["class_name"], 0.0) or 0.0)
    response = {
        "status": "TARGET",
        "snapshot_id": snapshot_id,
        "confidence": float(best["score"]),
        "center_camera_m": best["center_camera"].tolist(),
        "center_pixel": {"u": int(best["center_px"][0]), "v": int(best["center_px"][1])},
        "target_base": {
            "x": float(center_base[0]),
            "y": float(center_base[1]),
            "z": float(center_base[2]) + global_z_offset + class_z_offset,
            "rz": float(rz),
        },
        "grasp_z_offset_m": global_z_offset + class_z_offset,
        "class_grasp_z_offset_m": class_z_offset,
        "theta_rad": theta,
        "angle_source": "yolox_color_mask",
        "angle_mask_area_px": mask_area,
        "mask_area_px": mask_area,
        "depth_filter": diagnostics,
        "object_dimensions": {
            "width_m": float(diagnostics.get("object_width_m", 0.0)),
            "length_m": float(diagnostics.get("object_length_m", 0.0)),
            "height_m": float(
                diagnostics.get("object_height_base_m") or diagnostics.get("object_height_m", 0.0)
            ),
            "max_span_m": float(diagnostics.get("object_max_span_m", 0.0)),
        },
        "surface_normal_camera": normal.tolist(),
        "yolox": {
            "class_name": best["class_name"],
            "class_index": int(best["class_index"]),
            "score": float(best["score"]),
            "bbox": [float(value) for value in best["bbox"]],
            "yaw_deg": float(best["yaw_deg"]),
            "long_side_px": float(best["long_side_px"]),
            "short_side_px": float(best["short_side_px"]),
            "box_points": best["box_points"],
            "candidates": len(candidates),
            "model_checkpoint": MODEL_CHECKPOINT,
        },
        "overlay_url": f"/api/vision/grasp/{snapshot_id}/overlay.png",
    }
    return response


@app.get("/health")
def health():
    settings = _model_settings()
    loaded = PREDICTOR is not None
    return jsonify(
        {
            "status": "ok" if loaded else "degraded",
            "model_loaded": loaded,
            "model_warmed": MODEL_WARMED,
            "engine": "yolox",
            "checkpoint": MODEL_CHECKPOINT or str(settings["_checkpoint_path"]),
            "configured_checkpoint": str(settings["_configured_checkpoint_path"]),
            "class_names": list(CLASS_NAMES),
            "error": MODEL_ERROR,
        }
    )


@app.post("/api/vision/reload_model")
def reload_model():
    try:
        load_model(force=True)
        return jsonify({"status": "ok", **model_status()})
    except Exception as exc:
        return jsonify({"status": "ERROR", "error": {"code": "MODEL_LOAD_FAILED", "message": str(exc)}, **model_status()}), 503


@app.post("/api/vision/grasp")
def vision_grasp():
    body = request.get_json(silent=True) or {}
    snapshot_id = str(body.get("snapshot_id") or "")
    if not snapshot_id:
        return jsonify({"status": "ERROR", "error": {"code": "SNAPSHOT_REQUIRED", "message": "缺少 snapshot_id"}}), 400
    try:
        color, depth, metadata = download_snapshot(snapshot_id)
        response = analyze_snapshot(color, depth, metadata, snapshot_id=snapshot_id)
        return jsonify(response)
    except RuntimeError as exc:
        message = str(exc)
        if "YOLOX" in message or "模型" in message:
            return jsonify({
                "status": "ERROR",
                "error": {"code": "GRASP_MODEL_NOT_READY", "message": message},
                "model": model_status(),
            }), 503
        return jsonify({"status": "ERROR", "error": {"code": "GRASP_VISION_FAILED", "message": message}}), 500
    except Exception as exc:
        return jsonify({"status": "ERROR", "error": {"code": "GRASP_VISION_FAILED", "message": str(exc)}}), 500


@app.get("/api/vision/grasp/<snapshot_id>/overlay.png")
def grasp_overlay(snapshot_id: str):
    with OVERLAY_LOCK:
        encoded = OVERLAYS.get(snapshot_id)
    if encoded is None:
        return jsonify({"status": "ERROR", "error": "抓取叠加图不存在或已过期"}), 404
    return Response(encoded, mimetype="image/png")


if __name__ == "__main__":
    settings = _model_settings()
    if bool(settings.get("preload", True)):
        try:
            print("[YOLOX] 正在加载模型并预热...", flush=True)
            load_model()
            print(f"[YOLOX] 模型就绪，预热={'完成' if MODEL_WARMED else '未完成'}", flush=True)
        except Exception as exc:
            print(f"[YOLOX] 启动加载失败，将在首次请求时重试: {exc}", flush=True)
    app.run(
        host=CONFIG.get("host", "192.168.10.243"),
        port=int(CONFIG.get("port", 1233)),
        threaded=True,
        use_reloader=False,
    )
