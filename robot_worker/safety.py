"""Local safety gates shared by both arm adapters."""

from __future__ import annotations

import math
from typing import Any


def validate_pose(pose: dict[str, Any], limits: dict[str, Any] | None = None) -> None:
    """Validate pose shape only; reachability belongs to the robot SDK/teach data."""
    required = ("x", "y", "z", "rx", "ry", "rz")
    missing = [key for key in required if key not in pose]
    if missing:
        raise ValueError(f"位姿缺少字段: {missing}")
    for key in required:
        value = float(pose[key])
        if not math.isfinite(value):
            raise ValueError(f"位姿 {key}={value} 不是有效数值")
