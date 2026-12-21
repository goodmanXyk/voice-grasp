"""HTTP client for camera snapshots and tray recognition."""

from __future__ import annotations

import uuid
from typing import Any

try:
    import requests
except ImportError:  # simulation/tests can run without HTTP dependencies
    requests = None  # type: ignore[assignment]


def _requests():
    if requests is None:
        raise RuntimeError("相机 HTTP 客户端需要 requests；请在 Worker 环境安装 requests")
    return requests


def camera_url(config: dict[str, Any], path: str) -> str:
    return str(config.get("base_url", "http://192.168.10.243:8000")).rstrip("/") + path


def camera_health(config: dict[str, Any]) -> dict[str, Any]:
    response = _requests().get(camera_url(config, "/health"), timeout=float(config.get("timeout_s", 5)))
    if response.status_code >= 500:
        raise RuntimeError(f"相机服务不健康: HTTP {response.status_code}")
    response.raise_for_status()
    return response.json()


def create_snapshot(
    config: dict[str, Any], camera: str, robot_pose: dict[str, float], purpose: str,
    request_id: str | None = None,
) -> dict[str, Any]:
    required = ("x", "y", "z", "rx", "ry", "rz")
    if any(name not in robot_pose for name in required):
        raise ValueError("拍照位姿必须包含 x/y/z/rx/ry/rz")
    response = _requests().post(
        camera_url(config, f"/api/cameras/{camera}/snapshots"),
        json={"request_id": request_id or str(uuid.uuid4()), "purpose": purpose, "robot_pose": robot_pose},
        timeout=float(config.get("timeout_s", 10)),
    )
    response.raise_for_status()
    return response.json()


def analyze_aruco_tray(config: dict[str, Any], snapshot_id: str) -> dict[str, Any]:
    """Use the configured ArUco tray IDs for pocket location and occupancy."""
    response = _requests().post(
        camera_url(config, "/api/vision/aruco_tray"),
        json={"snapshot_id": snapshot_id},
        timeout=float(config.get("timeout_s", 20)),
    )
    if response.status_code >= 400:
        try:
            detail = response.json().get("error", {}).get("message")
        except Exception:
            detail = None
        if detail:
            raise RuntimeError(f"ArUco 托盘识别失败: {detail}")
    response.raise_for_status()
    payload = response.json()
    if payload.get("success") is not True:
        raise RuntimeError(
            payload.get("error", {}).get("message", "ArUco 托盘识别失败")
        )
    if not payload.get("positions_complete"):
        empty_ids = [int(value) for value in (payload.get("empty_pocket_ids") or [])]
        occupied_ids = [int(value) for value in (payload.get("occupied_pocket_ids") or [])]
        unknown_ids = [int(value) for value in (payload.get("unknown_pocket_ids") or [])]
        all_occupied = (
            len(payload.get("pockets") or []) == 6
            and not empty_ids
            and sorted(occupied_ids) == [1, 2, 3, 4, 5, 6]
            and not unknown_ids
        )
        if not all_occupied:
            raise RuntimeError("ArUco 托盘识别未能定位全部六个穴位")
    return payload
