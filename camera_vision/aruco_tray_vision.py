"""ArUco tray localization, 2x3 grid recovery, and marker-presence occupancy."""

from __future__ import annotations

import math
import copy
import threading
from typing import Any

import cv2
import numpy as np

try:
    from .vision_common import VisionError, deproject_pixels, handeye_for_serial, pose_to_matrix
except ImportError:  # direct camera_server.py execution
    from vision_common import VisionError, deproject_pixels, handeye_for_serial, pose_to_matrix


_GRID_CACHE_LOCK = threading.Lock()
_GRID_CACHE: dict[str, dict[str, Any]] = {}


def _camera_matrix(intrinsics: dict[str, Any]) -> np.ndarray:
    return np.asarray(
        [
            [float(intrinsics["fx"]), 0.0, float(intrinsics["ppx"])],
            [0.0, float(intrinsics["fy"]), float(intrinsics["ppy"])],
            [0.0, 0.0, 1.0],
        ],
        dtype=np.float64,
    )


def _distortion(intrinsics: dict[str, Any]) -> np.ndarray:
    values = np.asarray(intrinsics.get("coeffs") or [], dtype=np.float64).reshape(-1)
    if values.size in (4, 5, 8, 12, 14):
        return values
    return np.zeros(5, dtype=np.float64)


def _depth_center(
    depth: np.ndarray,
    center_px: np.ndarray,
    depth_scale_m: float,
    window_px: int,
) -> tuple[float | None, int]:
    height, width = depth.shape[:2]
    u, v = np.rint(center_px).astype(int)
    radius = max(1, int(window_px) // 2)
    x0, x1 = max(0, u - radius), min(width, u + radius + 1)
    y0, y1 = max(0, v - radius), min(height, v + radius + 1)
    values = depth[y0:y1, x0:x1].astype(np.float64)
    values = values[np.isfinite(values) & (values > 0)]
    if values.size == 0:
        return None, 0
    return float(np.median(values) * float(depth_scale_m)), int(values.size)


def _estimate_marker_pose(
    corners_px: np.ndarray,
    marker_length_m: float,
    camera_matrix: np.ndarray,
    distortion: np.ndarray,
) -> tuple[np.ndarray, np.ndarray, float]:
    half = marker_length_m / 2.0
    # OpenCV ArUco corner order is top-left, top-right, bottom-right,
    # bottom-left.  These are the corresponding IPPE_SQUARE object points.
    marker_points = np.asarray(
        [
            [-half, half, 0.0],
            [half, half, 0.0],
            [half, -half, 0.0],
            [-half, -half, 0.0],
        ],
        dtype=np.float64,
    )
    image_points = np.asarray(corners_px, dtype=np.float64).reshape(4, 2)
    ok, rvec, tvec = cv2.solvePnP(
        marker_points,
        image_points,
        camera_matrix,
        distortion,
        flags=cv2.SOLVEPNP_IPPE_SQUARE,
    )
    if not ok:
        ok, rvec, tvec = cv2.solvePnP(
            marker_points,
            image_points,
            camera_matrix,
            distortion,
            flags=cv2.SOLVEPNP_ITERATIVE,
        )
    if not ok:
        raise VisionError("ARUCO_POSE_FAILED", "ArUco 角点姿态求解失败")
    projected, _ = cv2.projectPoints(
        marker_points, rvec, tvec, camera_matrix, distortion
    )
    error_px = float(
        np.sqrt(np.mean(np.sum((projected.reshape(4, 2) - image_points) ** 2, axis=1)))
    )
    return rvec.reshape(3), tvec.reshape(3), error_px


def _rotation_matrix(rvec: np.ndarray) -> np.ndarray:
    return cv2.Rodrigues(np.asarray(rvec, dtype=np.float64).reshape(3, 1))[0]


def _normalize_angle(value: float) -> float:
    return (float(value) + math.pi) % (2.0 * math.pi) - math.pi


def _mean_rotation(rotations: list[np.ndarray]) -> np.ndarray | None:
    if not rotations:
        return None
    average = np.mean(np.stack(rotations, axis=0), axis=0)
    u, _s, vt = np.linalg.svd(average)
    rotation = u @ vt
    if np.linalg.det(rotation) < 0:
        u[:, -1] *= -1
        rotation = u @ vt
    return rotation


def _grid_position(pocket_id: int, columns: int) -> tuple[int, int]:
    zero_based = int(pocket_id) - 1
    return zero_based % columns, zero_based // columns


def _project_marker_corners(
    center_camera_m: np.ndarray,
    rotation_camera_marker: np.ndarray,
    marker_length_m: float,
    camera_matrix: np.ndarray,
    distortion: np.ndarray,
) -> tuple[np.ndarray, np.ndarray]:
    half = marker_length_m / 2.0
    marker_points = np.asarray(
        [
            [-half, half, 0.0],
            [half, half, 0.0],
            [half, -half, 0.0],
            [-half, -half, 0.0],
        ],
        dtype=np.float64,
    )
    rvec, _ = cv2.Rodrigues(rotation_camera_marker.astype(np.float64))
    projected, _ = cv2.projectPoints(
        marker_points,
        rvec,
        center_camera_m.reshape(3, 1),
        camera_matrix,
        distortion,
    )
    center_px, _ = cv2.projectPoints(
        np.zeros((1, 3), dtype=np.float64),
        rvec,
        center_camera_m.reshape(3, 1),
        camera_matrix,
        distortion,
    )
    return center_px.reshape(2), projected.reshape(4, 2)


def _infer_grid_geometry(
    markers: list[dict[str, Any]],
    expected_ids: list[int],
    id_to_pocket: dict[int, int],
    base_T_camera: np.ndarray,
    camera_matrix: np.ndarray,
    distortion: np.ndarray,
    marker_length_m: float,
    aruco_config: dict[str, Any],
) -> tuple[list[dict[str, Any]], dict[str, Any]]:
    """Estimate occluded tag locations from the rigid 2x3 ArUco layout.

    In the installed tray, increasing pocket ID across a row follows marker
    local +X and the second row follows local -Y.  Multiple visible tags fit
    those grid axes directly from aligned depth, which also covers any small
    sticker yaw differences.
    """
    if not markers:
        return [], {"available": False, "reason": "没有可见的 ArUco 锚点"}

    grid_config = aruco_config.get("grid", {})
    layout = grid_config.get("layout", [2, 3])
    rows, columns = int(layout[0]), int(layout[1])
    if rows != 2 or columns != 3:
        return [], {"available": False, "reason": "当前 ArUco 托盘配置必须为 2x3"}
    pitch_x_m = float(grid_config.get("pitch_x_mm", 70.0)) / 1000.0
    pitch_y_m = float(grid_config.get("pitch_y_mm", 70.0)) / 1000.0
    local_column_axis = np.asarray(
        grid_config.get("column_axis_marker", [1.0, 0.0, 0.0]), dtype=np.float64
    ).reshape(3)
    local_row_axis = np.asarray(
        grid_config.get("row_axis_marker", [0.0, -1.0, 0.0]), dtype=np.float64
    ).reshape(3)
    maximum_rms_mm = float(grid_config.get("maximum_fit_rms_mm", 8.0))

    usable = [
        marker for marker in markers
        if marker.get("_center_camera_m") is not None
        and marker.get("_rotation_camera_marker") is not None
    ]
    if not usable:
        return [], {"available": False, "reason": "可见码缺少有效深度锚点"}

    rotations = [
        np.asarray(marker["_rotation_camera_marker"], dtype=np.float64)
        for marker in usable
    ]
    mean_rotation = _mean_rotation(rotations)
    if mean_rotation is None:
        return [], {"available": False, "reason": "ArUco 朝向估计失败"}

    # Fit XYZ = origin + column * col + row * row whenever there are enough
    # non-collinear anchors.  The fit estimates actual tray rotation directly.
    grid_xy = np.asarray(
        [_grid_position(int(marker["pocket_id"]), columns) for marker in usable],
        dtype=np.float64,
    )
    centers = np.asarray(
        [marker["_center_camera_m"] for marker in usable], dtype=np.float64
    )
    design = np.column_stack([np.ones(len(usable)), grid_xy])
    rank = int(np.linalg.matrix_rank(design))
    fit_rms_mm: float | None = None
    if len(usable) >= 3 and rank == 3:
        coefficients, _residuals, _rank, _singular = np.linalg.lstsq(
            design, centers, rcond=None
        )
        fitted = design @ coefficients
        fit_rms_mm = float(np.sqrt(np.mean(np.sum((fitted - centers) ** 2, axis=1))) * 1000.0)
        if fit_rms_mm > maximum_rms_mm:
            return [], {
                "available": False,
                "reason": "可见码不符合 2x3 穴位网格",
                "anchor_count": len(usable),
                "fit_rms_mm": fit_rms_mm,
            }
        origin_camera = coefficients[0]
        column_vector_camera = coefficients[1]
        row_vector_camera = coefficients[2]
        fit_method = "multi_marker_depth_grid_fit"
    else:
        # A single marker still defines the board plane and yaw.  Use the
        # measured tray pitch in that marker's local frame; when two anchors
        # share a row/column, prefer their measured axis vector.
        column_vector_camera = (
            mean_rotation @ local_column_axis * pitch_x_m
        )
        row_vector_camera = mean_rotation @ local_row_axis * pitch_y_m
        for left_index in range(len(usable)):
            for right_index in range(left_index + 1, len(usable)):
                left_col, left_row = _grid_position(
                    int(usable[left_index]["pocket_id"]), columns
                )
                right_col, right_row = _grid_position(
                    int(usable[right_index]["pocket_id"]), columns
                )
                delta = centers[right_index] - centers[left_index]
                if left_row == right_row and right_col != left_col:
                    column_vector_camera = delta / (right_col - left_col)
                elif left_col == right_col and right_row != left_row:
                    row_vector_camera = delta / (right_row - left_row)
        grid_origins = []
        for marker, center in zip(usable, centers):
            col, row = _grid_position(int(marker["pocket_id"]), columns)
            grid_origins.append(
                center - column_vector_camera * col - row_vector_camera * row
            )
        origin_camera = np.mean(grid_origins, axis=0)
        fitted = np.asarray(
            [
                origin_camera
                + column_vector_camera * col
                + row_vector_camera * row
                for col, row in grid_xy
            ]
        )
        fit_rms_mm = float(np.sqrt(np.mean(np.sum((fitted - centers) ** 2, axis=1))) * 1000.0)
        if fit_rms_mm > maximum_rms_mm:
            return [], {
                "available": False,
                "reason": "ArUco 锚点与配置的标记方向/穴位间距不一致",
                "anchor_count": len(usable),
                "fit_rms_mm": fit_rms_mm,
            }
        fit_method = "single_marker_pose_grid" if len(usable) == 1 else "partial_marker_grid_fit"

    existing_ids = {int(marker["marker_id"]) for marker in markers}
    inferred: list[dict[str, Any]] = []
    marker_pose_base_rotation = base_T_camera[:3, :3] @ mean_rotation
    marker_yaw_base = math.atan2(
        float(marker_pose_base_rotation[1, 0]),
        float(marker_pose_base_rotation[0, 0]),
    )
    for marker_id in expected_ids:
        if marker_id in existing_ids:
            continue
        pocket_id = id_to_pocket[marker_id]
        col, row = _grid_position(pocket_id, columns)
        center_camera = (
            origin_camera + column_vector_camera * col + row_vector_camera * row
        )
        center_px, corners_px = _project_marker_corners(
            center_camera,
            mean_rotation,
            marker_length_m,
            camera_matrix,
            distortion,
        )
        center_base = (
            base_T_camera[:3, :3] @ center_camera + base_T_camera[:3, 3]
        )
        inferred.append(
            {
                "marker_id": marker_id,
                "pocket_id": pocket_id,
                "id": pocket_id,
                "status": "UNKNOWN",
                "corners_px": corners_px.tolist(),
                "center_px": center_px.tolist(),
                "target_base_m": center_base.tolist(),
                "center_base_top_m": center_base.tolist(),
                "marker_pose_base": {
                    "x": float(center_base[0]),
                    "y": float(center_base[1]),
                    "z": float(center_base[2]),
                    "yaw": float(marker_yaw_base),
                },
                "place_pose_base": {
                    "x": float(center_base[0]),
                    "y": float(center_base[1]),
                    "z": float(center_base[2]),
                    "rz": float(marker_yaw_base),
                },
                "place_rz": float(marker_yaw_base),
                "coordinate_source": "aruco_grid_interpolated",
                "geometry_source": "aruco_grid_interpolated",
                "diagnostics": {
                    "anchor_count": len(usable),
                    "grid_fit_method": fit_method,
                    "grid_fit_rms_mm": fit_rms_mm,
                    "target_is_marker_center_assumption": True,
                },
                "_center_camera_m": center_camera.tolist(),
                "_rotation_camera_marker": mean_rotation.tolist(),
            }
        )
    return inferred, {
        "available": True,
        "method": fit_method,
        "anchor_count": len(usable),
        "fit_rms_mm": fit_rms_mm,
        "column_pitch_estimate_mm": float(np.linalg.norm(column_vector_camera) * 1000.0),
        "row_pitch_estimate_mm": float(np.linalg.norm(row_vector_camera) * 1000.0),
    }


def _cache_pose_matches(cache: dict[str, Any], current_pose: dict[str, Any]) -> bool:
    try:
        previous = pose_to_matrix(cache["robot_pose"])
        current = pose_to_matrix(current_pose)
    except Exception:
        return False
    translation_delta_mm = float(np.linalg.norm(previous[:3, 3] - current[:3, 3]) * 1000.0)
    relative_rotation = previous[:3, :3].T @ current[:3, :3]
    angle = math.acos(
        max(-1.0, min(1.0, (float(np.trace(relative_rotation)) - 1.0) / 2.0))
    )
    return translation_delta_mm <= 10.0 and angle <= math.radians(1.0)


def _draw_overlay(
    image: np.ndarray,
    markers: list[dict[str, Any]],
    rejected_ids: list[int],
    expected_ids: list[int],
) -> np.ndarray:
    canvas = image.copy()
    status_colors = {
        "EMPTY": (45, 220, 60),
        "OCCUPIED": (40, 80, 235),
        "UNKNOWN": (0, 165, 255),
    }
    for marker in markers:
        if marker.get("corners_px") is None or marker.get("center_px") is None:
            continue
        corners = np.rint(np.asarray(marker["corners_px"])).astype(np.int32)
        center = tuple(np.rint(marker["center_px"]).astype(int))
        status = str(marker.get("status", "UNKNOWN"))
        color = status_colors.get(status, status_colors["UNKNOWN"])
        cv2.polylines(canvas, [corners], True, (255, 220, 0), 2, cv2.LINE_AA)
        cv2.circle(canvas, center, 6, (0, 0, 255), -1, cv2.LINE_AA)
        estimate = "~" if marker.get("geometry_source") != "aruco_detected" else ""
        label = f"P{marker['pocket_id']}{estimate}"
        text_size, _baseline = cv2.getTextSize(label, cv2.FONT_HERSHEY_SIMPLEX, 0.42, 1)
        label_origin = (center[0] - text_size[0] // 2, center[1] - 11)
        cv2.putText(
            canvas,
            label,
            label_origin,
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            color,
            2,
            cv2.LINE_AA,
        )

    # A compact legend keeps all six coordinate readouts away from the tray
    # itself, where adjacent marker labels previously overlapped.
    panel_left = max(0, canvas.shape[1] - 215)
    panel = canvas[:, panel_left:].copy()
    shade = np.zeros_like(panel)
    shade[:] = (18, 27, 34)
    cv2.addWeighted(shade, 0.84, panel, 0.16, 0.0, panel)
    canvas[:, panel_left:] = panel
    cv2.putText(canvas, "ARUCO 4X4_100", (panel_left + 10, 24), cv2.FONT_HERSHEY_SIMPLEX, 0.48, (40, 240, 240), 1, cv2.LINE_AA)
    cv2.putText(canvas, "ID / pocket / status", (panel_left + 10, 44), cv2.FONT_HERSHEY_SIMPLEX, 0.36, (210, 220, 225), 1, cv2.LINE_AA)
    marker_by_id = {int(marker["marker_id"]): marker for marker in markers}
    row_y = 72
    for marker_id in expected_ids:
        marker = marker_by_id.get(int(marker_id))
        if marker is None:
            cv2.putText(canvas, f"ID{marker_id}   P{marker_id}   MISSING", (panel_left + 10, row_y), cv2.FONT_HERSHEY_SIMPLEX, 0.34, (0, 165, 255), 1, cv2.LINE_AA)
            row_y += 58
            continue
        color = status_colors.get(str(marker.get("status", "UNKNOWN")), status_colors["UNKNOWN"])
        cv2.putText(canvas, f"ID{marker_id}   P{marker['pocket_id']}   {marker['status']}", (panel_left + 10, row_y), cv2.FONT_HERSHEY_SIMPLEX, 0.35, color, 1, cv2.LINE_AA)
        target = marker.get("target_base_m")
        if not isinstance(target, (list, tuple)) or len(target) != 3:
            cv2.putText(canvas, "position unavailable", (panel_left + 10, row_y + 24), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (190, 205, 210), 1, cv2.LINE_AA)
            row_y += 58
            continue
        x, y, z = target
        cv2.putText(canvas, f"x {x:+.3f}   y {y:+.3f}", (panel_left + 10, row_y + 17), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (245, 245, 245), 1, cv2.LINE_AA)
        cv2.putText(canvas, f"z {z:+.3f} m", (panel_left + 10, row_y + 33), cv2.FONT_HERSHEY_SIMPLEX, 0.32, (245, 245, 245), 1, cv2.LINE_AA)
        row_y += 58
    if rejected_ids:
        cv2.putText(
            canvas,
            "Rejected duplicate IDs: " + ",".join(map(str, rejected_ids)),
            (12, canvas.shape[0] - 12),
            cv2.FONT_HERSHEY_SIMPLEX,
            0.42,
            (0, 0, 255),
            1,
            cv2.LINE_AA,
        )
    cv2.putText(
        canvas,
        "Red dot = marker center; ~ = inferred",
        (12, 24),
        cv2.FONT_HERSHEY_SIMPLEX,
        0.48,
        (40, 240, 240),
        1,
        cv2.LINE_AA,
    )
    return canvas


def analyze_aruco_tray_snapshot(
    snapshot: dict[str, Any],
    aruco_config: dict[str, Any],
    handeye: dict[str, Any],
) -> tuple[dict[str, Any], np.ndarray]:
    """Localize tray pockets from configured ArUco markers in one RGB-D frame.

    The configured marker center offset defaults to zero.  This is an explicit
    calibration assumption: each printed marker center is treated as its
    pocket's placement center until a measured per-marker offset is supplied.
    """
    if snapshot.get("color") is None or snapshot.get("depth") is None:
        raise VisionError("ARUCO_SNAPSHOT_INVALID", "快照缺少 RGB 或深度图像")
    if not hasattr(cv2, "aruco"):
        raise VisionError(
            "ARUCO_UNAVAILABLE",
            "当前 OpenCV 未包含 aruco 模块，请安装 opencv-contrib-python",
        )
    expected_camera = str(aruco_config.get("camera", "pick"))
    if str(snapshot.get("camera")) != expected_camera:
        raise VisionError(
            "ARUCO_CAMERA_INVALID",
            f"ArUco 托盘定位只允许使用 {expected_camera} 相机",
            {"snapshot_camera": snapshot.get("camera")},
        )
    dictionary_name = str(aruco_config.get("dictionary", "DICT_4X4_100"))
    dictionary_id = getattr(cv2.aruco, dictionary_name, None)
    if dictionary_id is None:
        raise VisionError(
            "ARUCO_DICTIONARY_INVALID",
            f"OpenCV 不支持字典 {dictionary_name}",
        )
    marker_length_m = float(aruco_config.get("marker_length_mm", 30.0)) / 1000.0
    if not 0.0 < marker_length_m < 1.0:
        raise VisionError("ARUCO_SIZE_INVALID", "ArUco 标记边长配置无效")

    expected_ids = [int(value) for value in aruco_config.get("expected_ids", range(1, 7))]
    if len(expected_ids) != 6 or len(set(expected_ids)) != 6:
        raise VisionError("ARUCO_IDS_INVALID", "托盘必须配置 6 个不重复的 ArUco ID")
    raw_map = aruco_config.get("id_to_pocket") or {}
    id_to_pocket = {
        marker_id: int(raw_map.get(str(marker_id), raw_map.get(marker_id, marker_id)))
        for marker_id in expected_ids
    }
    if sorted(id_to_pocket.values()) != [1, 2, 3, 4, 5, 6]:
        raise VisionError("ARUCO_POCKET_MAP_INVALID", "ArUco ID 必须唯一映射到 P1–P6")

    image = np.asarray(snapshot["color"])
    depth = np.asarray(snapshot["depth"])
    if depth.ndim != 2 or depth.shape != image.shape[:2]:
        raise VisionError(
            "ARUCO_DEPTH_ALIGNMENT_INVALID",
            "RGB 与深度图尺寸不一致，无法用同一像素获取穴位深度",
            {"color_shape": list(image.shape[:2]), "depth_shape": list(depth.shape[:2])},
        )
    intrinsics = snapshot.get("intrinsics") or {}
    if not all(key in intrinsics for key in ("fx", "fy", "ppx", "ppy")):
        raise VisionError("ARUCO_INTRINSICS_INVALID", "快照缺少相机内参")
    camera_matrix = _camera_matrix(intrinsics)
    distortion = _distortion(intrinsics)
    gray = cv2.cvtColor(image, cv2.COLOR_BGR2GRAY)
    dictionary = cv2.aruco.getPredefinedDictionary(dictionary_id)
    parameters = cv2.aruco.DetectorParameters()
    parameters.cornerRefinementMethod = cv2.aruco.CORNER_REFINE_SUBPIX
    detector = cv2.aruco.ArucoDetector(dictionary, parameters)
    detected_corners, detected_ids, _rejected = detector.detectMarkers(gray)

    base_T_tcp = pose_to_matrix(snapshot["robot_pose"])
    tcp_T_camera = handeye_for_serial(handeye, str(snapshot.get("serial")))
    base_T_camera = base_T_tcp @ tcp_T_camera
    rotation_base_camera = base_T_camera[:3, :3]
    translation_base_camera = base_T_camera[:3, 3]
    expected_set = set(expected_ids)
    candidates: list[tuple[float, dict[str, Any]]] = []
    if detected_ids is not None:
        for corners, raw_id in zip(detected_corners, detected_ids.reshape(-1)):
            marker_id = int(raw_id)
            if marker_id not in expected_set:
                continue
            points_px = np.asarray(corners, dtype=np.float64).reshape(4, 2)
            side_lengths = np.linalg.norm(
                np.roll(points_px, -1, axis=0) - points_px, axis=1
            )
            if float(np.min(side_lengths)) < float(aruco_config.get("minimum_side_px", 10.0)):
                continue
            rvec, tvec, reprojection_error_px = _estimate_marker_pose(
                points_px, marker_length_m, camera_matrix, distortion
            )
            if reprojection_error_px > float(aruco_config.get("maximum_reprojection_error_px", 4.0)):
                continue
            center_px = points_px.mean(axis=0)
            center_depth_m, depth_sample_count = _depth_center(
                depth,
                center_px,
                float(snapshot.get("depth_scale_m", 0.001)),
                int(aruco_config.get("center_depth_window_px", 5)),
            )
            if center_depth_m is not None:
                center_camera_m = deproject_pixels(
                    center_px.reshape(1, 2),
                    np.asarray([center_depth_m]),
                    intrinsics,
                )[0]
                coordinate_source = "aligned_depth_median"
            else:
                center_camera_m = tvec
                coordinate_source = "aruco_pnp_fallback"

            rotation_camera_marker = _rotation_matrix(rvec)
            marker_offset_map = aruco_config.get("target_offsets_mm") or {}
            offset_mm = marker_offset_map.get(str(marker_id), marker_offset_map.get(marker_id))
            if offset_mm is None:
                offset_mm = aruco_config.get("default_target_offset_mm", [0.0, 0.0, 0.0])
            offset_camera_m = rotation_camera_marker @ (
                np.asarray(offset_mm, dtype=np.float64).reshape(3) / 1000.0
            )
            target_base_m = (
                rotation_base_camera @ (center_camera_m + offset_camera_m)
                + translation_base_camera
            )
            rotation_base_marker = rotation_base_camera @ rotation_camera_marker
            marker_yaw_base = math.atan2(
                float(rotation_base_marker[1, 0]),
                float(rotation_base_marker[0, 0]),
            )
            place_yaw = _normalize_angle(
                marker_yaw_base + float(aruco_config.get("place_yaw_offset_rad", 0.0))
            )
            pnp_base_m = (
                rotation_base_camera @ tvec + translation_base_camera
            )
            candidate = {
                "marker_id": marker_id,
                "pocket_id": id_to_pocket[marker_id],
                "id": id_to_pocket[marker_id],
                "status": "UNKNOWN",
                "corners_px": points_px.tolist(),
                "center_px": center_px.tolist(),
                "target_base_m": target_base_m.tolist(),
                "marker_pose_base": {
                    # Translation comes from aligned depth; PnP supplies the
                    # in-plane orientation. PnP translation is preserved only
                    # as a diagnostic because printed quiet-zone dimensions
                    # can differ from the detected black-square edge.
                    "x": float(target_base_m[0]),
                    "y": float(target_base_m[1]),
                    "z": float(target_base_m[2]),
                    "yaw": float(marker_yaw_base),
                },
                "center_base_top_m": target_base_m.tolist(),
                "place_pose_base": {
                    "x": float(target_base_m[0]),
                    "y": float(target_base_m[1]),
                    "z": float(target_base_m[2]),
                    "rz": float(place_yaw),
                },
                "place_rz": float(place_yaw),
                "coordinate_source": coordinate_source,
                "geometry_source": "aruco_detected",
                "diagnostics": {
                    "marker_length_mm": marker_length_m * 1000.0,
                    "minimum_side_px": float(np.min(side_lengths)),
                    "reprojection_error_px": reprojection_error_px,
                    "center_depth_m": center_depth_m,
                    "depth_sample_count": depth_sample_count,
                    "pnp_translation_base_m": pnp_base_m.tolist(),
                    "pnp_depth_translation_difference_mm": float(
                        np.linalg.norm(target_base_m - pnp_base_m) * 1000.0
                    ),
                    "target_offset_mm": np.asarray(offset_mm, dtype=float).tolist(),
                    "target_is_marker_center_assumption": not bool(
                        np.any(np.asarray(offset_mm, dtype=float))
                    ),
                },
                "_center_camera_m": center_camera_m.tolist(),
                "_rotation_camera_marker": rotation_camera_marker.tolist(),
            }
            candidates.append((float(np.prod(side_lengths)), candidate))

    # When a code appears more than once, retain the largest, best-resolved
    # instance and report the ID as duplicated for visual review.
    by_id: dict[int, tuple[float, dict[str, Any]]] = {}
    duplicates: list[int] = []
    for area, candidate in candidates:
        marker_id = int(candidate["marker_id"])
        if marker_id in by_id:
            duplicates.append(marker_id)
        if marker_id not in by_id or area > by_id[marker_id][0]:
            by_id[marker_id] = (area, candidate)
    markers = [by_id[marker_id][1] for marker_id in sorted(by_id)]
    found_ids = sorted(int(marker["marker_id"]) for marker in markers)
    detected_id_set = set(found_ids)
    cached_geometry_used = False
    grid_diagnostics: dict[str, Any] = {"available": False}

    if markers:
        inferred, grid_diagnostics = _infer_grid_geometry(
            markers,
            expected_ids,
            id_to_pocket,
            base_T_camera,
            camera_matrix,
            distortion,
            marker_length_m,
            aruco_config,
        )
        markers.extend(inferred)
    else:
        # If every tag is hidden, reuse the last verified geometry only at the
        # same robot photo pose. Presence-based occupancy still marks missing
        # IDs as OCCUPIED; cached geometry is used only for their coordinates.
        cache_key = str(snapshot.get("serial") or expected_camera)
        with _GRID_CACHE_LOCK:
            cache = copy.deepcopy(_GRID_CACHE.get(cache_key))
        if cache and _cache_pose_matches(cache, snapshot.get("robot_pose") or {}):
            markers = copy.deepcopy(cache.get("markers") or [])
            for marker in markers:
                marker["geometry_source"] = "aruco_cached_grid"
                center_camera = np.asarray(marker["_center_camera_m"], dtype=np.float64)
                center_base = (
                    base_T_camera[:3, :3] @ center_camera + base_T_camera[:3, 3]
                )
                marker["target_base_m"] = center_base.tolist()
                marker["center_base_top_m"] = center_base.tolist()
                marker["marker_pose_base"].update(
                    {"x": float(center_base[0]), "y": float(center_base[1]), "z": float(center_base[2])}
                )
                marker["place_pose_base"].update(
                    {"x": float(center_base[0]), "y": float(center_base[1]), "z": float(center_base[2])}
                )
            cached_geometry_used = bool(markers)
            if cached_geometry_used:
                grid_diagnostics = {
                    "available": True,
                    "method": "cached_last_verified_grid",
                    "anchor_count": 0,
                }

    for marker in markers:
        marker_id = int(marker["marker_id"])
        visible = marker_id in detected_id_set
        marker["status"] = "EMPTY" if visible else "OCCUPIED"
        marker["metrics"] = {
            "method": "aruco_marker_presence",
            "detected_in_current_frame": visible,
            "reason": (
                "当前帧识别到该穴位的 ArUco ID，按空穴处理"
                if visible
                else "当前帧未识别到该穴位的 ArUco ID，按占用处理"
            ),
        }

    # Retain a fresh, well-supported grid for the case where placed objects
    # cover every tag. At least three visible IDs are required so tray pose and
    # grid pitch are observed in the current frame rather than guessed.
    if markers and len(found_ids) >= 3 and grid_diagnostics.get("available"):
        positions_by_id = {
            int(marker["marker_id"]): marker
            for marker in markers
            if marker.get("_center_camera_m") is not None
            and marker.get("_rotation_camera_marker") is not None
        }
        if all(marker_id in positions_by_id for marker_id in expected_ids):
            cache_key = str(snapshot.get("serial") or expected_camera)
            with _GRID_CACHE_LOCK:
                _GRID_CACHE[cache_key] = {
                    "robot_pose": dict(snapshot.get("robot_pose") or {}),
                    "markers": copy.deepcopy(list(positions_by_id.values())),
                }

    missing_ids = sorted(expected_set - set(found_ids))
    represented_ids = {int(marker["marker_id"]) for marker in markers}
    for missing_id in sorted(expected_set - represented_ids):
        markers.append(
            {
                "marker_id": missing_id,
                "pocket_id": id_to_pocket[missing_id],
                "id": id_to_pocket[missing_id],
                "status": "OCCUPIED",
                "center_px": None,
                "corners_px": None,
                "center_base_top_m": None,
                "target_base_m": None,
                "place_pose_base": None,
                "coordinate_source": "unavailable",
                "geometry_source": "unavailable",
                "metrics": {
                    "method": "aruco_marker_presence",
                    "detected_in_current_frame": False,
                    "reason": "当前帧未识别到该穴位的 ArUco ID，按占用处理",
                },
            }
        )
    markers.sort(key=lambda item: int(item["pocket_id"]))
    yaw_values = [
        float(marker["marker_pose_base"]["yaw"])
        for marker in markers
        if marker.get("marker_pose_base")
    ]
    mean_yaw = None
    if yaw_values:
        mean_yaw = float(math.atan2(np.mean(np.sin(yaw_values)), np.mean(np.cos(yaw_values))))
    empty_ids = [int(marker["pocket_id"]) for marker in markers if marker["status"] == "EMPTY"]
    occupied_ids = [int(marker["pocket_id"]) for marker in markers if marker["status"] == "OCCUPIED"]
    unknown_ids = [int(marker["pocket_id"]) for marker in markers if marker["status"] == "UNKNOWN"]
    result = {
        "success": len(markers) == len(expected_ids),
        "method": "aruco_4x4_100_presence_grid",
        "dictionary": dictionary_name,
        "marker_length_mm": marker_length_m * 1000.0,
        "expected_marker_ids": expected_ids,
        "detected_marker_ids": found_ids,
        "missing_marker_ids": missing_ids,
        "duplicate_marker_ids": sorted(set(duplicates)),
        "all_markers_detected": not missing_ids,
        "positions_complete": all(
            marker.get("target_base_m") is not None for marker in markers
        ),
        "occupancy_complete": not unknown_ids,
        "tray_yaw_base_rad": mean_yaw,
        "tray": {"pose_base": {"yaw": mean_yaw}},
        "empty_pocket_ids": empty_ids,
        "occupied_pocket_ids": occupied_ids,
        "unknown_pocket_ids": unknown_ids,
        "selected_empty_pocket_id": empty_ids[0] if empty_ids else None,
        "occupancy_source": "aruco_marker_presence",
        "grid_geometry": grid_diagnostics,
        "cached_geometry_used": cached_geometry_used,
        "placement_integration": "aruco_grid_coordinates",
        "target_center_assumption": "marker center equals pocket placement center unless target_offsets_mm is configured",
        "pockets": markers,
    }
    overlay = _draw_overlay(
        image,
        markers,
        sorted(set(duplicates)),
        expected_ids,
    )
    return result, overlay
