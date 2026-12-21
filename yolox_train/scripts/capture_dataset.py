#!/usr/bin/env python
# -*- coding:utf-8 -*-
"""Capture YOLOX training images from the 10.88 D435.

Adapted from ``lebai_yolox_pick/pick/app/capture_dataset.py`` but pinned to
the dongmeng camera serial (``254522074364`` in
``camera_vision/camera_config.json``):

* ``--source service`` (default): pull the live JPEG from the running camera
  service (``http://192.168.10.243:8000``).  The saved frames therefore use
  exactly the same exposure / white balance / BGR / 640x480 pipeline as grasp
  inference, and the script refuses to capture if the service is streaming a
  different device serial.
* ``--source device``: open the RealSense directly with
  ``enable_device(serial)`` when the camera service is stopped, applying the
  same ``color_controls`` from ``camera_config.json``.

Keys: SPACE = save one frame, A = toggle auto-save, Q / ESC = quit.
"""

from __future__ import annotations

import argparse
import json
import re
import time
from pathlib import Path
from typing import Any

import cv2
import numpy as np

TRAIN_ROOT = Path(__file__).resolve().parent.parent
DONGMENG_ROOT = TRAIN_ROOT.parent
CAMERA_CONFIG_PATH = DONGMENG_ROOT / "camera_vision" / "camera_config.json"
DEFAULT_OUTPUT_DIR = TRAIN_ROOT / "dataset" / "JPEGImages"
PARAMS_PATH = TRAIN_ROOT / "dataset" / "capture_params.json"


def load_camera_config() -> dict[str, Any]:
    if not CAMERA_CONFIG_PATH.is_file():
        raise SystemExit(f"找不到相机配置: {CAMERA_CONFIG_PATH}")
    return json.loads(CAMERA_CONFIG_PATH.read_text(encoding="utf-8"))


def camera_entry(config: dict[str, Any], role: str) -> dict[str, Any]:
    cameras = config.get("cameras") or {}
    entry = cameras.get(role)
    if not isinstance(entry, dict):
        raise SystemExit(
            f"camera_config.json 中没有相机角色 {role!r}，可用角色: {list(cameras)}"
        )
    return entry


def next_index(save_dir: Path, prefix: str) -> int:
    """Continue numbering after the highest existing ``<prefix>_NNNN.jpg``."""
    pattern = re.compile(rf"^{re.escape(prefix)}_(\d+)\.jpg$", re.IGNORECASE)
    highest = 0
    if save_dir.is_dir():
        for path in save_dir.iterdir():
            match = pattern.match(path.name)
            if match:
                highest = max(highest, int(match.group(1)))
    return highest + 1


def save_frame(color: np.ndarray, save_dir: Path, prefix: str, index: int) -> str:
    filename = f"{prefix}_{index:04d}.jpg"
    ok = cv2.imwrite(
        str(save_dir / filename), color, [cv2.IMWRITE_JPEG_QUALITY, 95]
    )
    if not ok:
        raise RuntimeError(f"保存图片失败: {save_dir / filename}")
    return filename


class ServiceSource:
    """Live frames from the running camera service (same pipeline as inference)."""

    def __init__(self, base_url: str, role: str, expected_serial: str) -> None:
        import requests

        self.requests = requests
        self.base_url = base_url.rstrip("/")
        self.role = role
        self.session = requests.Session()
        self.info = self._verify_serial(expected_serial)

    def _verify_serial(self, expected_serial: str) -> dict[str, Any]:
        response = self.session.get(f"{self.base_url}/api/cameras", timeout=5)
        response.raise_for_status()
        cameras = response.json().get("cameras") or []
        info = next((item for item in cameras if item.get("camera") == self.role), None)
        if not info:
            raise SystemExit(f"相机服务没有返回角色 {self.role!r} 的状态")
        actual = str(info.get("device_serial") or info.get("serial") or "")
        if actual != expected_serial:
            raise SystemExit(
                f"相机服务当前设备序列号 {actual!r} != 期望 {expected_serial!r}；"
                f"拒绝采集，请检查 camera_config.json 或相机服务状态。"
            )
        if not info.get("running"):
            print("警告: 相机服务报告 running=false，画面可能稍后才可用。")
        return info

    def read(self) -> np.ndarray:
        response = self.session.get(
            f"{self.base_url}/api/cameras/{self.role}/latest/color.jpg",
            params={"_": int(time.time() * 1000)},
            timeout=5,
        )
        if response.status_code != 200:
            raise RuntimeError(
                f"读取相机服务画面失败: HTTP {response.status_code} {response.text[:200]}"
            )
        frame = cv2.imdecode(np.frombuffer(response.content, np.uint8), cv2.IMREAD_COLOR)
        if frame is None:
            raise RuntimeError("相机服务返回的画面无法解码")
        return frame

    def describe(self) -> dict[str, Any]:
        return {
            "source": "camera_service",
            "camera_url": self.base_url,
            "role": self.role,
            "device_serial": self.info.get("device_serial"),
            "device_name": self.info.get("device_name"),
            "firmware_version": self.info.get("firmware_version"),
            "configured_serial": self.info.get("serial"),
        }

    def close(self) -> None:
        self.session.close()


class DeviceSource:
    """Direct RealSense capture (use only when camera service is stopped)."""

    def __init__(
        self,
        serial: str,
        config: dict[str, Any],
        width: int | None = None,
        height: int | None = None,
        fps: int | None = None,
    ) -> None:
        import pyrealsense2 as rs

        context = rs.context()
        available = []
        for device in context.query_devices():
            try:
                available.append(str(device.get_info(rs.camera_info.serial_number)))
            except Exception:
                continue
        if serial not in available:
            raise SystemExit(
                f"找不到序列号为 {serial} 的相机，当前可用序列号: {available or '无'}"
            )
        stream = config.get("stream") or {}
        # yolox_pick captures at 1280x720; the D435 color sensor supports
        # 1280x720@30 / 1920x1080@30 (no 1280x960 mode).
        self.width = int(width or 1280)
        self.height = int(height or 720)
        self.fps = int(fps or 30)
        self.rs = rs
        self.pipeline = rs.pipeline()
        rs_config = rs.config()
        rs_config.enable_device(serial)
        rs_config.enable_stream(
            rs.stream.color, self.width, self.height, rs.format.bgr8, self.fps
        )
        self.profile = self.pipeline.start(rs_config)
        self.device = self.profile.get_device()
        actual = str(self.device.get_info(rs.camera_info.serial_number))
        if actual != serial:
            try:
                self.pipeline.stop()
            except Exception:
                pass
            raise SystemExit(f"实际打开的相机序列号 {actual!r} != 期望 {serial!r}")
        self.device_name = str(self.device.get_info(rs.camera_info.name))
        self.firmware_version = str(self.device.get_info(rs.camera_info.firmware_version))
        self.applied_controls = self._apply_color_controls(stream)
        for _ in range(25):
            self.pipeline.wait_for_frames()

    def _apply_color_controls(self, stream: dict[str, Any]) -> dict[str, float]:
        controls = stream.get("color_controls") or {}
        sensor = self.device.first_color_sensor()
        applied: dict[str, float] = {}

        def set_option(name: str, value: Any) -> None:
            option = getattr(self.rs.option, name, None)
            if option is None or not sensor.supports(option):
                return
            try:
                sensor.set_option(option, float(value))
                applied[name] = float(sensor.get_option(option))
            except Exception as exc:
                print(f"警告: 设置相机选项 {name}={value} 失败: {exc}")

        auto_exposure = bool(controls.get("auto_exposure", True))
        set_option("enable_auto_exposure", 1 if auto_exposure else 0)
        if not auto_exposure:
            if "exposure" in controls:
                set_option("exposure", controls["exposure"])
            if "gain" in controls:
                set_option("gain", controls["gain"])
        auto_white_balance = bool(controls.get("auto_white_balance", False))
        set_option("enable_auto_white_balance", 1 if auto_white_balance else 0)
        if not auto_white_balance and "white_balance" in controls:
            set_option("white_balance", controls["white_balance"])
        for name in ("brightness", "contrast", "saturation", "gamma", "hue"):
            if name in controls:
                set_option(name, controls[name])
        return applied

    def read(self) -> np.ndarray:
        frames = self.pipeline.wait_for_frames(timeout_ms=5000)
        frame = frames.get_color_frame()
        if not frame:
            raise RuntimeError("没有收到彩色帧")
        return np.asanyarray(frame.get_data()).copy()

    def describe(self) -> dict[str, Any]:
        return {
            "source": "realsense_device",
            "device_serial": str(self.device.get_info(self.rs.camera_info.serial_number)),
            "device_name": self.device_name,
            "firmware_version": self.firmware_version,
            "width": self.width,
            "height": self.height,
            "fps": self.fps,
            "color_controls_applied": self.applied_controls,
        }

    def close(self) -> None:
        try:
            self.pipeline.stop()
        except Exception:
            pass


def main() -> int:
    config = load_camera_config()
    stream = config.get("stream") or {}
    server = config.get("server") or {}
    parser = argparse.ArgumentParser("dongmeng YOLOX dataset capture")
    parser.add_argument("--source", choices=("service", "device"), default="service")
    parser.add_argument("--role", default="pick")
    parser.add_argument("--serial", default="", help="默认读取 camera_config.json 的相机序列号")
    parser.add_argument("--camera-url", default="")
    parser.add_argument("--width", type=int, default=0, help="device 模式采集宽度（默认 1280）")
    parser.add_argument("--height", type=int, default=0, help="device 模式采集高度（默认 720）")
    parser.add_argument("--fps", type=int, default=0, help="device 模式帧率（默认 30）")
    parser.add_argument("--output-dir", default=str(DEFAULT_OUTPUT_DIR))
    parser.add_argument("--prefix", default="scene")
    parser.add_argument(
        "--auto-interval",
        type=float,
        default=1.0,
        help="自动保存间隔秒数（按 A 键开启/关闭自动保存；<=0 表示禁用自动保存）",
    )
    parser.add_argument(
        "--auto-start",
        action="store_true",
        help="启动后直接开启自动保存",
    )
    args = parser.parse_args()

    entry = camera_entry(config, args.role)
    serial = str(args.serial or entry.get("serial") or "").strip()
    if not serial:
        raise SystemExit("没有可用的相机序列号：检查 camera_config.json 或 --serial")
    camera_url = args.camera_url or f"http://{server.get('host', '192.168.10.243')}:{int(server.get('port', 8000))}"
    save_dir = Path(args.output_dir).expanduser().resolve()
    save_dir.mkdir(parents=True, exist_ok=True)

    if args.source == "service":
        source: Any = ServiceSource(camera_url, args.role, serial)
    else:
        # A running camera service already holds the device; tell the user
        # instead of letting pipeline.start fail with a cryptic busy error.
        if not serial:
            raise SystemExit("--source device 需要相机序列号")
        source = DeviceSource(
            serial,
            config,
            width=args.width or None,
            height=args.height or None,
            fps=args.fps or None,
        )

    info = source.describe()
    print(f"采集来源: {info}")
    print(f"保存目录: {save_dir}")
    print(
        f"序列号: {serial}  分辨率: {info.get('width', stream.get('width', 640))}x"
        f"{info.get('height', stream.get('height', 480))}"
    )

    index = next_index(save_dir, args.prefix)
    saved_images: list[str] = []
    saved = 0
    auto_enabled = bool(args.auto_start) and args.auto_interval > 0.0
    last_auto_save = time.monotonic()
    last_frame: np.ndarray | None = None
    window_name = f"dongmeng capture - {serial}"
    print("空格键 = 保存一张    A = 自动保存开关    q / ESC = 退出")
    print(f"从序号 {args.prefix}_{index:04d}.jpg 开始")

    try:
        while True:
            try:
                color = source.read()
            except Exception as exc:
                print(f"读取画面失败: {exc}")
                time.sleep(1.0)
                continue
            last_frame = color
            display = color.copy()
            cv2.putText(
                display, f"serial: {serial}  saved: {saved}", (16, 34),
                cv2.FONT_HERSHEY_SIMPLEX, 0.75, (0, 255, 0), 2,
            )
            cv2.putText(
                display, f"next: {args.prefix}_{index:04d}.jpg", (16, 66),
                cv2.FONT_HERSHEY_SIMPLEX, 0.65, (0, 255, 0), 2,
            )
            auto_text = (
                f"AUTO every {args.auto_interval:.1f}s" if auto_enabled
                else "manual (SPACE)"
            )
            cv2.putText(
                display, f"source: {args.source}  {auto_text}", (16, 98),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2,
            )
            cv2.putText(
                display, "SPACE=save  A=auto toggle  Q=quit",
                (16, display.shape[0] - 20),
                cv2.FONT_HERSHEY_SIMPLEX, 0.6, (0, 255, 255), 2,
            )
            cv2.imshow(window_name, display)

            key = cv2.waitKey(1) & 0xFF
            if key == 32:  # SPACE
                filename = save_frame(color, save_dir, args.prefix, index)
                saved_images.append(filename)
                saved += 1
                index += 1
                last_auto_save = time.monotonic()
                print(f"已保存 {filename}（第 {saved} 张）")
                time.sleep(0.1)
            elif key in (ord("a"), ord("A")):
                if args.auto_interval > 0.0:
                    auto_enabled = not auto_enabled
                    last_auto_save = time.monotonic()
                    print(f"自动保存: {'开' if auto_enabled else '关'}（间隔 {args.auto_interval:.1f}s）")
                else:
                    print("自动保存已禁用（--auto-interval <= 0），请用 SPACE 手动保存")
            elif key in (ord("q"), 27):
                break

            if auto_enabled and args.auto_interval > 0.0:
                now = time.monotonic()
                if now - last_auto_save >= args.auto_interval:
                    filename = save_frame(color, save_dir, args.prefix, index)
                    saved_images.append(filename)
                    saved += 1
                    index += 1
                    last_auto_save = now
                    print(f"已自动保存 {filename}（第 {saved} 张）")
    finally:
        try:
            params = {
                "captured_at": time.strftime("%Y-%m-%d %H:%M:%S"),
                "serial": serial,
                "source": info,
                "requested_stream": stream,
                "images": saved_images,
                "saved_count": saved,
                "mean_brightness": round(float(last_frame.mean()), 2) if last_frame is not None else None,
                "output_dir": str(save_dir),
            }
            PARAMS_PATH.write_text(
                json.dumps(params, ensure_ascii=False, indent=2), encoding="utf-8"
            )
            print(f"采集参数已记录: {PARAMS_PATH}")
        finally:
            source.close()
            cv2.destroyAllWindows()
    print(f"采集结束：本次保存 {saved} 张，目录共 {len(list(save_dir.glob('*.jpg')))} 张")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
