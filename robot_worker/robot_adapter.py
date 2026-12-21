"""Safe arm adapter.

Simulation is the default. Real Lebai SDK access is opt-in through both
``allow_motion`` and ``simulate=False``; importing this module never connects
to a robot or sends a command.
"""

from __future__ import annotations

import logging
import math
import threading
import time
from typing import Any

try:
    from .safety import validate_pose
except ImportError:  # direct robot_adapter.py / worker.py execution
    from safety import validate_pose

LOG = logging.getLogger(__name__)


def make_arm(
    name: str,
    ip: str,
    *,
    simulate: bool = True,
    allow_motion: bool = False,
    motion: dict[str, Any] | None = None,
) -> dict[str, Any]:
    return {
        "name": name,
        "ip": ip,
        "simulate": bool(simulate),
        "allow_motion": bool(allow_motion),
        "motion": dict(motion or {}),
        "robot": None,
        "connected": False,
        # Published by the grasp-transport monitor for diagnostics.  These
        # values never drive motion by themselves; the worker still applies
        # the configured consecutive-sample rule before declaring a loss.
        "gripper_monitor_active": False,
        "gripper_monitor_amplitude": None,
        "gripper_monitor_amplitude_at": None,
    }


def connect_arm(arm: dict[str, Any]) -> bool:
    if arm["simulate"]:
        arm["connected"] = True
        return True
    if not arm["allow_motion"]:
        raise RuntimeError("真实机械臂动作未授权：同时设置 simulate=false 和 allow_motion=true")
    import lebai_sdk  # lazy import; unavailable in simulation environments
    lebai_sdk.init()
    arm["robot"] = lebai_sdk.connect(arm["ip"], False)
    data = arm["robot"].get_kin_data()
    if not isinstance(data, dict) or not isinstance(data.get("actual_tcp_pose"), dict):
        raise RuntimeError("机械臂状态读取失败，禁止启动")
    # Re-enter the controller system before reading the final safety reason.
    # After a recoverable collision the SDK can report ``COLLISION`` until
    # start_sys() reinitialises the servo state; checking the reason first
    # made the worker remain in WAITING_ARM forever even after the physical
    # stop had been released.
    arm["robot"].start_sys()
    estop = getattr(arm["robot"], "get_estop_reason", lambda: "NONE")()
    if str(estop).upper() not in ("NONE", "NORMAL", "NO_ERROR", "0"):
        raise RuntimeError(f"机械臂急停/碰撞状态未清除: {estop}")
    arm["connected"] = True
    return True


def _resolve_blend_radius(arm: dict[str, Any], blend_radius_m: float | None) -> float:
    """Blend radius in metres.

    Single moves default to 0 (the previous behaviour); ``move_path`` receives
    the configured ``motion.blend_radius_m`` explicitly from the Worker.
    """
    if blend_radius_m is None:
        blend_radius_m = 0.0
    return min(max(float(blend_radius_m or 0.0), 0.0), 1.0)


def _wait_for_motion(
    arm: dict[str, Any],
    robot: Any,
    move_id: Any,
    motion: dict[str, Any],
    timeout_s: float,
) -> None:
    """Wait for one move while watching the e-stop and the motion timeout."""
    completed = threading.Event()
    failure: list[Exception] = []

    def wait_motion() -> None:
        try:
            robot.wait_move(move_id)
        except Exception as exc:  # pragma: no cover - hardware path
            failure.append(exc)
        finally:
            completed.set()

    thread = threading.Thread(target=wait_motion, daemon=True)
    thread.start()
    deadline = time.monotonic() + float(motion.get("motion_timeout_s", timeout_s))
    while not completed.wait(0.1):
        estop = getattr(robot, "get_estop_reason", lambda: "NONE")()
        if str(estop).upper() not in ("NONE", "NORMAL", "NO_ERROR", "0"):
            getattr(robot, "stop_move", lambda: None)()
            raise RuntimeError(f"运动中急停/碰撞/限位: {estop}")
        if time.monotonic() >= deadline:
            getattr(robot, "stop_move", lambda: None)()
            raise TimeoutError(f"机械臂 {arm['name']} 运动超时，已停止运动")
    if failure:
        raise RuntimeError(f"机械臂运动失败: {failure[0]}")


def _verify_final_pose(
    arm: dict[str, Any],
    robot: Any,
    pose: dict[str, Any],
    motion: dict[str, Any],
    *,
    verify_position: bool,
    position_tolerance_m: float | None,
) -> None:
    actual = robot.get_kin_data().get("actual_tcp_pose")
    if not isinstance(actual, dict):
        raise RuntimeError("运动完成后无法读取 TCP 位姿")
    position_error = math.sqrt(
        sum((float(actual[key]) - float(pose[key])) ** 2 for key in ("x", "y", "z"))
    )
    tolerance = (
        float(position_tolerance_m)
        if position_tolerance_m is not None
        else float(motion.get("position_tolerance_m", 0.006))
    )
    if verify_position and position_error > tolerance:
        raise RuntimeError(
            f"运动结束但 TCP 位置误差 {position_error * 1000:.1f}mm 过大"
        )
    if not verify_position and position_error > tolerance:
        LOG.warning(
            "运动完成但跳过 TCP 末端位置校验，误差 %.1fmm；由后续视觉复核确认结果",
            position_error * 1000.0,
        )


def move_to_pose(
    arm: dict[str, Any],
    pose: dict[str, Any],
    *,
    timeout_s: float = 30.0,
    verify_position: bool = True,
    position_tolerance_m: float | None = None,
    blend_radius_m: float | None = None,
) -> str:
    validate_pose(pose)
    if not arm.get("connected"):
        raise RuntimeError(f"机械臂 {arm['name']} 未连接")
    action_id = f"{arm['name']}-move-{time.time_ns()}"
    if arm["simulate"]:
        LOG.info("SIM move %s: %s", action_id, pose)
        return action_id
    robot = arm["robot"]
    estop = getattr(robot, "get_estop_reason", lambda: "NONE")()
    if str(estop).upper() not in ("NONE", "NORMAL", "NO_ERROR", "0"):
        raise RuntimeError(f"机械臂急停/碰撞状态未清除: {estop}")
    motion = arm.get("motion", {})
    acceleration = float(motion.get("linear_acceleration_m_s2", 0.03))
    speed = float(motion.get("linear_speed_m_s", 0.02))
    blend = _resolve_blend_radius(arm, blend_radius_m)
    LOG.info(
        "REAL movel pose=%s acceleration=%s speed=%s blend=%s",
        pose, acceleration, speed, blend,
    )
    try:
        move_id = robot.movel(pose, acceleration, speed, 0, blend)
    except Exception as exc:
        raise RuntimeError(f"机械臂规划失败 pose={pose}: {exc}") from exc
    _wait_for_motion(arm, robot, move_id, motion, timeout_s)
    _verify_final_pose(
        arm, robot, pose, motion,
        verify_position=verify_position,
        position_tolerance_m=position_tolerance_m,
    )
    return action_id


def move_path(
    arm: dict[str, Any],
    poses: list[dict[str, Any]],
    *,
    timeout_s: float = 30.0,
    verify_position: bool = True,
    position_tolerance_m: float | None = None,
    blend_radius_m: float | None = None,
) -> str:
    """Queue consecutive cartesian moves and blend the corners.

    Only commands sent back-to-back actually blend: each intermediate move
    carries ``blend_radius_m`` (the SDK's ``r``), while the final move uses
    radius 0 so it stops exactly on the target pose.  The final move is the
    only one waited on and position-verified.
    """
    poses = [dict(pose) for pose in poses]
    if not poses:
        raise ValueError("move_path 需要至少一个位姿")
    for pose in poses:
        validate_pose(pose)
    if not arm.get("connected"):
        raise RuntimeError(f"机械臂 {arm['name']} 未连接")
    action_id = f"{arm['name']}-path-{time.time_ns()}"
    if arm["simulate"]:
        for pose in poses:
            LOG.info("SIM path %s: %s", action_id, pose)
        return action_id
    robot = arm["robot"]
    estop = getattr(robot, "get_estop_reason", lambda: "NONE")()
    if str(estop).upper() not in ("NONE", "NORMAL", "NO_ERROR", "0"):
        raise RuntimeError(f"机械臂急停/碰撞状态未清除: {estop}")
    motion = arm.get("motion", {})
    acceleration = float(motion.get("linear_acceleration_m_s2", 0.03))
    speed = float(motion.get("linear_speed_m_s", 0.02))
    blend = _resolve_blend_radius(arm, blend_radius_m)
    LOG.info(
        "REAL move_path poses=%s acceleration=%s speed=%s blend=%s",
        poses, acceleration, speed, blend,
    )
    move_id = None
    try:
        for index, pose in enumerate(poses):
            radius = blend if index < len(poses) - 1 else 0.0
            move_id = robot.movel(pose, acceleration, speed, 0, radius)
    except Exception as exc:
        raise RuntimeError(f"机械臂路径规划失败 poses={poses}: {exc}") from exc
    _wait_for_motion(arm, robot, move_id, motion, timeout_s)
    _verify_final_pose(
        arm, robot, poses[-1], motion,
        verify_position=verify_position,
        position_tolerance_m=position_tolerance_m,
    )
    return action_id


def set_gripper(arm: dict[str, Any], *, position: int, force: int = 50) -> str:
    if not arm.get("connected"):
        raise RuntimeError(f"机械臂 {arm['name']} 未连接")
    action_id = f"{arm['name']}-gripper-{time.time_ns()}"
    if arm["simulate"]:
        LOG.info("SIM gripper %s position=%s force=%s", action_id, position, force)
        return action_id
    # Keep the commanded amplitude in the worker log.  This makes it
    # possible to distinguish a missed grasp from a command that arrived
    # while the fingers were still settling on the real controller.
    LOG.info("REAL gripper position=%s force=%s", position, force)
    arm["robot"].set_claw(force, position)
    return action_id


def gripper_amplitude(arm: dict[str, Any]) -> float:
    if arm["simulate"]:
        return 50.0
    status = arm["robot"].get_claw()
    if not isinstance(status, dict) or "amplitude" not in status:
        raise RuntimeError(f"夹爪状态读取异常: {status!r}")
    return float(status["amplitude"])


def read_arm_status(arm: dict[str, Any]) -> dict[str, Any]:
    if arm["simulate"]:
        return {
            "simulated": True,
            "robot_state": "IDLE",
            "estop_reason": "NONE",
            "actual_tcp_pose": None,
            "actual_joint_pose": None,
            "actual_joint_speed": None,
            "actual_joint_acc": None,
            "actual_joint_torque": None,
            "target_tcp_pose": None,
            "phy_data": None,
            "claw": {"amplitude": 100.0, "force": 30.0, "hold_on": False},
        }
    robot = arm["robot"]
    data = robot.get_kin_data()
    def safe(name: str) -> Any:
        try:
            fn = getattr(robot, name, None)
            return fn() if callable(fn) else None
        except Exception as exc:  # diagnostics must not take the worker down
            LOG.warning("读取机械臂 %s 失败: %s", name, exc)
            return None
    return {
        "actual_tcp_pose": data.get("actual_tcp_pose"),
        "actual_joint_pose": data.get("actual_joint_pose"),
        "actual_joint_speed": data.get("actual_joint_speed"),
        "actual_joint_acc": data.get("actual_joint_acc"),
        "actual_joint_torque": data.get("actual_joint_torque"),
        "target_tcp_pose": data.get("target_tcp_pose"),
        "robot_state": safe("get_robot_state"),
        "estop_reason": safe("get_estop_reason"),
        "claw": safe("get_claw"),
        "phy_data": safe("get_phy_data"),
    }
