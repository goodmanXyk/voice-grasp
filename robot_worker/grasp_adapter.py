"""Snapshot-based adapter for the grasp vision service (YOLOX or legacy)."""

from __future__ import annotations

from typing import Any

try:
    import requests
except ImportError:
    requests = None  # type: ignore[assignment]


def analyze_grasp(
    config: dict[str, Any], snapshot_id: str, *, cycle_index: int
) -> dict[str, Any]:
    """Return TARGET or NO_OBJECTS without moving the robot."""
    if config.get("simulate", True):
        total = int(config.get("simulated_object_count", 2))
        if cycle_index >= total:
            return {"status": "NO_OBJECTS", "snapshot_id": snapshot_id}
        return {
            "status": "TARGET",
            "snapshot_id": snapshot_id,
            "target_base": {"x": 0.15, "y": -0.30, "z": 0.12, "rz": -3.14},
            "confidence": 0.95,
        }
    if requests is None:
        raise RuntimeError("真实抓取视觉需要 requests")
    vision = config["grasp_vision"]
    response = requests.post(
        str(vision["base_url"]).rstrip("/") + "/api/vision/grasp",
        json={"snapshot_id": snapshot_id},
        timeout=float(vision.get("timeout_s", 60)),
    )
    response.raise_for_status()
    payload = response.json()
    if payload.get("status") not in ("TARGET", "NO_OBJECTS"):
        raise RuntimeError(payload.get("error", {}).get("message", "抓取视觉返回异常"))
    return payload

