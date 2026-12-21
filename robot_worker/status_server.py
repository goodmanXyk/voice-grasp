"""Minimal local status API for the worker (port 8500 by default)."""

from __future__ import annotations

from typing import Any
import time

import threading

from flask import Flask, jsonify, request

try:
    from .robot_adapter import gripper_amplitude, move_to_pose, read_arm_status, set_gripper
except ImportError:  # direct worker.py execution
    from robot_adapter import gripper_amplitude, move_to_pose, read_arm_status, set_gripper


def create_app(
    state: dict[str, Any],
    arm: dict[str, Any],
    fixed_poses: dict[str, dict[str, Any]] | None = None,
) -> Flask:
    app = Flask(__name__)
    control_lock = threading.Lock()
    fixed_poses = dict(fixed_poses or {})

    # ``home``/``initial`` are user-facing aliases for the configured pick
    # observation pose.  No new physical coordinates are invented here.
    if "pick_photo" in fixed_poses:
        fixed_poses.setdefault("home", fixed_poses["pick_photo"])
        fixed_poses.setdefault("initial", fixed_poses["pick_photo"])

    @app.get("/health")
    def health():
        healthy = state.get("status") in {"IDLE", "RUNNING", "WAITING_TRAY_SPACE"} and bool(arm.get("connected"))
        payload = {
            "status": "ok" if healthy else "degraded",
            "worker": dict(state),
            "arm": {key: value for key, value in arm.items() if key != "robot"},
        }
        return jsonify(payload), (200 if healthy else 503)

    @app.get("/api/status")
    def status():
        arm_public = {key: value for key, value in arm.items() if key != "robot"}
        try:
            arm_public["live"] = read_arm_status(arm) if arm.get("connected") else None
        except Exception as exc:
            # A Lebai SDK background task can close its socket while the
            # Python worker is still alive.  Do not advertise a stale
            # ``connected=true`` state: marking the session disconnected
            # makes the next task pass through connect_arm() and its normal
            # safety preflight instead of attempting motion on a dead handle.
            arm["connected"] = False
            arm_public["live_error"] = str(exc)
        return jsonify({"worker": dict(state), "arm": arm_public})

    @app.post("/api/control/gripper")
    def control_gripper():
        """Execute an explicit Agent gripper command while the worker is idle."""
        payload = request.get_json(silent=True) or {}
        try:
            position = int(payload.get("position"))
            force = int(payload.get("force", 30))
        except (TypeError, ValueError):
            return jsonify({"success": False, "error": "position 必须是 0-100 的整数"}), 400
        if not 0 <= position <= 100:
            return jsonify({"success": False, "error": "position 必须在 0-100 之间"}), 400
        if state.get("status") not in {"IDLE", "ERROR", "DEGRADED"}:
            return jsonify({"success": False, "error": "机械臂正在执行任务，暂不接受夹爪控制"}), 409
        if not arm.get("connected"):
            return jsonify({"success": False, "error": "机械臂当前未连接"}), 503
        with control_lock:
            try:
                motion = arm.get("motion") if isinstance(arm.get("motion"), dict) else {}
                # Manual controls use the same force as the physical task
                # unless the caller explicitly supplies another valid value.
                if "force" not in payload:
                    force = int(motion.get("gripper_force", 75))
                force = max(1, min(100, force))
                action_id = set_gripper(arm, position=position, force=force)

                # Lebai's set_claw() is asynchronous.  Returning HTTP 200
                # immediately only confirms that the RPC was accepted; it
                # does not prove that the fingers reached the requested
                # opening.  Poll the real amplitude before acknowledging the
                # command so the Agent cannot claim a false open/close.
                tolerance = max(1.0, float(motion.get("gripper_control_tolerance", 5.0)))
                timeout_s = max(0.5, float(motion.get("gripper_control_timeout_s", 6.0)))
                observed = None
                verified = False
                deadline = time.monotonic() + timeout_s
                while time.monotonic() < deadline:
                    try:
                        observed = float(gripper_amplitude(arm))
                    except Exception as exc:
                        state["last_control"] = {
                            "type": "gripper", "position": position,
                            "force": force, "action_id": action_id,
                            "verified": False, "error": str(exc),
                        }
                        return jsonify({
                            "success": False,
                            "error": f"夹爪命令已发送，但读取实时开度失败：{exc}",
                            "action_id": action_id, "position": position,
                            "force": force, "observed_amplitude": None,
                            "verified": False,
                        }), 502
                    if position == 100:
                        verified = observed >= position - tolerance
                    elif position == 0:
                        verified = observed <= position + tolerance
                    else:
                        verified = abs(observed - position) <= tolerance
                    if verified:
                        break
                    time.sleep(0.12)

                state["last_control"] = {
                    "type": "gripper", "position": position,
                    "force": force, "action_id": action_id,
                    "observed_amplitude": observed, "verified": verified,
                }
                if not verified:
                    return jsonify({
                        "success": False,
                        "error": (
                            f"夹爪命令已发送，但开度未到位：目标 {position}，"
                            f"当前 {observed if observed is not None else '未知'}"
                        ),
                        "action_id": action_id, "position": position,
                        "force": force, "observed_amplitude": observed,
                        "verified": False,
                    }), 502
                return jsonify({
                    "success": True, "action_id": action_id,
                    "position": position, "force": force,
                    "observed_amplitude": observed, "verified": True,
                })
            except Exception as exc:
                return jsonify({"success": False, "error": str(exc)}), 502

    @app.post("/api/control/move")
    def control_move():
        """Move to one of the explicitly configured observation points.

        Agent control is intentionally name-based: arbitrary user-supplied
        coordinates are not accepted by this endpoint.  This keeps manual
        exhibition commands aligned with the same poses used by the worker.
        """
        payload = request.get_json(silent=True) or {}
        point = str(payload.get("point") or payload.get("name") or "").strip().lower()
        if point not in fixed_poses:
            available = sorted({name for name in fixed_poses if name not in {"initial", "home"}})
            return jsonify({
                "success": False,
                "error": f"未知固定点位 {point or '(空)'}，可用点位：{', '.join(available) or '无'}",
            }), 400
        if state.get("status") not in {"IDLE", "ERROR", "DEGRADED"}:
            return jsonify({"success": False, "error": "机械臂正在执行任务，暂不接受点位控制"}), 409
        if not arm.get("connected"):
            return jsonify({"success": False, "error": "机械臂当前未连接"}), 503
        pose = dict(fixed_poses[point])
        with control_lock:
            try:
                action_id = move_to_pose(arm, pose)
                state["last_control"] = {
                    "type": "move",
                    "point": point,
                    "pose": pose,
                    "action_id": action_id,
                }
                return jsonify({"success": True, "action_id": action_id, "point": point, "pose": pose})
            except Exception as exc:
                state["last_control"] = {"type": "move", "point": point, "pose": pose, "error": str(exc)}
                return jsonify({"success": False, "point": point, "pose": pose, "error": str(exc)}), 502

    @app.post("/api/control/tray-space-released")
    def tray_space_released():
        """Notify a running task that the operator freed tray pockets."""
        worker_status = state.get("status")
        if worker_status not in {"RUNNING", "WAITING_TRAY_SPACE"}:
            return jsonify({"success": False, "error": "当前没有正在执行的托盘整理任务"}), 409
        state["tray_space_release_requested"] = True
        queued = worker_status == "RUNNING" and not state.get("tray_space_waiting")
        return jsonify({
            "success": True,
            "queued": queued,
            "message": (
                "已收到托盘穴位释放通知；Worker 进入托盘空穴等待时将立即复核。"
                if queued else
                "已收到托盘穴位释放通知，Worker 将前往托盘拍照位复核。"
            ),
        })

    @app.post("/api/control/cancel-task")
    def cancel_task():
        """Request a running worker loop to stop after the current safe step."""
        payload = request.get_json(silent=True) or {}
        requested_id = str(payload.get("task_id") or "").strip()
        current_id = str(state.get("task_id") or "").strip()
        if requested_id and current_id and requested_id != current_id:
            return jsonify({
                "success": False,
                "error": f"Worker 当前任务为 {current_id}，不是 {requested_id}",
            }), 409
        if not current_id:
            return jsonify({"success": True, "queued": False, "message": "Worker 当前没有运行中的任务"})
        state["cancel_requested"] = True
        state["cancel_reason"] = "TMS 任务已由 Agent 取消"
        return jsonify({"success": True, "queued": True, "task_id": current_id})

    return app
