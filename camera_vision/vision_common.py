"""Shared RGB-D, pose, and hand-eye helpers used by ArUco and grasp vision."""

from __future__ import annotations

import json
import math
from pathlib import Path
from typing import Any

import numpy as np


HERE = Path(__file__).resolve().parent


class VisionError(RuntimeError):
    def __init__(self, code: str, message: str, details: dict[str, Any] | None = None):
        super().__init__(message)
        self.code = code
        self.details = details or {}


def read_json(path: Path) -> dict[str, Any]:
    return json.loads(path.read_text(encoding="utf-8"))


def resolve_path(value: str | Path) -> Path:
    path = Path(value)
    return path if path.is_absolute() else (HERE / path).resolve()


def pose_to_matrix(pose: dict[str, Any]) -> np.ndarray:
    """Convert a Lebai ZYX Euler pose (metres/radians) to base_T_tcp."""
    required = ("x", "y", "z", "rx", "ry", "rz")
    missing = [name for name in required if name not in pose]
    if missing:
        raise VisionError("ROBOT_POSE_INVALID", f"robot_pose 缺少字段: {missing}")
    rx, ry, rz = (float(pose[name]) for name in ("rx", "ry", "rz"))
    cx, sx = math.cos(rx), math.sin(rx)
    cy, sy = math.cos(ry), math.sin(ry)
    cz, sz = math.cos(rz), math.sin(rz)
    transform = np.eye(4, dtype=np.float64)
    transform[:3, :3] = [
        [cz * cy, cz * sy * sx - sz * cx, cz * sy * cx + sz * sx],
        [sz * cy, sz * sy * sx + cz * cx, sz * sy * cx - cz * sx],
        [-sy, cy * sx, cy * cx],
    ]
    transform[:3, 3] = [float(pose[name]) for name in ("x", "y", "z")]
    return transform


def handeye_for_serial(handeye: dict[str, Any], serial: str) -> np.ndarray:
    for arm in handeye.get("arms", {}).values():
        if str(arm.get("camera_serial")) == str(serial):
            matrix = np.asarray(arm.get("tcp_T_camera"), dtype=np.float64)
            if matrix.shape == (4, 4):
                return matrix
    raise VisionError(
        "HANDEYE_NOT_FOUND",
        f"最新手眼标定中没有相机 {serial}",
        {"camera_serial": serial},
    )


def deproject_pixels(
    pixels_uv: np.ndarray,
    depths_m: np.ndarray,
    intrinsics: dict[str, Any],
) -> np.ndarray:
    pixels = np.asarray(pixels_uv, dtype=np.float64).reshape(-1, 2)
    depth = np.asarray(depths_m, dtype=np.float64).reshape(-1)
    fx, fy = float(intrinsics["fx"]), float(intrinsics["fy"])
    ppx, ppy = float(intrinsics["ppx"]), float(intrinsics["ppy"])
    x = (pixels[:, 0] - ppx) * depth / fx
    y = (pixels[:, 1] - ppy) * depth / fy
    return np.column_stack((x, y, depth))


def transform_point(transform: np.ndarray, point: np.ndarray) -> np.ndarray:
    """Apply a parent_T_child transform as R @ point + t."""
    matrix = np.asarray(transform, dtype=np.float64)
    if matrix.shape != (4, 4):
        raise VisionError(
            "TRANSFORM_INVALID", f"变换矩阵必须是 4x4，实际为 {matrix.shape}"
        )
    vector = np.asarray(point, dtype=np.float64).reshape(-1)
    if vector.size != 3:
        raise VisionError("POINT_INVALID", "三维点必须包含 x/y/z 三个分量")
    return matrix[:3, :3] @ vector + matrix[:3, 3]
