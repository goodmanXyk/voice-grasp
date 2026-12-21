"""RealSense RGB-D snapshots and ArUco-led tray vision service."""

from __future__ import annotations

import json
import io
import sys
import threading
import time
import uuid
from datetime import datetime
from pathlib import Path
from typing import Any

import cv2
import numpy as np
import pyrealsense2 as rs
from flask import Flask, Response, jsonify, render_template, request

# Resolve shared geometry helpers next to this server explicitly.
HERE = Path(__file__).resolve().parent
if str(HERE) not in sys.path:
    sys.path.insert(0, str(HERE))

from vision_common import VisionError, read_json, resolve_path
from aruco_tray_vision import analyze_aruco_tray_snapshot


CONFIG = read_json(HERE / "camera_config.json")
SERVER = CONFIG["server"]
STREAM = CONFIG["stream"]
CAMERAS = CONFIG["cameras"]
HANDEYE_PATH = resolve_path(CONFIG["handeye_file"])


def load_handeye() -> dict[str, Any]:
    """Read the shared hand-eye file for every vision request.

    Both tray vision and grasp vision use this same file.  Loading it at request time
    means a refreshed calibration is applied consistently without leaving one
    long-running service on an older in-memory matrix.
    """
    return read_json(HANDEYE_PATH)

# Use a condition per camera so MJPEG clients can wait for a genuinely new
# captured frame instead of repeatedly streaming the same JPEG in a tight loop.
camera_locks = {name: threading.Condition() for name in CAMERAS}
camera_states: dict[str, dict[str, Any]] = {
    name: {
        "running": False,
        "frame_number": None,
        "captured_at": None,
        "received_monotonic": None,
        "color": None,
        "depth": None,
        "jpeg": None,
        "depth_jpeg": None,
        "intrinsics": None,
        "depth_scale_m": None,
        "device_serial": None,
        "device_name": None,
        "firmware_version": None,
        "serial_matches_config": None,
        "attached_serials": [],
        "error": None,
        "error_count": 0,
        "reconnect_count": 0,
    }
    for name in CAMERAS
}
snapshots: dict[str, dict[str, Any]] = {}
snapshot_lock = threading.Lock()
aruco_tray_overlays: dict[str, bytes] = {}
threads_started = False

app = Flask(__name__)


def now_iso() -> str:
    return datetime.now().astimezone().isoformat(timespec="milliseconds")


def intrinsics_json(profile: Any) -> dict[str, Any]:
    intr = profile.as_video_stream_profile().get_intrinsics()
    return {
        "width": int(intr.width),
        "height": int(intr.height),
        "fx": float(intr.fx),
        "fy": float(intr.fy),
        "ppx": float(intr.ppx),
        "ppy": float(intr.ppy),
        "model": str(intr.model),
        "coeffs": [float(value) for value in intr.coeffs],
    }


def set_camera_error(name: str, message: str) -> None:
    with camera_locks[name]:
        state = camera_states[name]
        state["running"] = False
        state["error"] = message
        state["error_count"] += 1


def list_camera_serials() -> list[str]:
    """Enumerate serial numbers of the RealSense devices that are attached.

    The demo host has two D435 units plugged in, so every open has to name the
    device it wants instead of trusting the SDK's default order.
    """
    serials: list[str] = []
    for device in rs.context().query_devices():
        try:
            serials.append(str(device.get_info(rs.camera_info.serial_number)))
        except Exception:  # a device that is still booting may not answer yet
            continue
    return serials


def ensure_camera_serial(name: str, serial: str, attached: list[str]) -> None:
    """Refuse to stream when the configured serial is not attached.

    ``rs.pipeline`` would otherwise fall back to whichever device it finds,
    which silently invalidates the hand-eye matrix and every tray coordinate.
    """
    if serial not in attached:
        raise RuntimeError(
            f"{name} 相机序列号 {serial} 未连接；当前可用序列号：{attached or '无'}"
        )


def configure_color_sensor(sensor: Any) -> None:
    """Apply the configured RealSense color controls after every reconnect.

    The camera can retain stale UVC values between processes.  In particular,
    a manually fixed white balance made the green work surface look yellow
    after the RGB/BGR conversion.  Applying these controls at stream startup
    keeps the live JPEG, grasp vision input and tray input colour-consistent.
    """
    controls = STREAM.get("color_controls", {})

    def set_option(option_name: str, value: Any) -> None:
        option = getattr(rs.option, option_name, None)
        if option is None or not sensor.supports(option):
            return
        try:
            sensor.set_option(option, float(value))
        except Exception:
            # A device/firmware may expose an option but reject it while the
            # stream is warming up.  Colour capture must remain available.
            return

    if controls.get("auto_exposure", True):
        set_option("enable_auto_exposure", 1)
    else:
        set_option("enable_auto_exposure", 0)
        if "exposure" in controls:
            set_option("exposure", controls["exposure"])
        if "gain" in controls:
            set_option("gain", controls["gain"])

    if controls.get("auto_white_balance", True):
        set_option("enable_auto_white_balance", 1)
    else:
        set_option("enable_auto_white_balance", 0)
        if "white_balance" in controls:
            set_option("white_balance", controls["white_balance"])

    # These controls are optional; when supplied they make the correction
    # reproducible without changing the normal auto exposure/white-balance
    # behaviour above.
    for option_name in ("brightness", "contrast", "saturation", "gamma", "hue"):
        if option_name in controls:
            set_option(option_name, controls[option_name])


def capture_camera(name: str, serial: str) -> None:
    width = int(STREAM.get("width", 640))
    height = int(STREAM.get("height", 480))
    fps = int(STREAM.get("fps", 30))
    quality = int(STREAM.get("jpeg_quality", 82))
    reconnect_delay = float(SERVER.get("reconnect_after_seconds", 3))
    while True:
        pipeline = rs.pipeline()
        rs_config = rs.config()
        started = False
        try:
            # Two D435 units are attached on this host (254522074535 and
            # 254522074364).  Resolve the configured serial before opening and
            # afterwards confirm the device that really started.
            attached = list_camera_serials()
            ensure_camera_serial(name, serial, attached)
            rs_config.enable_device(str(serial))
            rs_config.enable_stream(rs.stream.color, width, height, rs.format.bgr8, fps)
            rs_config.enable_stream(rs.stream.depth, width, height, rs.format.z16, fps)
            profile = pipeline.start(rs_config)
            started = True
            device = profile.get_device()
            actual_serial = str(device.get_info(rs.camera_info.serial_number))
            device_name = str(device.get_info(rs.camera_info.name))
            firmware_version = str(device.get_info(rs.camera_info.firmware_version))
            if actual_serial != serial:
                with camera_locks[name]:
                    camera_states[name].update(
                        {
                            "device_serial": actual_serial,
                            "serial_matches_config": False,
                        }
                    )
                raise RuntimeError(
                    f"{name} 实际打开的相机序列号 {actual_serial} 与配置 {serial} 不一致"
                )
            align = rs.align(rs.stream.color)
            configure_color_sensor(device.first_color_sensor())
            depth_scale = float(device.first_depth_sensor().get_depth_scale())
            intrinsics = intrinsics_json(profile.get_stream(rs.stream.color))
            with camera_locks[name]:
                camera_states[name].update(
                    {
                        "running": True,
                        "intrinsics": intrinsics,
                        "depth_scale_m": depth_scale,
                        "device_serial": actual_serial,
                        "device_name": device_name,
                        "firmware_version": firmware_version,
                        "serial_matches_config": True,
                        "attached_serials": attached,
                        "error": None,
                    }
                )
            while True:
                frames = align.process(pipeline.wait_for_frames(timeout_ms=5000))
                color_frame = frames.get_color_frame()
                depth_frame = frames.get_depth_frame()
                if not color_frame or not depth_frame:
                    continue
                color_raw = np.asanyarray(color_frame.get_data()).copy()
                # Keep every downstream consumer in one canonical BGR format
                # (OpenCV/JPEG).  The current D435 stream is delivered with
                # RGB channel order on this host, so convert it once here;
                # the grasp vision converts the canonical BGR snapshot to RGB itself.
                if str(STREAM.get("color_input_order", "bgr")).lower() == "rgb":
                    color = cv2.cvtColor(color_raw, cv2.COLOR_RGB2BGR)
                else:
                    color = color_raw
                depth = np.asanyarray(depth_frame.get_data()).copy()
                ok, encoded = cv2.imencode(
                    ".jpg", color, [cv2.IMWRITE_JPEG_QUALITY, quality]
                )
                if not ok:
                    continue
                depth_m = depth.astype(np.float32) * depth_scale
                depth_norm = np.clip((depth_m - 0.20) / 1.30, 0.0, 1.0)
                depth_gray = np.rint((1.0 - depth_norm) * 255.0).astype(np.uint8)
                depth_color = cv2.applyColorMap(depth_gray, cv2.COLORMAP_TURBO)
                depth_color[depth == 0] = 0
                depth_ok, depth_encoded = cv2.imencode(
                    ".jpg", depth_color, [cv2.IMWRITE_JPEG_QUALITY, quality]
                )
                if not depth_ok:
                    continue
                with camera_locks[name]:
                    camera_states[name].update(
                        {
                            "running": True,
                            "frame_number": int(color_frame.get_frame_number()),
                            "captured_at": now_iso(),
                            "received_monotonic": time.monotonic(),
                            "color": color,
                            "depth": depth,
                            "jpeg": encoded.tobytes(),
                            "depth_jpeg": depth_encoded.tobytes(),
                            "error": None,
                        }
                    )
                    camera_locks[name].notify_all()
        except Exception as exc:
            set_camera_error(name, str(exc))
        finally:
            if started:
                try:
                    pipeline.stop()
                except Exception:
                    pass
            with camera_locks[name]:
                camera_states[name]["reconnect_count"] += 1
            time.sleep(reconnect_delay)


def start_camera_threads() -> None:
    global threads_started
    if threads_started:
        return
    threads_started = True
    for name, info in CAMERAS.items():
        thread = threading.Thread(
            target=capture_camera,
            args=(name, str(info["serial"])),
            daemon=True,
            name=f"camera-{name}",
        )
        thread.start()


def camera_metadata(name: str) -> dict[str, Any]:
    info = CAMERAS[name]
    with camera_locks[name]:
        state = camera_states[name]
        age = (
            None
            if state["received_monotonic"] is None
            else max(0.0, time.monotonic() - state["received_monotonic"])
        )
        return {
            "camera": name,
            "role": info["role"],
            "serial": str(info["serial"]),
            "robot_ip": info["robot_ip"],
            "color_format": "BGR (canonical)",
            "color_input_order": str(STREAM.get("color_input_order", "bgr")).upper(),
            "running": bool(state["running"]),
            "frame_number": state["frame_number"],
            "captured_at": state["captured_at"],
            "seconds_since_last_frame": None if age is None else round(age, 3),
            "intrinsics": state["intrinsics"],
            "depth_scale_m": state["depth_scale_m"],
            "device_serial": state["device_serial"],
            "device_name": state["device_name"],
            "firmware_version": state["firmware_version"],
            "serial_matches_config": state["serial_matches_config"],
            "attached_serial_numbers": list(state["attached_serials"]),
            "error": state["error"],
            "error_count": int(state["error_count"]),
            "reconnect_count": int(state["reconnect_count"]),
        }


def error_response(code: str, message: str, status: int, details: Any = None):
    return (
        jsonify(
            {
                "success": False,
                "error": {
                    "code": code,
                    "message": message,
                    "retryable": status >= 500 or code.startswith("TRAY_"),
                    "details": details or {},
                },
            }
        ),
        status,
    )


def validate_camera(name: str):
    if name not in CAMERAS:
        return error_response("CAMERA_NOT_FOUND", f"未知相机角色: {name}", 404)
    return None


def freeze_snapshot(name: str, payload: dict[str, Any]) -> dict[str, Any]:
    robot_pose = payload.get("robot_pose")
    required_pose = ("x", "y", "z", "rx", "ry", "rz")
    if not isinstance(robot_pose, dict) or any(key not in robot_pose for key in required_pose):
        raise VisionError(
            "ROBOT_POSE_REQUIRED",
            "眼在手快照必须包含完整 robot_pose: x/y/z/rx/ry/rz",
        )
    with camera_locks[name]:
        state = camera_states[name]
        if state["color"] is None or state["depth"] is None:
            raise VisionError("CAMERA_NOT_READY", f"{name} 相机尚无可用 RGB-D 帧")
        snapshot_id = str(uuid.uuid4())
        snapshot = {
            "snapshot_id": snapshot_id,
            "request_id": str(payload.get("request_id") or uuid.uuid4()),
            "purpose": str(payload.get("purpose") or "unspecified"),
            "camera": name,
            "serial": str(CAMERAS[name]["serial"]),
            "robot_ip": CAMERAS[name]["robot_ip"],
            "frame_number": int(state["frame_number"]),
            "captured_at": state["captured_at"],
            "frozen_at": now_iso(),
            "robot_pose": {key: float(robot_pose[key]) for key in required_pose},
            "intrinsics": dict(state["intrinsics"]),
            "depth_scale_m": float(state["depth_scale_m"]),
            "color": state["color"].copy(),
            "depth": state["depth"].copy(),
        }
    with snapshot_lock:
        snapshots[snapshot_id] = snapshot
        limit = max(1, int(SERVER.get("snapshot_limit", 30)))
        while len(snapshots) > limit:
            oldest = next(iter(snapshots))
            snapshots.pop(oldest, None)
            aruco_tray_overlays.pop(oldest, None)
    return snapshot


def public_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    snapshot_id = snapshot["snapshot_id"]
    return {
        key: value
        for key, value in snapshot.items()
        if key not in {"color", "depth"}
    } | {
        "color_url": f"/api/snapshots/{snapshot_id}/color.jpg",
        "depth_url": f"/api/snapshots/{snapshot_id}/depth.png",
        "rgbd_url": f"/api/snapshots/{snapshot_id}/rgbd.npz",
        "metadata_url": f"/api/snapshots/{snapshot_id}/metadata",
    }


def get_snapshot(snapshot_id: str) -> dict[str, Any] | None:
    with snapshot_lock:
        return snapshots.get(snapshot_id)


def generate_feed(name: str, field: str = "jpeg"):
    last_frame_number = None
    condition = camera_locks[name]
    while True:
        with condition:
            condition.wait_for(
                lambda: camera_states[name]["frame_number"] is not None
                and camera_states[name]["frame_number"] != last_frame_number,
                timeout=1.0,
            )
            frame = camera_states[name][field]
            frame_number = camera_states[name]["frame_number"]
        if frame is None or frame_number is None or frame_number == last_frame_number:
            continue
        last_frame_number = frame_number
        yield b"--frame\r\nContent-Type: image/jpeg\r\n\r\n" + frame + b"\r\n"


@app.get("/")
def index():
    return render_template("index.html", cameras=CAMERAS)


@app.get("/health")
def health():
    metadata = {name: camera_metadata(name) for name in CAMERAS}
    stale_after = float(SERVER.get("stale_after_seconds", 5))
    healthy = all(
        item["running"]
        and item["seconds_since_last_frame"] is not None
        and item["seconds_since_last_frame"] <= stale_after
        for item in metadata.values()
    )
    return jsonify({"status": "ok" if healthy else "degraded", "cameras": metadata}), 200 if healthy else 503


@app.get("/api/cameras")
def api_cameras():
    return jsonify({"cameras": [camera_metadata(name) for name in CAMERAS]})


@app.get("/api/cameras/<name>/latest")
def latest_metadata(name: str):
    invalid = validate_camera(name)
    return invalid or jsonify(camera_metadata(name))


@app.get("/api/cameras/<name>/latest/color.jpg")
def latest_color(name: str):
    """Return one current RGB frame as a static JPEG, never an MJPEG stream."""
    invalid = validate_camera(name)
    if invalid:
        return invalid
    with camera_locks[name]:
        frame = camera_states[name]["jpeg"]
    if frame is None:
        return error_response("CAMERA_NOT_READY", f"{name} 相机尚无可用 RGB 帧", 409)
    return Response(frame, mimetype="image/jpeg", headers={"Cache-Control": "no-store"})


@app.get("/video_feed/<name>")
@app.get("/api/cameras/<name>/stream.mjpg")
def video_feed(name: str):
    invalid = validate_camera(name)
    if invalid:
        return invalid
    return Response(
        generate_feed(name), mimetype="multipart/x-mixed-replace; boundary=frame"
    )


@app.get("/api/cameras/<name>/depth.mjpg")
def depth_feed(name: str):
    invalid = validate_camera(name)
    if invalid:
        return invalid
    return Response(
        generate_feed(name, "depth_jpeg"),
        mimetype="multipart/x-mixed-replace; boundary=frame",
    )


@app.post("/api/cameras/<name>/snapshots")
def create_snapshot(name: str):
    invalid = validate_camera(name)
    if invalid:
        return invalid
    try:
        snapshot = freeze_snapshot(name, request.get_json(silent=True) or {})
        return jsonify(public_snapshot(snapshot)), 201
    except VisionError as exc:
        return error_response(exc.code, str(exc), 409, exc.details)


@app.get("/api/snapshots/<snapshot_id>/metadata")
def snapshot_metadata(snapshot_id: str):
    snapshot = get_snapshot(snapshot_id)
    if snapshot is None:
        return error_response("SNAPSHOT_NOT_FOUND", "快照不存在或已过期", 404)
    return jsonify(public_snapshot(snapshot))


@app.get("/api/snapshots/<snapshot_id>/color.jpg")
def snapshot_color(snapshot_id: str):
    snapshot = get_snapshot(snapshot_id)
    if snapshot is None:
        return error_response("SNAPSHOT_NOT_FOUND", "快照不存在或已过期", 404)
    ok, encoded = cv2.imencode(".jpg", snapshot["color"])
    if not ok:
        return error_response("IMAGE_ENCODE_FAILED", "彩色快照编码失败", 500)
    return Response(encoded.tobytes(), mimetype="image/jpeg")


@app.get("/api/snapshots/<snapshot_id>/depth.png")
def snapshot_depth(snapshot_id: str):
    snapshot = get_snapshot(snapshot_id)
    if snapshot is None:
        return error_response("SNAPSHOT_NOT_FOUND", "快照不存在或已过期", 404)
    ok, encoded = cv2.imencode(".png", snapshot["depth"])
    if not ok:
        return error_response("IMAGE_ENCODE_FAILED", "深度快照编码失败", 500)
    return Response(encoded.tobytes(), mimetype="image/png")


@app.get("/api/snapshots/<snapshot_id>/rgbd.npz")
def snapshot_rgbd(snapshot_id: str):
    snapshot = get_snapshot(snapshot_id)
    if snapshot is None:
        return error_response("SNAPSHOT_NOT_FOUND", "快照不存在或已过期", 404)
    metadata = public_snapshot(snapshot)
    buffer = io.BytesIO()
    np.savez_compressed(
        buffer,
        color_bgr=snapshot["color"],
        depth_raw=snapshot["depth"],
        metadata_json=np.asarray(json.dumps(metadata, ensure_ascii=False)),
    )
    return Response(
        buffer.getvalue(),
        mimetype="application/octet-stream",
        headers={
            "Content-Disposition": f'attachment; filename="{snapshot_id}.npz"'
        },
    )


@app.post("/api/vision/aruco_tray")
def vision_aruco_tray():
    """Locate tray pockets and classify occupancy from ArUco ID visibility."""
    payload = request.get_json(silent=True) or {}
    snapshot_id = str(payload.get("snapshot_id") or "")
    snapshot = get_snapshot(snapshot_id)
    if snapshot is None:
        return error_response("SNAPSHOT_NOT_FOUND", "快照不存在或已过期", 404)

    try:
        result, overlay = analyze_aruco_tray_snapshot(
            snapshot,
            CONFIG.get("aruco_tray", {}),
            load_handeye(),
        )
        ok, encoded = cv2.imencode(".jpg", overlay, [cv2.IMWRITE_JPEG_QUALITY, 90])
        if ok:
            with snapshot_lock:
                aruco_tray_overlays[snapshot_id] = encoded.tobytes()
            result["overlay_url"] = f"/api/vision/aruco_tray/{snapshot_id}/overlay.jpg"
        return jsonify(result)
    except VisionError as exc:
        status = 422 if exc.code.startswith("ARUCO_") else 409
        return error_response(exc.code, str(exc), status, exc.details)
    except Exception as exc:
        return error_response("ARUCO_TRAY_INTERNAL_ERROR", str(exc), 500)


@app.get("/api/vision/aruco_tray/<snapshot_id>/overlay.jpg")
def aruco_tray_overlay(snapshot_id: str):
    with snapshot_lock:
        encoded = aruco_tray_overlays.get(snapshot_id)
    if encoded is None:
        return error_response("ARUCO_TRAY_OVERLAY_NOT_FOUND", "尚未生成 ArUco 托盘识别叠加图", 404)
    return Response(encoded, mimetype="image/jpeg")


if __name__ == "__main__":
    start_camera_threads()
    app.run(
        host=str(SERVER.get("host", "192.168.10.243")),
        port=int(SERVER.get("port", 8000)),
        threaded=True,
        debug=False,
        use_reloader=False,
    )
