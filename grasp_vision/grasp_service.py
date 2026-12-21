"""SAM3 + RGB-D point-cloud service driven only by immutable camera snapshots."""

from __future__ import annotations

import io
import json
import math
import sys
import threading
from contextlib import nullcontext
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


def handeye_path() -> Path:
    configured = Path(str(CONFIG.get("handeye_file") or "../camera_vision/handeye_calibration.json"))
    return configured if configured.is_absolute() else (HERE / configured).resolve()


def load_handeye() -> dict[str, Any]:
    """Load the shared, latest calibration used by all coordinate paths."""
    return json.loads(handeye_path().read_text(encoding="utf-8"))
MODEL_LOCK = threading.Lock()
MODEL: Any = None
PROCESSOR: Any = None
MODEL_WARMED = False
OVERLAY_LOCK = threading.Lock()
OVERLAYS: dict[str, bytes] = {}

app = Flask(__name__)


def _sam_autocast(torch: Any):
    """Use the CUDA bfloat16 context used by the original SAM3 service.

    The real deployment runs on CUDA.  The null context keeps utility tests
    importable on a CPU-only development machine without changing the CUDA
    path used in production.
    """
    if torch.cuda.is_available():
        return torch.autocast("cuda", dtype=torch.bfloat16)
    return nullcontext()


def _roi_bounds(shape: tuple[int, int] | tuple[int, int, int]) -> tuple[int, int, int, int]:
    """Return the configured image ROI as ``(y1, y2, x1, x2)``.

    This is a visual recognition ROI only.  It is deliberately not a robot
    workspace check; it mirrors the original UnorderPick ROI so the tray and
    other non-pickable image regions never reach SAM3.
    """
    height, width = int(shape[0]), int(shape[1])
    roi = CONFIG.get("grasp_roi", CONFIG.get("roi", {})) or {}
    if not bool(roi.get("enabled", True)):
        return 0, height, 0, width
    top = float(roi.get("top", 0.05))
    bottom = float(roi.get("bottom", 0.75))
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


def _warmup_model(processor: Any) -> None:
    """Run one small SAM3 request before serving the first real snapshot."""
    global MODEL_WARMED
    if MODEL_WARMED:
        return
    import torch
    from PIL import Image

    warmup_path = Path(str(CONFIG.get("warmup_image", "")))
    if warmup_path.is_file():
        image = Image.open(warmup_path).convert("RGB")
    else:
        # A deterministic image is enough to initialize the image encoder and
        # text-prompt path; the warm-up result is intentionally discarded.
        y1, y2, x1, x2 = _roi_bounds((480, 640))
        image = Image.fromarray(np.zeros((max(1, y2 - y1), max(1, x2 - x1), 3), dtype=np.uint8))
    try:
        with torch.no_grad(), _sam_autocast(torch):
            state = processor.set_image(image)
            processor.set_text_prompt(
                state=state,
                prompt=str((CONFIG.get("prompts") or ["object"])[0]),
            )
            processor.reset_all_prompts(state)
        if torch.cuda.is_available():
            torch.cuda.synchronize()
        MODEL_WARMED = True
    except Exception as exc:
        # A failed warm-up must not prevent the service from starting; the
        # normal request path will retry with the actual camera image.
        print(f"[SAM3] 预热失败，将在首次请求时重试: {exc}")


def load_model() -> tuple[Any, Any]:
    global MODEL, PROCESSOR
    with MODEL_LOCK:
        if MODEL is not None:
            if not MODEL_WARMED:
                _warmup_model(PROCESSOR)
            return MODEL, PROCESSOR
        import torch
        from sam3.model_builder import build_sam3_image_model
        from sam3.model.sam3_image_processor import Sam3Processor
        torch.backends.cuda.matmul.allow_tf32 = True
        torch.backends.cudnn.allow_tf32 = True
        MODEL = build_sam3_image_model(checkpoint_path=CONFIG["model_checkpoint"], load_from_HF=False)
        PROCESSOR = Sam3Processor(MODEL, confidence_threshold=float(CONFIG["confidence_threshold"]))
        _warmup_model(PROCESSOR)
        return MODEL, PROCESSOR


def download_snapshot(snapshot_id: str) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    base = str(CONFIG["camera_base_url"]).rstrip("/")
    response = requests.get(f"{base}/api/snapshots/{snapshot_id}/rgbd.npz", timeout=20)
    response.raise_for_status()
    with np.load(io.BytesIO(response.content), allow_pickle=False) as data:
        color = data["color_bgr"].copy()
        depth = data["depth_raw"].copy()
        metadata = json.loads(str(data["metadata_json"].item()))
    return color, depth, metadata


def _depth_fallback_mask(
    color_bgr: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
    shape: tuple[int, int],
) -> np.ndarray | None:
    """Build a conservative foreground candidate when SAM misses an item."""
    if depth_raw.shape[:2] != shape or color_bgr.shape[:2] != shape:
        return None
    y1, y2, x1, x2 = _roi_bounds(shape)
    depth_scale = float(metadata.get("depth_scale_m", 0.0) or 0.0)
    if depth_scale <= 0.0 or y2 <= y1 or x2 <= x1:
        return None
    depth_m = depth_raw.astype(np.float32) * depth_scale
    valid = np.isfinite(depth_m) & (depth_raw > 0)
    roi_depth = depth_m[y1:y2, x1:x2]
    roi_valid = valid[y1:y2, x1:x2]
    values = roi_depth[roi_valid]
    if values.size < int(CONFIG.get("minimum_depth_points", 80)):
        return None
    # The table is the dominant surface in the pick ROI.  A percentile is
    # robust to a small number of raised objects and their shadows.
    table_depth = float(np.percentile(values, 55.0))
    depth_cfg = CONFIG.get("depth_filter", {}) or {}
    min_height = float(depth_cfg.get("minimum_object_height_m", 0.008))
    foreground = roi_valid & (roi_depth <= table_depth - min_height)
    kernel = np.ones((3, 3), np.uint8)
    foreground = cv2.morphologyEx(foreground.astype(np.uint8), cv2.MORPH_OPEN, kernel)
    foreground = cv2.morphologyEx(foreground, cv2.MORPH_CLOSE, kernel)
    count, labels, stats, _ = cv2.connectedComponentsWithStats(foreground, 8)
    minimum_area = int(depth_cfg.get("fallback_minimum_area_px", 80))
    minimum_color_contrast = float(depth_cfg.get("fallback_minimum_color_contrast", 10.0))
    # ``component`` is labelled in the cropped depth ROI, so colour
    # statistics must use the same cropped coordinate system.  Indexing the
    # full 640-pixel image with a 435-pixel ROI mask caused a boolean-shape
    # exception and made Worker retry the same frame indefinitely.
    lab_image = cv2.cvtColor(color_bgr, cv2.COLOR_BGR2LAB).astype(np.float32)
    lab_roi = lab_image[y1:y2, x1:x2]
    edge_margin = max(0, int(depth_cfg.get("fallback_edge_margin_px", 12)))
    best_label = 0
    best_key: tuple[float, float, int] | None = None
    for label in range(1, count):
        area = int(stats[label, cv2.CC_STAT_AREA])
        if area < minimum_area:
            continue
        left = int(stats[label, cv2.CC_STAT_LEFT])
        top = int(stats[label, cv2.CC_STAT_TOP])
        width = int(stats[label, cv2.CC_STAT_WIDTH])
        height = int(stats[label, cv2.CC_STAT_HEIGHT])
        # Depth dropouts and camera-frame fixtures often form the highest blob
        # right along the ROI border.  They are not tabletop objects; reject
        # them before choosing the highest connected component.
        roi_height, roi_width = roi_depth.shape[:2]
        if (
            left <= edge_margin
            or top <= edge_margin
            or left + width >= roi_width - edge_margin
            or top + height >= roi_height - edge_margin
        ):
            continue
        component = labels == label
        # A depth speckle can be closer than the table while having exactly
        # the same colour as its surroundings (as happened with the dark
        # fixture at the top of the supplied frame).  Real objects, including
        # the battery, have a measurable local Lab-colour contrast.
        dilated_component = cv2.dilate(component.astype(np.uint8), np.ones((15, 15), np.uint8)).astype(bool)
        ring = dilated_component & ~component
        component_colour = lab_roi[component].mean(axis=0)
        ring_values = lab_roi[ring]
        colour_contrast = float(np.linalg.norm(component_colour - ring_values.mean(axis=0))) if len(ring_values) else 0.0
        if colour_contrast < minimum_color_contrast:
            continue
        highest = float(np.min(roi_depth[component]))
        key = (colour_contrast, -highest, area)
        if best_key is None or key > best_key:
            best_key, best_label = key, label
    if best_label == 0:
        return None
    full_mask = np.zeros(shape, dtype=np.uint8)
    full_mask[y1:y2, x1:x2] = (labels == best_label).astype(np.uint8)
    return full_mask


def best_sam_mask(
    color_bgr: np.ndarray,
    depth_raw: np.ndarray | None = None,
    metadata: dict[str, Any] | None = None,
    prompt_stats: dict[str, dict[str, Any]] | None = None,
) -> tuple[np.ndarray | None, float, str | None]:
    """Choose a SAM3 mask using model confidence plus valid point-cloud data."""
    import torch
    _, processor = load_model()
    height, width = color_bgr.shape[:2]
    roi_y1, roi_y2, roi_x1, roi_x2 = _roi_bounds(color_bgr.shape)
    color_roi = color_bgr[roi_y1:roi_y2, roi_x1:roi_x2]
    if color_roi.size == 0:
        return None, 0.0, None
    rgb = cv2.cvtColor(color_roi, cv2.COLOR_BGR2RGB)
    from PIL import Image
    image = Image.fromarray(rgb)
    best: tuple[float, float, int, np.ndarray, str] | None = None
    stats: dict[str, dict[str, Any]] | None = {} if prompt_stats is not None else None
    with MODEL_LOCK, torch.no_grad(), _sam_autocast(torch):
        state = processor.set_image(image)
        for prompt in CONFIG["prompts"]:
            prompt_key = str(prompt)
            prompt_stat = None
            if stats is not None:
                prompt_stat = stats.setdefault(prompt_key, {"prompt": prompt_key, "candidates": 0, "valid_candidates": 0, "best_quality": 0.0, "best_confidence": 0.0, "best_depth_valid_ratio": 0.0, "best_area_px": 0})
            result = processor.set_text_prompt(state=state, prompt=prompt)
            masks, scores = result.get("masks", []), result.get("scores", [])
            for index, raw_mask in enumerate(masks):
                if prompt_stat is not None:
                    prompt_stat["candidates"] += 1
                mask = raw_mask.detach().float().cpu().numpy() if hasattr(raw_mask, "detach") else np.asarray(raw_mask)
                mask = np.squeeze(mask)
                if mask.ndim > 2:
                    mask = mask[0]
                if mask.shape != color_roi.shape[:2]:
                    mask = cv2.resize(mask.astype(np.float32), (color_roi.shape[1], color_roi.shape[0]))
                mask = (mask > 0.5).astype(np.uint8)
                area = int(mask.sum())
                # A fixture entering through the camera/ROI border (most
                # notably the gripper at the lower-right of the pick view)
                # must never become a grasp target.  Keep this as a small
                # configurable border rejection in addition to the ROI
                # itself; legitimate tabletop objects remain unaffected when
                # they are inside the configured white-table region.
                edge_margin = max(0, int((CONFIG.get("depth_filter", {}) or {}).get("mask_edge_margin_px", 0)))
                if edge_margin > 0 and area > 0:
                    mask_ys, mask_xs = np.where(mask > 0)
                    roi_h, roi_w = mask.shape[:2]
                    if (
                        int(mask_xs.min()) <= edge_margin
                        or int(mask_ys.min()) <= edge_margin
                        or int(mask_xs.max()) >= roi_w - 1 - edge_margin
                        or int(mask_ys.max()) >= roi_h - 1 - edge_margin
                    ):
                        continue
                score_value = scores[index] if index < len(scores) else 0.0
                score = float(score_value.item() if hasattr(score_value, "item") else score_value)
                full_mask = np.zeros((height, width), dtype=np.uint8)
                full_mask[roi_y1:roi_y2, roi_x1:roi_x2] = mask
                filtered_area = area
                depth_valid_ratio = 0.0
                if depth_raw is not None and metadata is not None:
                    try:
                        filtered, _, _ = refine_mask_by_depth(full_mask, depth_raw, metadata)
                        filtered_area = int(filtered.sum())
                        if filtered_area < int(CONFIG["minimum_mask_area_px"]):
                            continue
                        depth_valid_ratio = filtered_area / float(max(1, area))
                    except Exception:
                        continue
                if area / float(max(1, height * width)) > 0.45:
                    continue
                # Keep SAM confidence dominant, using point-cloud validity to
                # reject table/shadow masks and break close confidence ties.
                quality = 0.70 * score + 0.20 * depth_valid_ratio + 0.10 * min(1.0, filtered_area / 5000.0)
                if prompt_stat is not None:
                    prompt_stat["valid_candidates"] += 1
                    if quality > float(prompt_stat["best_quality"]):
                        prompt_stat.update({"best_quality": float(quality), "best_confidence": float(score), "best_depth_valid_ratio": float(depth_valid_ratio), "best_area_px": int(filtered_area)})
                candidate = (quality, score, area, full_mask, str(prompt))
                if best is None or (candidate[0], candidate[1], candidate[2]) > (best[0], best[1], best[2]):
                    best = candidate
            processor.reset_all_prompts(state)
    if best is not None and best[2] >= int(CONFIG["minimum_mask_area_px"]):
        if prompt_stats is not None:
            prompt_stats.update(stats or {})
        return best[3], best[1], best[4]
    if depth_raw is not None and metadata is not None:
        fallback = _depth_fallback_mask(color_bgr, depth_raw, metadata, (height, width))
        if fallback is not None:
            if prompt_stats is not None:
                prompt_stats.update(stats or {})
            return fallback, 0.0, "pointcloud depth fallback"
    if prompt_stats is not None:
        prompt_stats.update(stats or {})
    return None, 0.0, None


def grasp_angle(mask: np.ndarray) -> float:
    """Match the original UnorderPick longest-convex-hull-edge angle."""
    contours, _ = cv2.findContours(mask.astype(np.uint8), cv2.RETR_EXTERNAL, cv2.CHAIN_APPROX_SIMPLE)
    if not contours:
        raise RuntimeError("无法从掩码计算抓取角度")
    largest_contour = max(contours, key=cv2.contourArea)
    contour_points = largest_contour.reshape(-1, 2)
    if len(contour_points) < 4:
        raise RuntimeError("掩码轮廓点不足，无法计算抓取角度")
    hull_points = cv2.convexHull(contour_points, returnPoints=True).reshape(-1, 2)
    if len(hull_points) < 4:
        hull_points = contour_points
    edges: list[tuple[float, int, int]] = []
    count = len(hull_points)
    for index in range(count):
        p1 = hull_points[index]
        p2 = hull_points[(index + 1) % count]
        dx = int(p2[0] - p1[0])
        dy = int(p2[1] - p1[1])
        edges.append((math.hypot(dx, dy), dx, dy))
    _, dx, dy = max(edges, key=lambda item: item[0])
    if dx < 0:
        dx, dy = -dx, -dy
    angle_rad = -(math.atan2(dy, dx) + math.pi / 2)
    while angle_rad > math.pi / 2:
        angle_rad -= math.pi
    while angle_rad < -math.pi / 2:
        angle_rad += math.pi
    return angle_rad


def refine_mask_by_depth(
    mask: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, dict[str, Any]]:
    """Remove table/shadow pixels while preserving the semantic mask centre.

    SAM3 is still responsible for the semantic 2D mask.  Depth only removes
    pixels that sit on the same surface as the table (the common shadow
    failure mode).  The returned highest-point mask is retained only for
    diagnostics/backwards compatibility; grasping always uses the mask
    centroid in ``target_from_depth``.  It never imposes a robot
    motion/workspace limit.
    """
    if mask.shape != depth_raw.shape:
        raise ValueError("掩码和深度图尺寸不一致")
    depth_cfg = CONFIG.get("depth_filter", {}) or {}
    depth_scale = float(metadata["depth_scale_m"])
    if depth_scale <= 0:
        raise ValueError("无效深度比例")
    depth_m = depth_raw.astype(np.float64) * depth_scale
    valid_depth = np.isfinite(depth_m) & (depth_raw > 0)
    max_depth = float(depth_cfg.get("max_depth_m", 1.2))
    valid_depth &= depth_m <= max_depth
    mask_bool = mask.astype(bool)
    mask_depth = mask_bool & valid_depth
    ys, xs = np.where(mask_depth)
    minimum_points = int(CONFIG.get("minimum_depth_points", 80))
    if len(xs) < minimum_points:
        raise RuntimeError("目标掩码内有效深度点不足")

    # Estimate the table from a narrow ring around the SAM mask.  This keeps
    # perspective variation local and makes a cast shadow (same Z as the
    # ring/table) fail the object-height test.
    kernel_size = max(3, int(depth_cfg.get("table_ring_dilate_px", 21)))
    if kernel_size % 2 == 0:
        kernel_size += 1
    dilated = cv2.dilate(mask_bool.astype(np.uint8), np.ones((kernel_size, kernel_size), np.uint8), iterations=1).astype(bool)
    ring = dilated & ~mask_bool & valid_depth
    ring_values = depth_m[ring]
    minimum_table_points = int(depth_cfg.get("minimum_table_points", 200))
    if len(ring_values) < minimum_table_points:
        roi_y1, roi_y2, roi_x1, roi_x2 = _roi_bounds(depth_raw.shape)
        yy = np.indices(depth_raw.shape, dtype=np.int32)[0]
        # Prefer the strip below the recognition ROI, which is normally the
        # same bare tabletop and cannot contain a tray excluded above.
        lower_table = (~mask_bool & valid_depth & (yy >= roi_y2))
        ring_values = depth_m[lower_table]
        if len(ring_values) < minimum_table_points:
            # Last fallback: all valid pixels outside the semantic mask.  The
            # median is robust to a small amount of background/fixture depth.
            ring_values = depth_m[~mask_bool & valid_depth]
    table_depth = float(np.median(ring_values)) if len(ring_values) >= minimum_table_points else None
    min_object_height = float(depth_cfg.get("minimum_object_height_m", 0.008))
    if table_depth is not None:
        object_mask = mask_depth & (depth_m <= table_depth - min_object_height)
    else:
        object_mask = mask_depth.copy()
    if int(object_mask.sum()) < minimum_points and table_depth is None:
        # Keep a deterministic fallback for scenes where the local table ring
        # is occluded, while still preferring the nearest valid surface.
        z_min_fallback = float(np.min(depth_m[mask_depth]))
        fallback_band = float(depth_cfg.get("fallback_highest_band_m", 0.08))
        object_mask = mask_depth & (depth_m <= z_min_fallback + fallback_band)
    if int(object_mask.sum()) < minimum_points:
        raise RuntimeError("有效深度过滤后目标点不足，可能只有桌面阴影")

    # Close small depth holes but do not expand into the surrounding table.
    morph_size = max(1, int(depth_cfg.get("morph_kernel_px", 3)))
    if morph_size > 1:
        morph_kernel = np.ones((morph_size, morph_size), np.uint8)
        object_mask = cv2.morphologyEx(object_mask.astype(np.uint8), cv2.MORPH_CLOSE, morph_kernel).astype(bool)
        object_mask &= mask_depth

    z_min = float(np.min(depth_m[object_mask]))
    highest_band = float(depth_cfg.get("highest_band_m", 0.08))
    highest_mask = object_mask & (depth_m <= z_min + highest_band)
    if int(highest_mask.sum()) < int(depth_cfg.get("minimum_highest_points", 30)):
        highest_mask = object_mask.copy()
    diagnostics = {
        "table_depth_m": table_depth,
        "minimum_object_height_m": min_object_height,
        "highest_depth_m": z_min,
        "highest_band_m": highest_band,
        "sam_valid_depth_points": int(mask_depth.sum()),
        "depth_filtered_mask_area_px": int(object_mask.sum()),
        "highest_point_mask_area_px": int(highest_mask.sum()),
        "shadow_pixels_removed": int(mask_bool.sum() - object_mask.sum()),
        "table_depth_estimated": table_depth is not None,
    }
    return object_mask.astype(np.uint8), highest_mask.astype(np.uint8), diagnostics


def classify_grasp_shape(mask: np.ndarray) -> tuple[str, dict[str, float | int]]:
    """Classify the usable mask for choosing its grasp reference point.

    All contours use the semantic mask centre. Depth is sampled only at that
    centre (or the nearest valid pixel when the centre has a depth hole), so
    object shape never changes the grasp-point policy and no workspace gate is
    introduced here.
    """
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
    # The thresholds tolerate rasterized masks and mild perspective while
    # rejecting concave/fragmented masks as regular shapes.
    if vertices == 4 and rectangularity >= 0.78 and solidity >= 0.90:
        return "RECTANGLE", metrics
    if circularity >= 0.80 and solidity >= 0.90:
        return "CIRCLE", metrics
    return "IRREGULAR", metrics


def _deproject_pixel(
    u: int,
    v: int,
    depth_m: np.ndarray,
    metadata: dict[str, Any],
) -> np.ndarray:
    intr = metadata["intrinsics"]
    depth = float(depth_m[v, u])
    return np.asarray([
        (float(u) - float(intr["ppx"])) * depth / float(intr["fx"]),
        (float(v) - float(intr["ppy"])) * depth / float(intr["fy"]),
        depth,
    ], dtype=np.float64)


def target_from_depth(
    mask: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
) -> tuple[np.ndarray, np.ndarray, tuple[int, int], np.ndarray, dict[str, Any]]:
    filtered_mask, _highest_mask, diagnostics = refine_mask_by_depth(mask, depth_raw, metadata)
    depth_m_all = depth_raw.astype(np.float64) * float(metadata["depth_scale_m"])
    valid_object = (filtered_mask > 0) & np.isfinite(depth_m_all) & (depth_raw > 0)
    ys_object, xs_object = np.where(valid_object)
    if len(xs_object) == 0:
        raise RuntimeError("有效抓取点为空")
    intr = metadata["intrinsics"]
    shape_type, shape_metrics = classify_grasp_shape(filtered_mask)
    # Always use the 2-D semantic mask centroid, regardless of whether the
    # contour is regular or irregular.  The former irregular-shape branch
    # selected the highest point cloud and moved the grasp away from the
    # requested centre (notably on batteries).
    if valid_object.any():
        # If the exact centroid pixel has a depth hole, use the nearest valid
        # object pixel only to recover a depth value while keeping the centre.
        moments = cv2.moments(filtered_mask.astype(np.uint8), binaryImage=True)
        center_u = int(round(float(moments["m10"]) / max(float(moments["m00"]), 1.0)))
        center_v = int(round(float(moments["m01"]) / max(float(moments["m00"]), 1.0)))
        center_u = int(np.clip(center_u, 0, depth_raw.shape[1] - 1))
        center_v = int(np.clip(center_v, 0, depth_raw.shape[0] - 1))
        if not valid_object[center_v, center_u]:
            nearest = np.argmin((xs_object - center_u) ** 2 + (ys_object - center_v) ** 2)
            center_u, center_v = int(xs_object[nearest]), int(ys_object[nearest])
        # A single depth pixel is noisy on RealSense edges and can move the
        # transformed XY point several millimetres.  Keep the 2-D semantic
        # centre, but use the median depth of a small valid neighbourhood.
        window = max(1, int((CONFIG.get("depth_filter", {}) or {}).get("center_depth_window_px", 5)))
        half = window // 2
        y0, y1 = max(0, center_v - half), min(depth_raw.shape[0], center_v + half + 1)
        x0, x1 = max(0, center_u - half), min(depth_raw.shape[1], center_u + half + 1)
        local_valid = valid_object[y0:y1, x0:x1]
        local_depths = depth_m_all[y0:y1, x0:x1][local_valid]
        min_samples = int((CONFIG.get("depth_filter", {}) or {}).get("center_depth_min_samples", 5))
        center_depth = float(np.median(local_depths)) if len(local_depths) >= min_samples else float(depth_m_all[center_v, center_u])
        center_camera = np.asarray([
            (float(center_u) - float(intr["ppx"])) * center_depth / float(intr["fx"]),
            (float(center_v) - float(intr["ppy"])) * center_depth / float(intr["fy"]),
            center_depth,
        ], dtype=np.float64)
        diagnostics["center_depth_samples"] = int(len(local_depths))
        diagnostics["center_depth_median_m"] = center_depth
        point_method = "MASK_CENTER"
        selected_depth_m = float(center_camera[2])
    diagnostics["shape_type"] = shape_type
    diagnostics["shape_metrics"] = shape_metrics
    diagnostics["grasp_point_method"] = point_method
    diagnostics["selected_grasp_depth_m"] = selected_depth_m
    base_t_camera = pose_to_matrix(metadata["robot_pose"]) @ handeye_for_serial(load_handeye(), metadata["serial"])

    # Keep the physical dimensions that the worker needs for placement.  The
    # semantic mask is already depth-filtered, so these measurements exclude
    # the cast shadow and are much more useful than a raw pixel bounding box.
    object_points_camera = np.column_stack(
        (
            (xs_object - float(intr["ppx"])) * depth_m_all[ys_object, xs_object] / float(intr["fx"]),
            (ys_object - float(intr["ppy"])) * depth_m_all[ys_object, xs_object] / float(intr["fy"]),
            depth_m_all[ys_object, xs_object],
        )
    )
    if len(object_points_camera):
        # Percentile extents reject isolated RealSense edge spikes while
        # retaining the full usable object size for the placement gripper.
        low = np.percentile(object_points_camera[:, :2], 2.0, axis=0)
        high = np.percentile(object_points_camera[:, :2], 98.0, axis=0)
        extent_x = max(0.0, float(high[0] - low[0]))
        extent_y = max(0.0, float(high[1] - low[1]))
        top_depth = float(np.min(object_points_camera[:, 2]))
        base_points = (base_t_camera[:3, :3] @ object_points_camera.T).T + base_t_camera[:3, 3]
        base_z_span = max(0.0, float(np.percentile(base_points[:, 2], 98.0) - np.percentile(base_points[:, 2], 2.0)))
    else:  # guarded above, retained for defensive response stability
        extent_x = extent_y = top_depth = base_z_span = 0.0
    table_depth = diagnostics.get("table_depth_m")
    object_height = max(0.0, float(table_depth) - top_depth) if table_depth is not None else base_z_span
    ys_mask, xs_mask = np.where(filtered_mask > 0)
    diagnostics.update(
        {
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
        }
    )
    return center_camera, transform_point(base_t_camera, center_camera), (center_u, center_v), filtered_mask, diagnostics


def surface_normal(mask: np.ndarray, depth_raw: np.ndarray, metadata: dict[str, Any]) -> np.ndarray:
    """Estimate a camera-frame surface normal from valid masked depth points."""
    ys, xs = np.where((mask > 0) & (depth_raw > 0))
    if len(xs) < 3:
        raise RuntimeError("目标掩码内有效深度点不足，无法估计法向量")
    intr = metadata["intrinsics"]
    depth = depth_raw[ys, xs].astype(np.float64) * float(metadata["depth_scale_m"])
    points = np.column_stack(((xs - float(intr["ppx"])) * depth / float(intr["fx"]), (ys - float(intr["ppy"])) * depth / float(intr["fy"]), depth))
    centered = points - np.median(points, axis=0)
    _, _, vh = np.linalg.svd(centered, full_matrices=False)
    normal = vh[-1]
    normal /= max(float(np.linalg.norm(normal)), 1e-9)
    if normal[2] > 0:
        normal = -normal
    return normal


def make_overlay(
    color_bgr: np.ndarray,
    mask: np.ndarray,
    depth_raw: np.ndarray,
    metadata: dict[str, Any],
    normal: np.ndarray,
    center_px: tuple[int, int] | None = None,
    diagnostics: dict[str, Any] | None = None,
) -> bytes:
    """Draw the visual result directly onto the captured RGB image.

    The frontend keeps the live stream separate, while this endpoint returns a
    complete annotated snapshot.  That makes the mask and normal immediately
    readable instead of floating over a black transparent canvas.
    """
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
        cx, cy = int(np.median(xs)), int(np.median(ys))
    else:
        cx, cy = int(center_px[0]), int(center_px[1])
    intr = metadata["intrinsics"]
    center_depth_raw = int(depth_raw[cy, cx]) if 0 <= cy < depth_raw.shape[0] and 0 <= cx < depth_raw.shape[1] else 0
    depth = (
        float(center_depth_raw) * float(metadata["depth_scale_m"])
        if center_depth_raw > 0
        else (float(np.median(depth_raw[ys, xs])) * float(metadata["depth_scale_m"]) if len(xs) else 0.5)
    )
    endpoint = np.asarray([cx, cy], dtype=np.float64)
    projected = np.asarray([float(intr["fx"]) * normal[0] / max(depth, 1e-6), float(intr["fy"]) * normal[1] / max(depth, 1e-6)])
    endpoint += projected * 0.08
    end = (
        int(np.clip(round(endpoint[0]), 0, color_bgr.shape[1] - 1)),
        int(np.clip(round(endpoint[1]), 0, color_bgr.shape[0] - 1)),
    )
    # Red = selected grasp reference (always the semantic mask centre);
    # orange arrow = normal.
    cv2.circle(canvas, (cx, cy), 8, (0, 0, 255), -1)
    cv2.circle(canvas, (cx, cy), 11, (255, 255, 255), 2)
    cv2.arrowedLine(canvas, (cx, cy), end, (0, 80, 255), 4, cv2.LINE_AA, tipLength=0.22)
    cv2.putText(canvas, "DEPTH MASK", (max(10, cx - 70), max(24, cy - 18)), cv2.FONT_HERSHEY_SIMPLEX, .65, (40, 255, 90), 2, cv2.LINE_AA)
    method_label = "CENTER"
    cv2.putText(canvas, f"GRASP {method_label}", (max(10, cx - 70), min(color_bgr.shape[0] - 12, cy + 34)), cv2.FONT_HERSHEY_SIMPLEX, .55, (0, 0, 255), 2, cv2.LINE_AA)
    cv2.putText(canvas, "NORMAL", (min(color_bgr.shape[1] - 110, end[0] + 8), max(24, end[1])), cv2.FONT_HERSHEY_SIMPLEX, .58, (0, 120, 255), 2, cv2.LINE_AA)
    roi_y1, roi_y2, roi_x1, roi_x2 = _roi_bounds(color_bgr.shape)
    if bool((CONFIG.get("grasp_roi", CONFIG.get("roi", {})) or {}).get("enabled", True)):
        cv2.rectangle(canvas, (roi_x1, roi_y1), (max(roi_x1, roi_x2 - 1), max(roi_y1, roi_y2 - 1)), (255, 80, 0), 2)
        cv2.putText(canvas, "PICK ROI", (roi_x1 + 8, min(color_bgr.shape[0] - 8, roi_y1 + 24)), cv2.FONT_HERSHEY_SIMPLEX, .58, (255, 80, 0), 2, cv2.LINE_AA)
    if diagnostics:
        removed = int(diagnostics.get("shadow_pixels_removed", 0))
        cv2.putText(canvas, f"shadow removed: {removed}px", (12, color_bgr.shape[0] - 14), cv2.FONT_HERSHEY_SIMPLEX, .52, (255, 255, 255), 1, cv2.LINE_AA)
    ok, encoded = cv2.imencode(".png", canvas)
    if not ok:
        raise RuntimeError("抓取叠加图编码失败")
    return encoded.tobytes()


@app.get("/health")
def health():
    return jsonify({"status": "ok", "model_loaded": MODEL is not None, "model_warmed": MODEL_WARMED})


@app.post("/api/vision/grasp")
def vision_grasp():
    body = request.get_json(silent=True) or {}
    snapshot_id = str(body.get("snapshot_id") or "")
    if not snapshot_id:
        return jsonify({"status": "ERROR", "error": {"code": "SNAPSHOT_REQUIRED", "message": "缺少 snapshot_id"}}), 400
    try:
        color, depth, metadata = download_snapshot(snapshot_id)
        prompt_stats: dict[str, dict[str, Any]] = {}
        mask, confidence, prompt = best_sam_mask(
            color, depth, metadata,
            prompt_stats=prompt_stats if bool(body.get("debug_prompts")) else None,
        )
        if mask is None:
            return jsonify({"status": "NO_OBJECTS", "snapshot_id": snapshot_id})
        sam_mask = mask.copy()
        try:
            center_camera, center_base, center_px, mask, depth_diagnostics = target_from_depth(mask, depth, metadata)
        except RuntimeError as exc:
            # A semantic mask made only of a cast shadow must not become a
            # grasp target (nor fail the whole TMS task).  Let the worker take
            # another observation just like the original no-object result.
            if "可能只有桌面阴影" in str(exc):
                return jsonify({
                    "status": "NO_OBJECTS",
                    "reason": "DEPTH_FILTER_REJECTED_SHADOW",
                    "snapshot_id": snapshot_id,
                    "sam_mask_area_px": int(sam_mask.sum()),
                })
            raise
        # Keep the original SAM geometry for orientation.  Depth filtering is
        # intentionally only used to remove cast-shadow pixels and choose the
        # 3-D grasp point; on thin/partly occluded objects it can leave a very
        # small fragment whose longest edge is not the object's real axis.
        theta = grasp_angle(sam_mask)
        normal = surface_normal(mask, depth, metadata)
        overlay = make_overlay(color, mask, depth, metadata, normal, center_px=center_px, diagnostics=depth_diagnostics)
        with OVERLAY_LOCK:
            OVERLAYS[snapshot_id] = overlay
            while len(OVERLAYS) > 30:
                OVERLAYS.pop(next(iter(OVERLAYS)), None)
        response = {
            "status": "TARGET", "snapshot_id": snapshot_id, "confidence": confidence, "prompt": prompt,
            "center_camera_m": center_camera.tolist(),
            "center_pixel": {"u": int(center_px[0]), "v": int(center_px[1])},
            "target_base": {
                "x": float(center_base[0]), "y": float(center_base[1]),
                "z": float(center_base[2]) + float(CONFIG.get("grasp_z_offset_m", 0.0)),
                "rz": float(metadata["robot_pose"]["rz"]) + theta,
            },
            "theta_rad": theta,
            "angle_source": "sam_mask",
            "angle_mask_area_px": int(sam_mask.sum()),
            "sam_mask_area_px": int(sam_mask.sum()),
            "mask_area_px": int(mask.sum()),
            "depth_filter": depth_diagnostics,
            "object_dimensions": {
                "width_m": float(depth_diagnostics.get("object_width_m", 0.0)),
                "length_m": float(depth_diagnostics.get("object_length_m", 0.0)),
                "height_m": float(depth_diagnostics.get("object_height_base_m") or depth_diagnostics.get("object_height_m", 0.0)),
                "max_span_m": float(depth_diagnostics.get("object_max_span_m", 0.0)),
            },
            "surface_normal_camera": normal.tolist(),
            "overlay_url": f"/api/vision/grasp/{snapshot_id}/overlay.png",
        }
        if bool(body.get("debug_prompts")):
            response["prompt_stats"] = sorted(
                prompt_stats.values(),
                key=lambda item: (
                    float(item.get("best_quality", 0.0)),
                    float(item.get("best_confidence", 0.0)),
                    int(item.get("best_area_px", 0)),
                ),
                reverse=True,
            )
        return jsonify(response)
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
    # Load and warm SAM3 before accepting the first real task.  Keeping this
    # in the process start path removes the one-time encoder/text-prompt cost
    # from the first robot cycle; requests still retain the same lazy fallback
    # if a development machine starts without the SAM3 dependencies.
    try:
        print("[SAM3] 正在加载模型并预热...", flush=True)
        load_model()
        print(f"[SAM3] 模型就绪，预热={'完成' if MODEL_WARMED else '未完成'}", flush=True)
    except Exception as exc:
        print(f"[SAM3] 启动加载失败，将在首次请求时重试: {exc}", flush=True)
    app.run(host=CONFIG.get("host", "192.168.10.243"), port=int(CONFIG.get("port", 1233)), threaded=True, use_reloader=False)
