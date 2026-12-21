"""10.88 single-arm sorting worker.

One claimed TMS task loops until grasp vision explicitly reports NO_OBJECTS:
pick snapshot -> YOLOX detection + colour-threshold mask -> grasp -> ArUco tray snapshot
-> select an empty pocket -> place -> visual verification -> next object.
"""

from __future__ import annotations

import argparse
import json
import logging
import math
from statistics import median
import threading
import time
import uuid
from pathlib import Path
from typing import Any

try:
    from .camera_client import analyze_aruco_tray, camera_health, create_snapshot
    from .grasp_adapter import analyze_grasp
    from .robot_adapter import connect_arm, gripper_amplitude, make_arm, move_path, move_to_pose, read_arm_status, set_gripper
    from .tms_client import resolve_device_id, tms_claim, tms_complete, tms_fail, tms_heartbeat, tms_login, tms_pending, tms_retry, tms_running, tms_start, tms_task, tms_update_node
except ImportError:  # direct script execution
    from camera_client import analyze_aruco_tray, camera_health, create_snapshot
    from grasp_adapter import analyze_grasp
    from robot_adapter import connect_arm, gripper_amplitude, make_arm, move_path, move_to_pose, read_arm_status, set_gripper
    from tms_client import resolve_device_id, tms_claim, tms_complete, tms_fail, tms_heartbeat, tms_login, tms_pending, tms_retry, tms_running, tms_start, tms_task, tms_update_node

LOG = logging.getLogger("single_arm_worker")

# The Lebai claw reports opening amplitude (0 = closed, 100 = fully open).
# Keep the most recent hardware sample in one process-wide value so the grasp
# workflow can make its decision from the same observation that the transport
# monitor is receiving.  Access is protected because the sampler runs in its
# own thread while the motion thread is waiting for the SDK move.
_LATEST_GRIPPER_AMPLITUDE: float | None = None
_LATEST_GRIPPER_AMPLITUDE_AT: float | None = None
_LATEST_GRIPPER_AMPLITUDE_LOCK = threading.Lock()


def _publish_gripper_amplitude(value: float) -> None:
    """Publish one validated claw sample for the active grasp workflow."""
    global _LATEST_GRIPPER_AMPLITUDE, _LATEST_GRIPPER_AMPLITUDE_AT
    with _LATEST_GRIPPER_AMPLITUDE_LOCK:
        _LATEST_GRIPPER_AMPLITUDE = float(value)
        _LATEST_GRIPPER_AMPLITUDE_AT = time.time()


def latest_gripper_amplitude() -> tuple[float | None, float | None]:
    """Return ``(amplitude, timestamp)`` from the latest monitor sample."""
    with _LATEST_GRIPPER_AMPLITUDE_LOCK:
        return _LATEST_GRIPPER_AMPLITUDE, _LATEST_GRIPPER_AMPLITUDE_AT


def _clear_gripper_amplitude() -> None:
    global _LATEST_GRIPPER_AMPLITUDE, _LATEST_GRIPPER_AMPLITUDE_AT
    with _LATEST_GRIPPER_AMPLITUDE_LOCK:
        _LATEST_GRIPPER_AMPLITUDE = None
        _LATEST_GRIPPER_AMPLITUDE_AT = None


class TaskCancelled(RuntimeError):
    """Raised when TMS/Agent has cancelled the active task."""


class GraspLost(RuntimeError):
    """Raised when the gripper returns toward closed-empty during transport."""


def load_config(path: str | Path) -> dict[str, Any]:
    config = json.loads(Path(path).read_text(encoding="utf-8"))
    config["simulate"] = bool(config.get("simulate", True))
    config["allow_motion"] = bool(config.get("allow_motion", False))
    config.setdefault("worker_id", "single-arm-worker-01")
    config.setdefault("max_cycles_per_task", 20)
    config.setdefault("max_task_retries", 2)
    config.setdefault("robot_recovery_interval_s", 5.0)
    config.setdefault("poll_interval_s", 2.0)
    config["tms"]["worker_id"] = config["worker_id"]
    return config


def initial_state(config: dict[str, Any]) -> dict[str, Any]:
    return {
        "worker_id": config["worker_id"], "status": "IDLE", "task_id": None,
        "last_task_id": None,
        "node": None, "cycle": 0, "grasped_count": 0, "placed_count": 0, "last_error": None,
        "last_heartbeat": None, "snapshot_id": None, "snapshot_purpose": None, "overlay_url": None,
        "vision_result": None, "last_tray_result": None,
        "last_tray_snapshot_id": None, "last_tray_snapshot_purpose": None,
        "last_tray_overlay_url": None,
        "started_at": time.time(),
        "capture_pose": None, "task_retry_counts": {},
        "recovery_count": 0, "placement_uncertain_count": 0,
        "unplaced_count": 0, "last_recovery": None,
        "tray_yaw": None, "place_rz": None, "last_place": None,
        "tray_space_waiting": False, "tray_space_release_requested": False,
        "tray_space_last_check": None,
        "cancel_requested": False, "cancel_reason": None,
        "carried_object": None,
        "next_robot_recovery_at": 0.0,
    }


def _check_cancel_requested(state: dict[str, Any]) -> None:
    """Stop the physical workflow at the next safe motion boundary."""
    if state.get("cancel_requested"):
        raise TaskCancelled(str(state.get("cancel_reason") or "TMS 任务已取消"))


def _sync_remote_cancel(
    config: dict[str, Any], state: dict[str, Any], task_id: str
) -> None:
    """Synchronize cancellation issued directly from the TMS UI.

    The worker's local status endpoint is not involved when an operator
    cancels a task in TMS.  A running task must therefore refresh the
    authoritative task status at every safe workflow boundary; otherwise it
    can continue into another capture/vision cycle after TMS has already
    marked it cancelled.  A transient read failure is deliberately ignored so
    a temporary TMS outage does not interrupt an in-progress robot motion.
    """
    _check_cancel_requested(state)
    if config.get("simulate"):
        return
    try:
        remote_status = str(
            tms_task(config["tms"], str(task_id)).get("status") or ""
        ).strip().lower()
    except Exception as exc:
        LOG.debug("task=%s 远端取消状态读取失败: %s", task_id, exc)
        return
    if remote_status in {"cancelled", "completed", "failed"}:
        state["cancel_requested"] = True
        state["cancel_reason"] = f"TMS 任务状态已变为 {remote_status}"
        _check_cancel_requested(state)


def first_pending_subtask(task: dict[str, Any], device_id: str) -> dict[str, Any] | None:
    subtasks = sorted(task.get("subtasks", []), key=lambda item: int(item.get("seq", 0)))
    pending = next((item for item in subtasks if item.get("status") == "pending"), None)
    if pending is None:
        return None
    assigned = pending.get("device_id") or task.get("device_id")
    return pending if str(assigned) == str(device_id) else None


def first_running_subtask(task: dict[str, Any], device_id: str) -> dict[str, Any] | None:
    """Find this device's active subtask when recovering after a restart."""
    subtasks = list(task.get("subtasks") or [])
    running = next((item for item in subtasks if item.get("status") == "running"), None)
    if running is None:
        return None
    assigned = running.get("device_id") or task.get("device_id")
    return running if str(assigned) == str(device_id) else None


def simulated_tray(occupied_ids: set[int]) -> dict[str, Any]:
    pockets = []
    for pocket_id in range(1, 7):
        status = "OCCUPIED" if pocket_id in occupied_ids else "EMPTY"
        pockets.append({
            "id": pocket_id, "status": status,
            "center_base_top_m": [0.42 + ((pocket_id - 1) % 3) * 0.07, -0.12 + ((pocket_id - 1) // 3) * 0.07, 0.30],
        })
    empty = [item["id"] for item in pockets if item["status"] == "EMPTY"]
    return {
        "success": True,
        "tray": {"pose_base": {"yaw": 0.0}},
        "pockets": pockets,
        "empty_pocket_ids": empty,
        "occupied_pocket_ids": [item["id"] for item in pockets if item["status"] == "OCCUPIED"],
        "unknown_pocket_ids": [],
        "selected_empty_pocket_id": empty[0] if empty else None,
    }


def _node(config: dict[str, Any], state: dict[str, Any], task_id: str, name: str, **details: Any) -> None:
    state["node"] = name
    if not config["simulate"]:
        tms_update_node(config["tms"], task_id, name, details=details)
    LOG.info("task=%s node=%s details=%s", task_id, name, details)


def _take_snapshot(config: dict[str, Any], pose: dict[str, float], purpose: str) -> dict[str, Any]:
    if config["simulate"]:
        return {"snapshot_id": "sim-" + purpose + "-" + uuid.uuid4().hex}
    return create_snapshot(config["camera"], "pick", pose, purpose, str(uuid.uuid4()))


def _actual_capture_pose(
    config: dict[str, Any], arm: dict[str, Any], commanded_pose: dict[str, float]
) -> dict[str, float]:
    """Read the TCP pose that actually produced the camera frame.

    The commanded pose is only a fallback.  Using the post-motion TCP pose in
    the RGB-D snapshot metadata prevents repeatability error from being
    mistaken for a hand-eye translation error.
    """
    if config["simulate"]:
        return dict(commanded_pose)
    try:
        required = ("x", "y", "z", "rx", "ry", "rz")
        sample_count = max(1, int(config.get("motion", {}).get("capture_pose_samples", 3)))
        interval_s = max(0.0, float(config.get("motion", {}).get("capture_pose_sample_interval_s", 0.03)))
        samples: list[dict[str, float]] = []
        for index in range(sample_count):
            status = read_arm_status(arm)
            actual = status.get("actual_tcp_pose")
            if isinstance(actual, dict) and all(key in actual for key in required):
                samples.append({key: float(actual[key]) for key in required})
            if index + 1 < sample_count and interval_s:
                time.sleep(interval_s)
        if samples:
            # Translational jitter directly becomes XY grasp error after the
            # hand-eye transform.  A short median sample is less sensitive to
            # one stale SDK reading while preserving the actual capture pose.
            pose = {key: float(median([item[key] for item in samples])) for key in ("x", "y", "z")}
            # Euler angles are close to one another after settling; average
            # them on the unit circle so a +/-pi wrap cannot create a bogus
            # orientation in snapshot metadata.
            for key in ("rx", "ry", "rz"):
                values = [item[key] for item in samples]
                pose[key] = float(math.atan2(sum(math.sin(value) for value in values), sum(math.cos(value) for value in values)))
            commanded_error_mm = math.sqrt(sum((pose[key] - float(commanded_pose[key])) ** 2 for key in ("x", "y", "z"))) * 1000.0
            if commanded_error_mm > 3.0:
                LOG.warning("拍照位实际 TCP 与命令位姿偏差 %.1fmm，快照使用实际位姿: %s", commanded_error_mm, pose)
            return pose
        LOG.warning("未读取到完整实际 TCP 位姿，快照回退到命令位姿")
    except Exception as exc:
        LOG.warning("读取实际 TCP 位姿失败，快照回退到命令位姿: %s", exc)
    return dict(commanded_pose)


def _best_effort_move(arm: dict[str, Any], pose: dict[str, float], label: str) -> bool:
    if not arm.get("connected"):
        LOG.warning("恢复动作 %s 跳过：机械臂会话已断开，等待安全重连", label)
        return False
    try:
        move_to_pose(arm, pose)
        return True
    except Exception as exc:
        LOG.warning("恢复动作 %s 失败，继续保持 Worker 可用: %s", label, exc)
        return False


def _recover_to_photo_only(config: dict[str, Any], arm: dict[str, Any], label: str) -> None:
    """Return to the observation pose without releasing a carried object.

    Placement failures never route to an unrelated fixed point.  Keeping the
    gripper closed and stopping at the observation pose lets the caller report
    the real physical failure instead.
    """
    _best_effort_move(arm, config["poses"]["pick_photo"], label)


def _observe_tray_capacity(
    config: dict[str, Any],
    state: dict[str, Any],
    arm: dict[str, Any],
    task_id: str,
    occupied_ids: set[int],
    *,
    purpose: str = "tray_preflight",
) -> dict[str, Any]:
    """Observe the tray before a pick and synchronize task-local occupancy.

    Capacity is a physical precondition for picking.  The old flow initialized
    ``occupied_ids`` to an empty set and only discovered a full tray after the
    object was already in the gripper.  Always use a fresh frame from the tray
    photo pose before the first pick so a seventh object is never acquired.
    """
    tray_pose = config["poses"]["tray_photo"]
    _node(config, state, task_id, "TRAY_CAPACITY_CHECK", purpose=purpose)
    if config["simulate"]:
        tray = simulated_tray(occupied_ids)
    else:
        move_to_pose(arm, tray_pose)
        time.sleep(float(config["motion"].get("settle_after_move_s", 0.8)))
        capture_pose = _actual_capture_pose(config, arm, tray_pose)
        state["capture_pose"] = capture_pose
        snapshot = _take_snapshot(config, capture_pose, purpose)
        tray = analyze_aruco_tray(config["camera"], snapshot["snapshot_id"])
        state["snapshot_id"] = snapshot.get("snapshot_id")
        state["snapshot_purpose"] = purpose
        state["vision_result"] = tray
        state["last_tray_result"] = dict(tray)
        state["last_tray_snapshot_id"] = snapshot.get("snapshot_id")
        state["last_tray_snapshot_purpose"] = purpose
        overlay = tray.get("overlay_url")
        if isinstance(overlay, str) and overlay.startswith("/"):
            overlay = str(config["camera"].get("base_url", "")).rstrip("/") + overlay
        state["overlay_url"] = overlay
        state["last_tray_overlay_url"] = overlay

    pockets = tray.get("pockets") if isinstance(tray, dict) else None
    if not isinstance(pockets, list) or len(pockets) != 6:
        raise RuntimeError("托盘容量无法确认：未得到完整的六穴 ArUco 结果，已禁止抓取")
    empty_ids = [int(value) for value in (tray.get("empty_pocket_ids") or [])]
    actual_occupied = [int(value) for value in (tray.get("occupied_pocket_ids") or [])]
    unknown_ids = [int(value) for value in (tray.get("unknown_pocket_ids") or [])]
    if unknown_ids or len(empty_ids) + len(actual_occupied) != 6:
        raise RuntimeError(
            "托盘容量无法确认：存在 UNKNOWN 穴位，已禁止抓取 "
            f"(empty={empty_ids}, occupied={actual_occupied}, unknown={unknown_ids})"
        )
    occupied_ids.clear()
    occupied_ids.update(actual_occupied)
    state["tray_space_last_check"] = {
        "at": time.time(),
        "empty_pocket_ids": empty_ids,
        "occupied_pocket_ids": actual_occupied,
        "purpose": purpose,
    }
    LOG.info(
        "task=%s tray capacity preflight empty=%s occupied=%s",
        task_id, empty_ids, actual_occupied,
    )
    return tray


def _pose_from(base: dict[str, float], **updates: float) -> dict[str, float]:
    pose = dict(base)
    pose.update({key: float(value) for key, value in updates.items()})
    return pose


def _normalize_angle(value: float) -> float:
    angle = float(value)
    while angle > math.pi:
        angle -= 2.0 * math.pi
    while angle < -math.pi:
        angle += 2.0 * math.pi
    return angle


class _GripperMonitor:
    """Sample the claw in one thread while a carried object is transported.

    The thread owns only the read side of the SDK.  Every sample is published
    to the module-level value above, so the grasp function and status/debug
    code see the same latest amplitude.  It is deliberately started after the
    close command and stopped after both transport moves; an always-on SDK
    polling thread would race manual gripper commands while the worker is idle.
    """

    def __init__(self, config: dict[str, Any], arm: dict[str, Any]) -> None:
        motion = config.get("motion") or {}
        self.arm = arm
        self.threshold = float(motion.get("minimum_grasp_amplitude", 5.0))
        self.interval = max(0.03, float(motion.get("gripper_monitor_interval_s", 0.08)))
        self.required_lost_samples = max(2, int(motion.get("gripper_loss_samples", 3)))
        self.start_delay = max(0.0, float(motion.get("gripper_monitor_start_delay_s", 0.15)))
        self.stop_event = threading.Event()
        self.lost_event = threading.Event()
        self.samples: list[float] = []
        self._lock = threading.Lock()
        self.thread = threading.Thread(target=self._run, name="gripper-monitor", daemon=True)

    def _run(self) -> None:
        if self.stop_event.wait(self.start_delay):
            return
        consecutive_empty = 0
        while not self.stop_event.is_set():
            try:
                value = float(gripper_amplitude(self.arm))
                _publish_gripper_amplitude(value)
                _, sample_at = latest_gripper_amplitude()
                self.arm["gripper_monitor_amplitude"] = value
                self.arm["gripper_monitor_amplitude_at"] = sample_at
                self.arm["gripper_monitor_active"] = True
                with self._lock:
                    self.samples.append(value)
                    # Bound memory even if a move unexpectedly lasts a long time.
                    if len(self.samples) > 32:
                        del self.samples[:-32]
                # amplitude < 5 means the fingers are effectively closed and
                # no payload is present.  Exactly 5 is kept as the boundary
                # value and is therefore not treated as a confirmed loss.
                if value < self.threshold:
                    consecutive_empty += 1
                else:
                    consecutive_empty = 0
                if consecutive_empty >= self.required_lost_samples:
                    self.lost_event.set()
                    try:
                        getattr(self.arm.get("robot"), "stop_move", lambda: None)()
                    except Exception as exc:  # pragma: no cover - hardware path
                        LOG.warning("检测到运输中掉落，但停止运动失败: %s", exc)
                    return
            except Exception as exc:  # pragma: no cover - hardware path
                LOG.warning("运输中读取夹爪开度失败: %s", exc)
            self.stop_event.wait(self.interval)

    def start(self) -> None:
        _clear_gripper_amplitude()
        self.thread.start()

    def stop(self) -> None:
        self.stop_event.set()
        self.thread.join(timeout=max(0.2, self.start_delay + self.interval * 2))
        self.arm["gripper_monitor_active"] = False

    def raise_if_lost(self) -> None:
        if self.lost_event.is_set():
            with self._lock:
                observed = list(self.samples)
            raise GraspLost(
                f"运输中检测到夹爪开度连续低于 {self.threshold:.1f}，已停止移动；"
                f"samples={observed[-6:]}"
            )


def _move_with_gripper_monitor(
    config: dict[str, Any], arm: dict[str, Any], pose: dict[str, float],
    monitor: _GripperMonitor | None = None,
) -> str:
    """Move while using the shared monitor's latest claw amplitude."""
    if config.get("simulate", True):
        return move_to_pose(arm, pose)
    active_monitor = monitor or _GripperMonitor(config, arm)
    owns_monitor = monitor is None
    if owns_monitor:
        active_monitor.start()
    try:
        try:
            action_id = move_to_pose(arm, pose)
        except Exception as exc:
            # A stop_move() can make the SDK's wait call surface its own
            # motion exception.  Preserve the more useful cause: the payload
            # was lost, so the workflow must not proceed to tray vision.
            if active_monitor.lost_event.is_set():
                active_monitor.raise_if_lost()
            raise exc
        active_monitor.raise_if_lost()
        return action_id
    finally:
        if owns_monitor:
            active_monitor.stop()


def _execute_move_path(
    config: dict[str, Any],
    arm: dict[str, Any],
    poses: list[dict[str, float]],
    *,
    verify_position: bool = True,
) -> None:
    """Move through consecutive poses, blending corners when configured.

    ``motion.blend_radius_m`` is the SDK's trail blend radius.  When it is 0
    (or in simulation) the old sequential ``move_to_pose`` behaviour is kept
    exactly, so each intermediate pose is still fully stopped at and verified.
    """
    motion = config.get("motion") or {}
    blend = float(motion.get("blend_radius_m", 0.0) or 0.0)
    if config.get("simulate", True):
        for pose in poses:
            move_to_pose(arm, pose)
        return
    if blend <= 0.0:
        for index, pose in enumerate(poses):
            move_to_pose(
                arm,
                pose,
                verify_position=verify_position if index == len(poses) - 1 else True,
            )
        return
    move_path(arm, poses, blend_radius_m=blend, verify_position=verify_position)


def _move_path_with_gripper_monitor(
    config: dict[str, Any],
    arm: dict[str, Any],
    poses: list[dict[str, float]],
    monitor: _GripperMonitor | None = None,
) -> str | None:
    """Like ``_move_with_gripper_monitor`` but for a blended multi-pose path."""
    if config.get("simulate", True):
        _execute_move_path(config, arm, poses)
        return None
    motion = config.get("motion") or {}
    blend = float(motion.get("blend_radius_m", 0.0) or 0.0)
    if blend <= 0.0:
        for pose in poses:
            _move_with_gripper_monitor(config, arm, pose, monitor)
        return None
    active_monitor = monitor or _GripperMonitor(config, arm)
    owns_monitor = monitor is None
    if owns_monitor:
        active_monitor.start()
    try:
        try:
            action_id = move_path(arm, poses, blend_radius_m=blend)
        except Exception as exc:
            if active_monitor.lost_event.is_set():
                active_monitor.raise_if_lost()
            raise exc
        active_monitor.raise_if_lost()
        return action_id
    finally:
        if owns_monitor:
            active_monitor.stop()


def _is_robot_fault(exc: Exception) -> bool:
    """Identify faults that invalidate the current SDK session.

    A collision/estop can leave the SDK object connected but unable to accept
    another motion.  Treating that as an ordinary vision retry caused the
    worker to repeat the same command twenty times.  The next task attempt
    must create a fresh session and pass the adapter's safety preflight first.
    """
    text = str(exc).upper()
    return any(
        token in text
        for token in (
            "急停", "碰撞", "限位", "COLLISION", "ESTOP", "KDLERR",
            "运动中急停", "机械臂规划失败", "机械臂未连接", "SDK",
        )
    )


def _invalidate_arm_session(arm: dict[str, Any]) -> None:
    """Forget a faulted SDK handle; reconnect_arm will re-run safety checks."""
    arm["connected"] = False
    arm["robot"] = None


def _execute_grasp_motion(config: dict[str, Any], arm: dict[str, Any], target: dict[str, Any]) -> bool:
    motion = config["motion"]
    photo = config["poses"]["pick_photo"]
    target_z = float(target["z"])
    is_flat_object = target_z < float(motion.get("flat_object_threshold_m", 0.020))
    z_offset = (
        float(motion.get("flat_grasp_z_offset_m", 0.012))
        if is_flat_object
        else float(motion["grasp_z_offset_m"])
    )
    # Flat objects such as a battery stay at the field-tested 12 mm sink.
    # Taller/non-flat objects receive their separate 2 mm compensation.
    if not is_flat_object:
        z_offset += max(
            0.0, float(motion.get("nonflat_grasp_down_compensation_m", 0.002))
        )
    z_offset += max(0.0, float(motion.get("grasp_down_compensation_m", 0.0)))
    grasp = dict(photo)
    grasp.update({"x": float(target["x"]), "y": float(target["y"]), "z": target_z - z_offset, "rz": _normalize_angle(float(target.get("rz", photo["rz"])))})
    approach = dict(grasp); approach["z"] += float(motion["grasp_approach_m"])
    # Send the complete approach pose in one command.  The old RZ -> X -> Y
    # choreography was only a calibration experiment and made the motion
    # visibly hesitant; the final descent remains vertical for safe contact.
    # Open before leaving the observation pose and wait for the asynchronous
    # claw command to settle.  Without this wait the arm could reach the
    # grasp point while the fingers were still at an intermediate opening.
    set_gripper(arm, position=int(motion["gripper_open_position"]), force=30)
    time.sleep(float(motion.get("gripper_open_settle_s", 0.6)))
    # Re-assert full opening, then queue approach + vertical descent together.
    # With motion.blend_radius_m > 0 the SDK rounds the approach corner; the
    # final descent point is still the exact grasp pose and is position-checked.
    set_gripper(arm, position=int(motion["gripper_open_position"]), force=30)
    _execute_move_path(config, arm, [approach, grasp])
    set_gripper(arm, position=int(motion["gripper_close_position"]), force=int(motion["gripper_force"]))
    # Allow the close command to settle before transporting the object.  The
    # grasp result is deliberately not decided at this pose: an object can be
    # dropped during the return move, so the authoritative check is performed
    # after reaching the initial photo pose immediately before tray vision.
    time.sleep(float(motion.get("gripper_grasp_settle_s", 0.8)))
    monitor = _GripperMonitor(config, arm) if not config.get("simulate", True) else None
    try:
        # Monitor both transport segments.  If the object slips while leaving
        # the grasp point or while returning to the photo pose, stop the move
        # and never continue into tray recognition/placement.
        if monitor is not None:
            monitor.start()
        _move_path_with_gripper_monitor(config, arm, [approach, photo], monitor)
        if monitor is not None:
            monitor.raise_if_lost()
    except GraspLost as exc:
        LOG.warning("%s", exc)
        # Stop sampling before the safe recovery move.  Otherwise the monitor
        # would keep seeing an empty claw and could interrupt that recovery
        # motion as well.
        if monitor is not None:
            monitor.stop()
            monitor = None
        _best_effort_move(arm, photo, "grasp_lost")
        return False
    finally:
        if monitor is not None:
            monitor.stop()
    time.sleep(float(motion.get("gripper_feedback_interval_s", 0.12)))

    # Read the claw only after the complete grasp-and-return segment.  This
    # catches objects that slipped while the arm was moving and prevents a
    # stale grasp-pose reading from sending an empty gripper to the tray.
    minimum_amplitude = float(motion.get("minimum_grasp_amplitude", 5.0))
    feedback_samples: list[float] = []
    sample_count = max(1, int(motion.get("gripper_feedback_samples", 5)))
    for sample_index in range(sample_count):
        try:
            observed = float(gripper_amplitude(arm))
            _publish_gripper_amplitude(observed)
            feedback_samples.append(observed)
        except Exception as exc:
            LOG.warning("抓取后读取夹爪开度失败（第 %s 次）: %s", sample_index + 1, exc)
        if sample_index + 1 < sample_count:
            time.sleep(float(motion.get("gripper_feedback_interval_s", 0.12)))
    positive_samples = [value for value in feedback_samples if value >= minimum_amplitude]
    # Require two non-empty samples so one stale SDK value cannot turn a miss
    # into a carried object.  Use the median to reject a single transient
    # low/high reading.  Only amplitude < 5 is considered an empty claw.
    amplitude = float(median(positive_samples)) if len(positive_samples) >= 2 else 0.0
    LOG.info(
        "返回初始位后夹爪反馈 samples=%s positive=%s selected_amplitude=%.1f minimum=%.1f",
        feedback_samples, positive_samples, amplitude, minimum_amplitude,
    )
    if amplitude < float(motion.get("minimum_grasp_amplitude", 5.0)):
        set_gripper(arm, position=int(motion["gripper_open_position"]), force=30)
        return False
    return True


def _placement_gripper_position(
    config: dict[str, Any], grasp: dict[str, Any] | None,
) -> tuple[int, float, str]:
    """Calculate the release opening from the measured carried-object span.

    The opening is deliberately derived from the grasp response for every
    placement.  A missing/invalid measurement must fail safe to the configured
    full-open command; it must never reuse the illustrative 5 cm -> 60 example
    as a hidden default.
    """
    motion = config["motion"]
    grasp = grasp if isinstance(grasp, dict) else {}
    diagnostics = grasp.get("depth_filter")
    diagnostics = diagnostics if isinstance(diagnostics, dict) else {}
    dimensions = grasp.get("object_dimensions")
    dimensions = dimensions if isinstance(dimensions, dict) else {}

    measured_span = 0.0
    source = "missing"
    # Prefer the depth-filter result because it is computed from the actual
    # valid object point cloud and excludes SAM shadow pixels.
    for key in ("object_max_span_m", "object_width_m", "object_length_m"):
        try:
            value = float(diagnostics.get(key) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if math.isfinite(value) and value > measured_span:
            measured_span = value
            source = f"depth_filter.{key}"
    # Keep compatibility with a vision response that exposes dimensions only
    # at the top level.  This is also useful while an older grasp service is
    # being restarted during a live deployment.
    for key in ("max_span_m", "width_m", "length_m"):
        try:
            value = float(dimensions.get(key) or 0.0)
        except (TypeError, ValueError):
            value = 0.0
        if math.isfinite(value) and value > measured_span:
            measured_span = value
            source = f"object_dimensions.{key}"

    full_open_width_m = max(1e-6, float(motion.get("gripper_full_open_width_m", 0.10)))
    extra_margin_m = max(0.0, float(motion.get("place_gripper_extra_margin_m", 0.01)))
    configured_open = int(round(float(motion.get("gripper_open_position", 100))))
    minimum_position = int(motion.get("place_gripper_min_position", 10))
    maximum_position = int(motion.get("place_gripper_max_position", configured_open))
    if measured_span <= 1e-4:
        # Unknown object size: release safely with the full opening.  In
        # particular, do not fall back to 60, which was only a user example.
        return max(minimum_position, min(maximum_position, configured_open)), 0.0, source

    requested_width_m = measured_span + extra_margin_m
    raw_position = 100.0 * requested_width_m / full_open_width_m
    place_position = max(minimum_position, min(maximum_position, int(round(raw_position))))
    return place_position, measured_span, source


def _execute_place_motion(
    config: dict[str, Any],
    arm: dict[str, Any],
    pocket: dict[str, Any],
    tray: dict[str, Any] | None = None,
    grasp: dict[str, Any] | None = None,
) -> dict[str, Any]:
    point = pocket.get("center_base_top_m")
    if not isinstance(point, list) or len(point) != 3:
        raise RuntimeError("托盘结果缺少穴位 Base 坐标")
    motion = config["motion"]
    tray_photo = config["poses"]["tray_photo"]
    tray_pose = (tray or {}).get("tray", {}).get("pose_base", {})
    tray_yaw = tray_pose.get("yaw")
    if tray_yaw is None:
        pocket_pose = pocket.get("place_pose_base") or {}
        tray_yaw = pocket_pose.get("rz", tray_photo["rz"])
    place_rz = _normalize_angle(
        float(tray_yaw) + float(motion.get("place_rz_offset_rad", 0.0))
    )
    LOG.info(
        "place pocket=%s tray_yaw=%.6f place_rz=%.6f",
        pocket.get("id"), float(tray_yaw), place_rz,
    )
    # Compute the release height from the measured object and pocket instead
    # of always descending by the legacy fixed 15 mm.  ``point`` is the
    # measured pocket bottom.  During grasp the TCP is sunk by ``grasp_sink``
    # below the object's top, so the release TCP offset is:
    #   object height - grasp sink + pocket clearance.
    # This is the same geometry as the original pick motion, with the pocket
    # depth measured from the tray point-cloud used as the bottom reference.
    grasp_diag = (grasp or {}).get("depth_filter") or {}
    object_height = float(grasp_diag.get("object_height_base_m") or grasp_diag.get("object_height_m") or 0.0)
    pocket_metrics = pocket.get("metrics") or {}
    pocket_depth = float(pocket_metrics.get("center_minus_rim_depth_mm") or 0.0) / 1000.0
    nominal_pocket_depth = max(0.0, float(motion.get("tray_nominal_depth_m", 0.015)))
    # The vision point is generated at the nominal tray-bottom depth.  When a
    # valid measured centre-to-rim depth is available, correct that reference
    # along the base Z axis so a rotated/partially viewed tray does not force a
    # fixed-depth plunge.
    pocket_bottom_z = float(point[2])
    if pocket_depth > 1e-4 and nominal_pocket_depth > 1e-4:
        pocket_bottom_z += nominal_pocket_depth - pocket_depth
    clearance = max(0.0, float(motion.get("place_clearance_m", 0.005)))
    extra_lift = max(0.0, float(motion.get("place_release_lift_m", 0.005)))
    legacy_release = max(0.0, float(motion.get("place_release_height_m", 0.015)))
    grasp_target = (grasp or {}).get("target_base") or {}
    grasp_target_z = float(grasp_target.get("z", 0.0) or 0.0)
    if grasp_target_z < float(motion.get("flat_object_threshold_m", 0.020)):
        grasp_sink = float(motion.get("flat_grasp_z_offset_m", 0.012))
    else:
        # Keep the requested 12 mm base descent and mirror the extra 2 mm
        # non-flat-object compensation used by the grasp motion.
        grasp_sink = float(motion.get("grasp_z_offset_m", 0.012))
        grasp_sink += max(
            0.0, float(motion.get("nonflat_grasp_down_compensation_m", 0.002))
        )
    grasp_sink += max(0.0, float(motion.get("grasp_down_compensation_m", 0.0)))
    # If a camera frame did not provide a usable height, preserve the known
    # field-tested offset.  Otherwise the dynamic value is authoritative.
    release_offset = max(clearance, object_height - grasp_sink + clearance + extra_lift) if object_height > 1e-4 else legacy_release + extra_lift
    LOG.info(
        "place geometry pocket=%s depth=%.4fm object_height=%.4fm grasp_sink=%.4fm "
        "clearance=%.4fm release_offset=%.4fm",
        pocket.get("id"), pocket_depth, object_height, grasp_sink, clearance, release_offset,
    )
    release = dict(tray_photo)
    release.update({
        "x": float(point[0]),
        "y": float(point[1]),
        "z": pocket_bottom_z + release_offset,
        "rz": place_rz,
    })
    approach = dict(release); approach["z"] += float(motion["place_approach_m"])
    # Move directly to the complete, rotated approach pose, then descend to
    # the computed release height.  The object remains clamped until arrival.
    # With motion.blend_radius_m > 0 the approach corner is rounded; the final
    # release pose is still where the gripper opens.
    _execute_move_path(config, arm, [approach, release], verify_position=False)
    # Keep the carried object closed through the entire transfer.  The only
    # gripper-open command in the placement path is intentionally after the
    # release pose has been reached above the selected pocket.
    # The SDK can report a small stale TCP-position error immediately after
    # ``wait_move`` even though the placement motion has completed.  Placement
    # is confirmed by the subsequent tray snapshot, so the final release pose
    # is not position-verified and vision remains the final authority.
    # Placement is the only phase that uses a size-derived opening.  Grasping
    # continues to use the explicit 0/100 commands above.
    place_position, object_span, gripper_source = _placement_gripper_position(config, grasp)
    LOG.info(
        "放置释放开度由抓取尺寸计算: source=%s object_span=%.4fm extra_margin=%.4fm position=%s",
        gripper_source, object_span,
        max(0.0, float(motion.get("place_gripper_extra_margin_m", 0.01))),
        place_position,
    )
    set_gripper(arm, position=place_position, force=30)
    # set_claw is asynchronous on the real adapter.  Give the fingers time to
    # finish opening before retreating, otherwise the following move can start
    # while the object is still being held.
    time.sleep(float(motion.get("gripper_release_settle_s", 0.5)))
    move_to_pose(arm, approach)
    return {
        "pocket_id": pocket.get("id"),
        "tray_yaw": float(tray_yaw),
        "place_rz": float(place_rz),
        "object_height_m": object_height,
        "pocket_depth_m": pocket_depth,
        "pocket_bottom_z": pocket_bottom_z,
        "grasp_sink_m": grasp_sink,
        "place_release_lift_m": extra_lift,
        "release_offset_m": release_offset,
        "gripper_position": place_position,
        "object_span_m": object_span,
        "gripper_opening_source": gripper_source,
        "release_pose": dict(release),
    }


def _wait_for_tray_space(
    config: dict[str, Any],
    state: dict[str, Any],
    arm: dict[str, Any],
    task_id: str,
    occupied_ids: set[int],
) -> dict[str, Any] | None:
    """Pause an active task until the user frees a tray pocket.

    This is deliberately an in-task wait, not a TMS failure.  The desktop is
    observed before this function is entered, so a seventh object is never
    picked and left hanging in the gripper.  The Agent sets the release flag
    through the status API; only then do we move to the tray photo pose and
    accept a fresh point-cloud result as authoritative.
    """
    state["status"] = "WAITING_TRAY_SPACE"
    state["task_id"] = task_id
    state["tray_space_waiting"] = True
    _node(
        config,
        state,
        task_id,
        "WAIT_TRAY_SPACE",
        occupied_count=len(occupied_ids),
        message="托盘穴位已满，等待人工释放后重新确认",
    )
    LOG.info("task=%s tray full (%s occupied), waiting for user to release a pocket", task_id, len(occupied_ids))
    heartbeat_interval = max(2.0, float(config.get("heartbeat_interval_s", 15.0)))
    last_heartbeat = 0.0
    while True:
        _check_cancel_requested(state)
        now = time.time()
        if now - last_heartbeat >= heartbeat_interval:
            try:
                tms_heartbeat(config["tms"])
                state["last_heartbeat"] = now
            except Exception as exc:
                state["last_error"] = f"等待托盘空穴时 TMS 心跳异常：{exc}"
                LOG.warning("task=%s tray-space heartbeat failed: %s", task_id, exc)
            # A cancel issued from the TMS UI does not pass through the local
            # status endpoint.  Check the authoritative task state during the
            # long tray-space wait so the worker cannot remain stuck forever
            # on a task that TMS has already cancelled/completed/failed.
            try:
                remote_status = str(tms_task(config["tms"], task_id).get("status") or "").lower()
                if remote_status in {"cancelled", "completed", "failed"}:
                    state["cancel_requested"] = True
                    state["cancel_reason"] = f"TMS 任务状态已变为 {remote_status}"
                    _check_cancel_requested(state)
            except TaskCancelled:
                raise
            except Exception as exc:
                LOG.debug("task=%s tray-space task status check failed: %s", task_id, exc)
            last_heartbeat = now
        if state.get("tray_space_release_requested"):
            # Consume the request before doing I/O.  A failed camera attempt
            # can be requested again explicitly without duplicate motions.
            state["tray_space_release_requested"] = False
            try:
                tray_pose = config["poses"]["tray_photo"]
                _node(config, state, task_id, "TRAY_OBSERVE", reason="用户已通知释放穴位")
                if not config["simulate"]:
                    move_to_pose(arm, tray_pose)
                    time.sleep(float(config["motion"].get("settle_after_move_s", 0.8)))
                    capture_pose = _actual_capture_pose(config, arm, tray_pose)
                    state["capture_pose"] = capture_pose
                    snapshot = _take_snapshot(config, capture_pose, "tray_space_check")
                    tray = analyze_aruco_tray(
                        config["camera"], snapshot["snapshot_id"]
                    )
                    state["snapshot_id"] = snapshot.get("snapshot_id")
                    state["snapshot_purpose"] = "tray_space_check"
                    state["vision_result"] = tray
                    state["last_tray_result"] = dict(tray)
                    state["last_tray_snapshot_id"] = snapshot.get("snapshot_id")
                    state["last_tray_snapshot_purpose"] = "tray_space_check"
                    overlay = tray.get("overlay_url")
                    if isinstance(overlay, str) and overlay.startswith("/"):
                        overlay = str(config["camera"].get("base_url", "")).rstrip("/") + overlay
                    state["overlay_url"] = overlay
                    state["last_tray_overlay_url"] = overlay
                else:
                    tray = simulated_tray(occupied_ids)
                empty_ids = [int(value) for value in (tray.get("empty_pocket_ids") or [])]
                actual_occupied = [int(value) for value in (tray.get("occupied_pocket_ids") or [])]
                state["tray_space_last_check"] = {
                    "at": time.time(),
                    "empty_pocket_ids": empty_ids,
                    "occupied_pocket_ids": actual_occupied,
                }
                if empty_ids:
                    # Manual release makes the latest tray frame authoritative;
                    # do not keep the old task-local occupied set here.
                    occupied_ids.clear()
                    occupied_ids.update(actual_occupied)
                    state["tray_space_waiting"] = False
                    state["status"] = "RUNNING"
                    state["last_error"] = None
                    _node(
                        config,
                        state,
                        task_id,
                        "TRAY_SPACE_CONFIRMED",
                        empty_pocket_ids=empty_ids,
                        occupied_pocket_ids=actual_occupied,
                    )
                    LOG.info("task=%s tray space confirmed, empty=%s occupied=%s", task_id, empty_ids, actual_occupied)
                    return tray
                state["last_error"] = "复核托盘后仍没有 EMPTY 穴位"
                _node(config, state, task_id, "WAIT_TRAY_SPACE", occupied_count=len(actual_occupied), reason=state["last_error"])
            except Exception as exc:
                state["recovery_count"] += 1
                state["last_error"] = f"托盘释放复核失败：{exc}"
                state["last_recovery"] = str(exc)
                _node(config, state, task_id, "WAIT_TRAY_SPACE", reason=state["last_error"])
                LOG.warning("task=%s tray-space verification failed; remaining in wait: %s", task_id, exc)
        time.sleep(1.0)


def run_task(config: dict[str, Any], task: dict[str, Any], state: dict[str, Any], arm: dict[str, Any]) -> dict[str, Any]:
    task_id = str(task["id"])
    # Preserve a carried-object marker from a previous failed placement long
    # enough for the preflight below.  A successful placement clears it, while
    # resetting it before the check would make the safety guard meaningless.
    prior_carried_object = state.get("carried_object")
    state.update({
        "status": "RUNNING", "task_id": task_id, "last_task_id": task_id,
        "cycle": 0, "grasped_count": 0, "placed_count": 0,
        "last_error": None, "vision_result": None, "last_tray_result": None,
        "last_tray_snapshot_id": None, "last_tray_snapshot_purpose": None,
        "last_tray_overlay_url": None,
        "capture_pose": None, "snapshot_id": None, "snapshot_purpose": None,
        "recovery_count": 0,
        "placement_uncertain_count": 0, "unplaced_count": 0, "last_recovery": None,
        "tray_yaw": None, "place_rz": None, "last_place": None,
        "tray_space_waiting": False, "tray_space_release_requested": False,
        "cancel_requested": False, "cancel_reason": None,
        "tray_space_last_check": None,
        # Preserve a marker across an automatic TMS retry until the physical
        # gripper is confirmed empty/open.  Clearing this unconditionally was
        # what allowed a retry to finish with an object still in hand.
        "carried_object": prior_carried_object,
        "next_robot_recovery_at": 0.0,
    })
    # A task may have been cancelled from the TMS UI while it was waiting in
    # the queue or between worker polls.  Synchronize before any new arm or
    # camera operation is allowed to start.
    _sync_remote_cancel(config, state, task_id)
    if not arm.get("connected"):
        connect_arm(arm)
    if not config["simulate"]:
        # Do not start another pick cycle while a previous object is still
        # held after a tray/placement failure.  Opening the gripper for a new
        # pick would otherwise silently drop that object at the observation
        # pose.  A subsequent explicit task retry must first resolve the
        # unfinished placement.
        try:
            live = read_arm_status(arm)
            claw = live.get("claw") if isinstance(live, dict) else None
            if not isinstance(claw, dict) or "amplitude" not in claw:
                raise RuntimeError(f"夹爪状态读取异常: {claw!r}")
            amplitude = float(claw["amplitude"])
        except Exception as exc:
            raise RuntimeError(f"无法确认夹爪状态，禁止开始任务: {exc}") from exc
        motion = config["motion"]
        minimum_amplitude = float(motion.get("minimum_grasp_amplitude", 5.0))
        open_position = float(motion.get("gripper_open_position", 100.0))
        open_tolerance = max(0.0, float(motion.get("gripper_open_tolerance", 5.0)))
        # Lebai's claw ``amplitude`` is the commanded opening width.  The SDK
        # documents ``hold_on`` as motion stability (not object detection),
        # and ``weight`` has no useful meaning.  An intermediate stable width
        # therefore cannot prove that an object is being held.  Only the
        # worker's own carried-object marker is authoritative here.
        is_open = amplitude >= open_position - open_tolerance
        is_closed_empty = amplitude < minimum_amplitude
        LOG.info(
            "任务开始夹爪检查 amplitude=%.1f open_target=%.1f tolerance=%.1f "
            "hold_on=%s weight=%s -> %s",
            amplitude,
            open_position,
            open_tolerance,
            claw.get("hold_on"),
            claw.get("weight"),
            "OPEN" if is_open else ("CLOSED_EMPTY" if is_closed_empty else "POSSIBLE_HOLD"),
        )
        if is_open or is_closed_empty:
            state["carried_object"] = None
        if prior_carried_object is not None and not is_open and not is_closed_empty:
            raise RuntimeError(
                "夹爪开度反馈显示可能仍夹持上一次未完成放置的物体："
                f"当前开度 {amplitude:.1f}，全开目标 {open_position:.1f}"
            )
        if prior_carried_object is None and not is_open and not is_closed_empty:
            LOG.info(
                "夹爪当前为稳定的中间开度 %.1f，但 Worker 没有未完成携带物记录，按空夹爪继续任务",
                amplitude,
            )
        camera_health(config["camera"])

    occupied_ids: set[int] = set()
    # ``occupied_ids`` is the latest measured tray capacity and may include
    # objects that were already in the tray before this task started.  It must
    # not be fed back into the vision classifier as a task-local override:
    # doing so permanently hid a manually cleared pocket on later frames.
    # Keep a separate set containing only releases completed by this run.
    # Capacity must be known before the first desktop object is approached.
    # This intentionally happens from the tray photo pose; the pick camera
    # cannot determine whether all six pockets are already occupied.
    preflight_attempts = max(1, int(config.get("workflow", {}).get("tray_observe_retries", 3)))
    preflight_tray: dict[str, Any] | None = None
    preflight_error: Exception | None = None
    for preflight_attempt in range(preflight_attempts):
        try:
            preflight_tray = _observe_tray_capacity(
                config, state, arm, task_id, occupied_ids,
                purpose="tray_preflight",
            )
            break
        except Exception as exc:
            preflight_error = exc
            state["recovery_count"] += 1
            state["last_error"] = str(exc)
            state["last_recovery"] = str(exc)
            if _is_robot_fault(exc):
                _invalidate_arm_session(arm)
                raise
            if preflight_attempt + 1 < preflight_attempts:
                _node(
                    config, state, task_id, "TRAY_CAPACITY_RETRY",
                    attempt=preflight_attempt + 2, reason=str(exc),
                )
                continue
    if preflight_tray is None:
        raise RuntimeError(f"抓取前无法确认托盘容量，已禁止抓取: {preflight_error}")
    if not preflight_tray.get("empty_pocket_ids"):
        # This blocks inside the active task and never marks it failed.  After
        # the operator frees a pocket, _wait_for_tray_space returns the fresh
        # tray result and the normal pick loop can begin.
        _wait_for_tray_space(config, state, arm, task_id, occupied_ids)
    max_cycles = int(config["max_cycles_per_task"])
    vision_error_streak = 0
    max_vision_errors = max(1, int(config.get("max_consecutive_vision_errors", 3)))
    for cycle in range(max_cycles):
        _sync_remote_cancel(config, state, task_id)
        state["cycle"] = cycle + 1
        # A processing overlay belongs only to the snapshot that produced it.
        # Clear the previous tray/pick result before moving to the next photo
        # pose so the Agent cannot show an old tray overlay over a new scene
        # while the robot is still travelling.
        state["snapshot_id"] = None
        state["snapshot_purpose"] = None
        state["overlay_url"] = None
        state["vision_result"] = None
        _node(config, state, task_id, "PICK_OBSERVE", cycle=cycle + 1)
        pick_pose = config["poses"]["pick_photo"]
        try:
            # A size-derived opening is used only while releasing the object
            # over its tray pocket. Once that release has happened and the
            # gripper has no unresolved object, open to full travel while the
            # arm is travelling back to the pick photo pose (instead of after
            # arrival), then verify the pose and settle.
            full_open = int(config["motion"].get("gripper_open_position", 100))
            if state.get("carried_object") is None:
                set_gripper(arm, position=full_open, force=30)
                LOG.info("回拍照点的同时张开夹爪至 %s", full_open)
            move_to_pose(arm, pick_pose)
            if not config["simulate"]:
                time.sleep(float(config["motion"].get("settle_after_move_s", 0.8)))
            if state.get("carried_object") is None:
                LOG.info("机械臂已回到初始位，夹爪全开至 %s", full_open)
        except Exception as exc:
            state["recovery_count"] += 1
            state["last_error"] = str(exc)
            state["last_recovery"] = str(exc)
            if _is_robot_fault(exc):
                _invalidate_arm_session(arm)
                _node(
                    config, state, task_id, "ROBOT_RECOVERY",
                    cycle=cycle + 1, reason=str(exc),
                )
                raise RuntimeError(
                    f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                ) from exc
            _node(config, state, task_id, "PICK_RETRY", cycle=cycle + 1, reason=str(exc))
            _best_effort_move(arm, pick_pose, "pick_observe_retry")
            continue
        capture_pose = _actual_capture_pose(config, arm, pick_pose)
        state["capture_pose"] = capture_pose
        pick_snapshot = _take_snapshot(config, capture_pose, "unorder_pick")
        state["snapshot_id"] = pick_snapshot.get("snapshot_id")
        state["snapshot_purpose"] = "unorder_pick"
        state["overlay_url"] = None

        _node(config, state, task_id, "OBJECT_DETECTING", cycle=cycle + 1, snapshot_id=pick_snapshot["snapshot_id"])
        _sync_remote_cancel(config, state, task_id)
        try:
            grasp = analyze_grasp(config, pick_snapshot["snapshot_id"], cycle_index=cycle)
        except Exception as exc:
            state["recovery_count"] += 1
            state["last_error"] = str(exc)
            state["last_recovery"] = str(exc)
            vision_error_streak += 1
            if _is_robot_fault(exc):
                _invalidate_arm_session(arm)
                _node(
                    config, state, task_id, "ROBOT_RECOVERY",
                    cycle=cycle + 1, reason=str(exc),
                )
                raise RuntimeError(
                    f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                ) from exc
            if vision_error_streak >= max_vision_errors:
                raise RuntimeError(
                    f"抓取视觉连续 {vision_error_streak} 次异常，已停止重复取帧: {exc}"
                ) from exc
            _node(config, state, task_id, "VISION_RETRY", cycle=cycle + 1, reason=str(exc))
            _best_effort_move(arm, pick_pose, "vision_retry")
            continue
        vision_error_streak = 0
        state["overlay_url"] = grasp.get("overlay_url")
        state["vision_result"] = grasp
        _sync_remote_cancel(config, state, task_id)
        if grasp["status"] == "NO_OBJECTS":
            # Never declare the desktop finished while the worker still has a
            # task-local carried-object marker.  This can happen after a tray
            # placement/verification exception; completing TMS here would
            # leave the physical object in the gripper while the task reports
            # success.
            if state.get("carried_object") is not None:
                _node(
                    config,
                    state,
                    task_id,
                    "HOLDING_OBJECT_UNRESOLVED",
                    cycle=cycle + 1,
                    message="视觉未发现桌面目标，但夹爪仍有未完成携带物记录",
                )
                raise RuntimeError("桌面视觉为空，但夹爪仍记录着未完成放置的物体，禁止完成任务")
            _node(config, state, task_id, "TABLE_EMPTY", placed_count=state["placed_count"])
            state.update({"status": "IDLE", "task_id": None, "last_error": None})
            return {"success": True, "reason": "NO_OBJECTS", "placed_count": state["placed_count"], "cycles": cycle + 1}

        # Check capacity after observing the desktop but before closing the
        # gripper.  This prevents a seventh object from being picked and then
        # carried back to the start pose when all six tray pockets are full.
        if len(occupied_ids) >= 6:
            _wait_for_tray_space(config, state, arm, task_id, occupied_ids)
            # A fresh desktop observation is required after the tray-space
            # confirmation; never reuse the frame that triggered the wait.
            continue

        _sync_remote_cancel(config, state, task_id)
        _node(config, state, task_id, "GRASPING", cycle=cycle + 1)
        if not config["simulate"]:
            try:
                if not _execute_grasp_motion(config, arm, grasp["target_base"]):
                    _node(config, state, task_id, "GRASP_MISSED", cycle=cycle + 1)
                    continue
            except Exception as exc:
                state["recovery_count"] += 1
                state["last_error"] = str(exc)
                state["last_recovery"] = str(exc)
                if _is_robot_fault(exc):
                    _invalidate_arm_session(arm)
                    _node(
                        config, state, task_id, "ROBOT_RECOVERY",
                        cycle=cycle + 1, reason=str(exc),
                    )
                    raise RuntimeError(
                        f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                    ) from exc
                _node(config, state, task_id, "GRASP_RETRY", cycle=cycle + 1, reason=str(exc))
                _recover_to_photo_only(config, arm, "grasp_retry")
                raise RuntimeError(f"抓取动作失败，未执行任何固定点投放: {exc}") from exc
        state["grasped_count"] += 1
        # Retain only the measured geometry needed for the placement phase;
        # this is cleared after a successful visual confirmation below.
        state["carried_object"] = {
            "grasp": grasp,
            "depth_filter": grasp.get("depth_filter") or {},
            "target_base": grasp.get("target_base") or {},
            "snapshot_id": grasp.get("snapshot_id"),
        }

        _sync_remote_cancel(config, state, task_id)

        _node(config, state, task_id, "TRAY_OBSERVE", cycle=cycle + 1)
        tray_pose = config["poses"]["tray_photo"]
        tray = None
        pocket = None
        last_tray_error: Exception | None = None
        tray_attempts = max(1, int(config.get("workflow", {}).get("tray_observe_retries", 3)))
        for tray_attempt in range(tray_attempts):
            try:
                # Every tray attempt is made from the tray photo pose.  The
                # carried object must stay closed while vision is retried;
                # returning to the pick photo pose would show the wrong
                # scene and make the next retry impossible.
                if not config["simulate"]:
                    move_to_pose(arm, tray_pose)
                    time.sleep(float(config["motion"].get("settle_after_move_s", 0.8)))
                    tray_capture_pose = _actual_capture_pose(config, arm, tray_pose)
                    state["capture_pose"] = tray_capture_pose
                    tray_snapshot = _take_snapshot(config, tray_capture_pose, "tray_detect")
                    tray = analyze_aruco_tray(
                        config["camera"], tray_snapshot["snapshot_id"]
                    )
                    state["snapshot_id"] = tray_snapshot.get("snapshot_id")
                    state["snapshot_purpose"] = "tray_detect"
                    state["vision_result"] = tray
                    # Keep the most recent tray result available to the Agent
                    # even after the worker returns to the pick camera and
                    # replaces ``vision_result`` with an object/empty result.
                    state["last_tray_result"] = dict(tray)
                    state["last_tray_snapshot_id"] = tray_snapshot.get("snapshot_id")
                    state["last_tray_snapshot_purpose"] = "tray_detect"
                    tray_overlay = tray.get("overlay_url")
                    if isinstance(tray_overlay, str) and tray_overlay.startswith("/"):
                        tray_overlay = str(config["camera"].get("base_url", "")).rstrip("/") + tray_overlay
                    state["overlay_url"] = tray_overlay
                    state["last_tray_overlay_url"] = tray_overlay
                else:
                    tray = simulated_tray(occupied_ids)

                # Capacity follows the latest physical observation.  Do not
                # retain task-local pocket IDs after the tray is moved, a
                # placement misses, or the operator removes an object.
                observed_occupied = {
                    int(value) for value in (tray.get("occupied_pocket_ids") or [])
                }
                occupied_ids.clear()
                occupied_ids.update(observed_occupied)
                pocket_id = tray.get("selected_empty_pocket_id") if isinstance(tray, dict) else None
                if pocket_id is None:
                    # A tray can become full between the preflight and this
                    # placement (for example after an operator intervention).
                    # If the task-local result already confirms six occupied
                    # pockets, wait in-place while keeping the object held;
                    # never fail/retry and never return to an unrelated drop
                    # point with a live payload in the gripper.
                    if len(occupied_ids) >= 6:
                        waited_tray = _wait_for_tray_space(
                            config, state, arm, task_id, occupied_ids,
                        )
                        if isinstance(waited_tray, dict):
                            tray = waited_tray
                            pocket_id = tray.get("selected_empty_pocket_id")
                            pocket = next(
                                (item for item in tray.get("pockets", [])
                                 if int(item["id"]) == int(pocket_id)),
                                None,
                            ) if pocket_id is not None else None
                            if pocket_id is not None and pocket is not None and pocket.get("status") == "EMPTY":
                                break
                    _node(config, state, task_id, "TRAY_UNAVAILABLE", cycle=cycle + 1, reason="没有可用 EMPTY 穴位", attempt=tray_attempt + 1)
                    raise RuntimeError("托盘没有可靠的 EMPTY 穴位")
                pocket = next((item for item in tray.get("pockets", []) if int(item["id"]) == int(pocket_id)), None)
                if pocket is None or pocket.get("status") != "EMPTY":
                    _node(config, state, task_id, "TRAY_RECHECK", cycle=cycle + 1, pocket_id=int(pocket_id), attempt=tray_attempt + 1)
                    raise RuntimeError("托盘返回的放置穴位不是 EMPTY")
                break
            except Exception as exc:
                last_tray_error = exc
                state["recovery_count"] += 1
                state["last_error"] = str(exc)
                state["last_recovery"] = str(exc)
                if _is_robot_fault(exc):
                    _invalidate_arm_session(arm)
                    _node(
                        config, state, task_id, "ROBOT_RECOVERY",
                        cycle=cycle + 1, reason=str(exc),
                    )
                    raise RuntimeError(
                        f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                    ) from exc
                if tray_attempt + 1 < tray_attempts:
                    _node(
                        config,
                        state,
                        task_id,
                        "TRAY_RETRY",
                        cycle=cycle + 1,
                        attempt=tray_attempt + 2,
                        reason=str(exc),
                    )
                    continue
                state["unplaced_count"] += 1
                # Deliberately do not move to pick_photo or any legacy fixed
                # drop point here.  The arm remains at tray_photo with the
                # object held, so the error describes the real physical state.
                raise RuntimeError(f"托盘识别失败，未执行固定点投放: {exc}") from exc
        if pocket is None or tray is None:
            # Defensive guard for type checkers and unexpected empty loops.
            raise RuntimeError(f"托盘识别失败，未执行固定点投放: {last_tray_error or '没有有效结果'}")

        _node(config, state, task_id, "PLACING", cycle=cycle + 1, pocket_id=int(pocket_id))
        _check_cancel_requested(state)
        if not config["simulate"]:
            try:
                placement = _execute_place_motion(config, arm, pocket, tray, grasp)
                # The release command completed successfully.  This is only a
                # provisional update; the fresh verification frame below is
                # authoritative about whether the pocket is physically full.
                state["carried_object"] = None
                occupied_ids.add(int(pocket_id))
                state["tray_yaw"] = placement["tray_yaw"]
                state["place_rz"] = placement["place_rz"]
                state["last_place"] = placement
            except Exception as exc:
                state["recovery_count"] += 1
                state["last_error"] = str(exc)
                state["last_recovery"] = str(exc)
                if _is_robot_fault(exc):
                    _invalidate_arm_session(arm)
                    _node(
                        config, state, task_id, "ROBOT_RECOVERY",
                        cycle=cycle + 1, reason=str(exc),
                    )
                    raise RuntimeError(
                        f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                    ) from exc
                _node(config, state, task_id, "PLACE_RETRY", cycle=cycle + 1, pocket_id=int(pocket_id), reason=str(exc))
                _recover_to_photo_only(config, arm, "place_retry")
                state["unplaced_count"] += 1
                raise RuntimeError(f"穴位放置动作失败，未执行固定点投放: {exc}") from exc
        else:
            occupied_ids.add(int(pocket_id))
            # Exercise the same geometry and gripper-opening calculation in
            # simulation so previews cannot diverge from the real path.
            placement = _execute_place_motion(config, arm, pocket, tray, grasp)
            state["carried_object"] = None
            state["tray_yaw"] = placement["tray_yaw"]
            state["place_rz"] = placement["place_rz"]
            state["last_place"] = placement

        _node(config, state, task_id, "PLACE_VERIFY", cycle=cycle + 1, pocket_id=int(pocket_id))
        if not config["simulate"]:
            try:
                move_to_pose(arm, tray_pose)
                time.sleep(float(config["motion"].get("settle_after_move_s", 0.8)))
                verify_capture_pose = _actual_capture_pose(config, arm, tray_pose)
                state["capture_pose"] = verify_capture_pose
                verify_snapshot = _take_snapshot(config, verify_capture_pose, "tray_verify")
                verify = analyze_aruco_tray(
                    config["camera"], verify_snapshot["snapshot_id"]
                )
                state["snapshot_id"] = verify_snapshot.get("snapshot_id")
                state["snapshot_purpose"] = "tray_verify"
                state["vision_result"] = verify
                state["last_tray_result"] = dict(verify)
                state["last_tray_snapshot_id"] = verify_snapshot.get("snapshot_id")
                state["last_tray_snapshot_purpose"] = "tray_verify"
                verify_overlay = verify.get("overlay_url")
                if isinstance(verify_overlay, str) and verify_overlay.startswith("/"):
                    verify_overlay = str(config["camera"].get("base_url", "")).rstrip("/") + verify_overlay
                state["overlay_url"] = verify_overlay
                state["last_tray_overlay_url"] = verify_overlay
            except Exception as exc:
                state["recovery_count"] += 1
                state["last_error"] = str(exc)
                state["last_recovery"] = str(exc)
                if _is_robot_fault(exc):
                    _invalidate_arm_session(arm)
                    _node(
                        config, state, task_id, "ROBOT_RECOVERY",
                        cycle=cycle + 1, reason=str(exc),
                    )
                    raise RuntimeError(
                        f"机械臂安全状态异常，已停止重复运动并等待自动重连: {exc}"
                    ) from exc
                _node(config, state, task_id, "PLACE_RECHECK", cycle=cycle + 1, pocket_id=int(pocket_id), reason=str(exc))
                _best_effort_move(arm, config["poses"]["pick_photo"], "place_verify_retry")
                continue
        else:
            verify = simulated_tray(occupied_ids)
        observed_occupied = {
            int(value) for value in (verify.get("occupied_pocket_ids") or [])
        }
        occupied_ids.clear()
        occupied_ids.update(observed_occupied)
        verified = next((item for item in verify["pockets"] if int(item["id"]) == int(pocket_id)), None)
        if not verified or verified.get("status") != "OCCUPIED":
            # A missed visual confirmation is not a fatal task error.  The
            # object has already been released; return to the pick photo pose
            # and let the next observation decide whether work remains.
            state["placement_uncertain_count"] += 1
            _node(config, state, task_id, "PLACE_RECHECK", cycle=cycle + 1, pocket_id=int(pocket_id), observed_status=(verified or {}).get("status", "UNKNOWN"))
            _best_effort_move(arm, config["poses"]["pick_photo"], "place_recheck")
            continue
        state["placed_count"] += 1
        state["carried_object"] = None

    raise RuntimeError(f"达到单任务最大循环次数 {max_cycles}，仍未确认桌面清空")


def poll_once(config: dict[str, Any], state: dict[str, Any], arm: dict[str, Any]) -> bool:
    tms = config["tms"]
    # Task polling can remain frequent, but the device heartbeat should use
    # the configured interval.  Sending one heartbeat on every poll (usually
    # every two seconds) unnecessarily loads TMS and makes a slow heartbeat
    # more likely to take down the worker.
    now = time.time()
    heartbeat_interval = max(1.0, float(config.get("heartbeat_interval_s", 15.0)))
    last_heartbeat = state.get("last_heartbeat")
    if last_heartbeat is None or now - float(last_heartbeat) >= heartbeat_interval:
        tms_heartbeat(tms)
        state["last_heartbeat"] = now
        if state.get("status") in {"WAITING_TMS", "DEGRADED"}:
            state["last_error"] = None
    next_recovery = float(state.get("next_robot_recovery_at") or 0.0)
    if state.get("status") == "RECOVERING" and now < next_recovery:
        return False
    # A motion/safety fault invalidates the SDK socket, but it must not leave
    # the worker permanently disconnected while the robot itself is reachable.
    # Reconnect only through connect_arm(), which re-enters the controller
    # system and verifies that the emergency-stop reason is clear; no motion
    # or gripper command is sent until that preflight succeeds.
    if not arm.get("connected"):
        state["status"] = "WAITING_ARM"
        try:
            connect_arm(arm)
            state.update({"status": "IDLE", "last_error": None, "next_robot_recovery_at": 0.0})
            LOG.info("机械臂 SDK 会话已恢复，继续轮询任务")
        except Exception as exc:
            interval = max(1.0, float(config.get("robot_recovery_interval_s", 5.0)))
            state["last_error"] = str(exc)
            state["next_robot_recovery_at"] = now + interval
            LOG.warning("机械臂尚未恢复，%ss 后重试连接: %s", interval, exc)
            return False
    device_id = str(tms["device_id"])
    task = next(
        (item for item in tms_running(tms) if first_running_subtask(item, device_id)),
        None,
    )
    resuming = task is not None
    if task is None:
        task = next(
            (item for item in tms_pending(tms) if first_pending_subtask(item, device_id)),
            None,
        )
    if task is None:
        state["status"] = "IDLE"; return False
    subtask = (
        first_running_subtask(task, device_id)
        if resuming
        else first_pending_subtask(task, device_id)
    )
    task_id, seq = str(task["id"]), int(subtask["seq"])
    try:
        if resuming:
            state.update({"status": "RECOVERING", "last_task_id": task_id})
            LOG.warning(
                "Worker 重启后接回 TMS 运行中任务 task=%s subtask=%s",
                task_id,
                seq,
            )
        else:
            tms_claim(tms, task_id, seq); tms_start(tms, task_id, seq)
        result = run_task(config, task, state, arm)
        _check_cancel_requested(state)
        tms_complete(tms, task_id, seq)
        state.setdefault("task_retry_counts", {}).pop(task_id, None)
        return bool(result["success"])
    except TaskCancelled as exc:
        # TMS is already marked CANCELLED by the Agent.  Do not report a
        # completion/failure or automatically retry it; leave any carried
        # object marker intact so the next task still performs its safety
        # check before opening the gripper.
        state.update({
            "status": "IDLE",
            "task_id": None,
            "node": "TASK_CANCELLED",
            "last_error": None,
            "cancel_requested": False,
            "tray_space_waiting": False,
            "tray_space_release_requested": False,
        })
        try:
            _node(config, state, task_id, "TASK_CANCELLED", reason=str(exc))
        except Exception:
            LOG.debug("取消任务节点回写失败", exc_info=True)
        LOG.info("task=%s 已按 TMS 取消请求停止: %s", task_id, exc)
        return False
    except Exception as exc:
        state.update({"status": "ERROR", "task_id": None, "last_error": str(exc)})
        # A lost SDK session must not be reused by the next automatic TMS
        # retry.  Mark only likely robot-side failures disconnected; ordinary
        # TMS HTTP errors can keep the live arm session intact.
        error_text = str(exc)
        robot_fault = _is_robot_fault(exc) or any(
            token in error_text for token in ("TCP", "movel", "运动", "连接")
        )
        if robot_fault:
            _invalidate_arm_session(arm)

        # Physical safety faults are different from a failed vision attempt:
        # retrying the motion immediately can repeat the collision.  Return
        # the TMS item to PENDING, keep the worker alive, and let the next
        # polling pass reconnect only after connect_arm's estop preflight is
        # clear.  This branch intentionally has no small retry ceiling; a
        # human may need to release the physical stop, but the Agent/TMS flow
        # should continue by itself once the device is safe again.
        if robot_fault:
            try:
                tms_fail(tms, task_id, seq, str(exc))
                tms_retry(tms, task_id)
                state.update({
                    "status": "RECOVERING",
                    "last_error": f"{exc}；已暂停运动，等待机械臂安全状态清除后自动重连",
                    "last_recovery": str(exc),
                    "next_robot_recovery_at": time.time() + max(
                        1.0, float(config.get("robot_recovery_interval_s", 5.0))
                    ),
                })
                _node(
                    config, state, task_id, "ROBOT_RECOVERY_WAIT",
                    reason=str(exc),
                )
                LOG.warning(
                    "task=%s 检测到机械臂安全故障，已回退 TMS 待执行并等待自动重连: %s",
                    task_id, exc,
                )
            except Exception:
                LOG.exception("机械臂安全故障回退 TMS 失败")
            return False
        retry_counts = state.setdefault("task_retry_counts", {})
        retry_count = int(retry_counts.get(task_id, 0))
        max_retries = max(0, int(config.get("max_task_retries", 2)))
        try:
            tms_fail(tms, task_id, seq, str(exc))
            if retry_count < max_retries:
                retry_counts[task_id] = retry_count + 1
                tms_retry(tms, task_id)
                state.update({
                    "status": "RECOVERING",
                    "last_error": f"{exc}；已自动安排第 {retry_count + 1} 次重试",
                })
                LOG.warning(
                    "task=%s 执行异常，已自动重置任务重试 %s/%s: %s",
                    task_id, retry_count + 1, max_retries, exc,
                )
                return False
        except Exception:
            LOG.exception("TMS 失败状态回写失败")
        return False


def build_runtime(config: dict[str, Any]) -> tuple[dict[str, Any], dict[str, Any]]:
    arm = make_arm("arm", config["arm"]["ip"], simulate=config["simulate"], allow_motion=config["allow_motion"], motion=config.get("motion"))
    return initial_state(config), arm


def main() -> None:
    parser = argparse.ArgumentParser(description="10.88 单臂整理 Worker")
    parser.add_argument("--config", default=str(Path(__file__).with_name("config.example.json")))
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--offline-sim", action="store_true")
    parser.add_argument("--force-simulate", action="store_true", help="保留 TMS 链路但禁止所有真机动作")
    args = parser.parse_args()
    logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
    config = load_config(args.config)
    if args.force_simulate:
        config["simulate"] = True
        config["allow_motion"] = False
    state, arm = build_runtime(config)
    if args.offline_sim:
        config["simulate"] = True; arm["simulate"] = True
        task = {"id": "offline-task", "device_id": "offline-device", "subtasks": [{"seq": 0, "status": "pending", "device_id": "offline-device"}]}
        print(json.dumps(run_task(config, task, state, arm), ensure_ascii=False, indent=2)); return

    # Start the local status endpoint before waiting for external services.
    # This keeps /health and /api/status available while TMS or the arm is
    # temporarily offline, so the process remains observable instead of
    # appearing to have died.
    try:
        from status_server import create_app
        app = create_app(state, arm, config.get("poses", {}))
        threading.Thread(target=lambda: app.run(host=config.get("status_host", "192.168.10.243"), port=int(config.get("status_port", 8500)), threaded=True, use_reloader=False), daemon=True).start()
    except ImportError:
        LOG.warning("未安装 Flask，跳过 8500 状态服务")

    state["status"] = "WAITING_TMS"
    while True:
        try:
            tms_login(config["tms"])
            resolve_device_id(config["tms"])
            break
        except Exception as exc:
            state["last_error"] = str(exc)
            LOG.warning("等待 TMS 就绪，稍后重试: %s", exc)
            time.sleep(min(30.0, max(2.0, float(config.get("poll_interval_s", 2.0)))))

    state["status"] = "WAITING_ARM"
    while True:
        try:
            connect_arm(arm)
            break
        except Exception as exc:
            state["last_error"] = str(exc)
            LOG.warning("等待机械臂 %s 就绪，稍后重试: %s", arm.get("ip"), exc)
            time.sleep(min(30.0, max(2.0, float(config.get("poll_interval_s", 2.0)))))

    state.update({"status": "IDLE", "last_error": None})

    loop_error_streak = 0
    while True:
        try:
            poll_once(config, state, arm)
            if loop_error_streak:
                LOG.info("Worker 外部服务已恢复，继续轮询任务")
            loop_error_streak = 0
        except KeyboardInterrupt:
            raise
        except Exception as exc:
            # A transient TMS/camera/network failure must not terminate the
            # worker.  Keep the process and status endpoint alive, then retry
            # with bounded exponential backoff to avoid a busy retry loop.
            loop_error_streak += 1
            state.update({"status": "WAITING_TMS", "task_id": None, "last_error": str(exc)})
            delay = min(30.0, max(2.0, float(config.get("poll_interval_s", 2.0)) * (2 ** min(loop_error_streak - 1, 4))))
            LOG.warning("Worker 轮询异常（第 %s 次），%ss 后继续运行: %s", loop_error_streak, delay, exc)
            time.sleep(delay)
            continue
        if args.once: return
        time.sleep(float(config["poll_interval_s"]))


if __name__ == "__main__":
    main()
