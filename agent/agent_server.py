"""Minimal Agent API: text/ASR result -> validated intent -> one TMS task."""

from __future__ import annotations

import json
import logging
import os
import re
from pathlib import Path
from typing import Any

import requests
from flask import Flask, jsonify, render_template, request

try:
    from .intent_queue import map_text_to_intent, validate_intent, virtual_queue
except ImportError:  # direct agent_server.py execution
    from intent_queue import map_text_to_intent, validate_intent, virtual_queue

HERE = Path(__file__).resolve().parent
CONFIG = json.loads((HERE / "agent_config.json").read_text(encoding="utf-8"))
TOKEN: str | None = None
QUEUES: dict[str, list[dict[str, Any]]] = {}
LAST_TASK_ID: str | None = None
AUTO_RETRY_COUNTS: dict[str, int] = {}
MUTATING_AGENT_TOOLS = {
    "create_sort_task",
    "cancel_current_task",
    "retry_last_task",
    "confirm_tray_space_released",
    "control_gripper",
    "move_arm_to_point",
    "inspect_tray",
}
READ_ONLY_AGENT_TOOLS = {
    "query_tms_tasks",
    "query_tms_task_details",
    "query_tms_devices",
    "query_worker",
    "query_task_progress",
    "query_tray_status",
    "query_arm_pose",
    "query_arm_diagnostics",
    "query_gripper",
    "query_memory",
    "query_gpu_memory",
    "query_camera",
    "query_calibration",
}
# The Worker owns task-time tray state.  Keep the last manual Agent inspection
# here as well so a follow-up question can read the result even when no TMS
# task is running (and therefore Worker has no ``last_tray_result`` yet).
LAST_AGENT_TRAY_RESULT: dict[str, Any] | None = None
LAST_AGENT_TRAY_SNAPSHOT_ID: str | None = None
LAST_AGENT_TRAY_OVERLAY_URL: str | None = None
# Expressions that unambiguously confirm an operator has freed one or more
# tray pockets.  Keep this list shared by the deterministic chat fast-path and
# the model-tool authorization gate so a short phrase such as “我已经释放穴位”
# cannot be interpreted as ordinary chat or silently skipped by the Agent.
TRAY_RELEASE_CONFIRMATION_TERMS = (
    "已释放托盘穴位",
    "已经释放托盘穴位",
    "释放了托盘穴位",
    "已释放穴位",
    "已经释放穴位",
    "释放了穴位",
    "我把穴位释放了",
    "托盘空出",
    "托盘已经空出",
    "拿走了托盘里的",
    "从托盘拿走",
    "托盘腾出",
)
app = Flask(__name__)
LOG = logging.getLogger("agent_server")

# The model receives capabilities as tools instead of a fixed intent table.
# Read-only tools can be combined in one turn; mutating tools are invoked only
# when the user's request actually asks for an action.
AGENT_TOOLS = [
    {"type": "function", "function": {"name": "query_tms_tasks", "description": "查询 TMS 任务总数、待领取、执行中、完成和失败统计，并返回最近任务的任务编号、创建时间、开始时间、结束时间和状态。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_tms_task_details", "description": "查询 TMS 最近任务或指定任务的详细信息，包括任务编号、名称、状态、创建时间、开始时间、结束时间、失败原因和子任务时间。用户询问任务编号、开始/结束时间或某个任务详情时调用。", "parameters": {"type": "object", "properties": {"task_id": {"type": "string", "description": "可选的 TMS 任务 UUID；不知道时留空"}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_tms_devices", "description": "查询 TMS 设备管理台账及在线状态，回答有哪些机器人或设备在线。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_worker", "description": "查询 Worker 当前状态、节点、任务和恢复信息。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_task_progress", "description": "查询当前桌面整理任务的细节进度：TMS 状态、Worker 当前阶段、循环轮次、已抓取/已放置数量、视觉结果、托盘识别、恢复次数和异常。用户问任务进度、执行到哪一步、正在抓取还是识别时必须调用此能力。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_tray_status", "description": "只查询最近一次有效的 ArUco 托盘视觉结果，返回六个穴位各自 EMPTY/OCCUPIED、空穴/占用穴位、选择穴位、托盘方向和基座坐标。当前帧识别到 ID 即为空穴，未识别到即为占用；深度只用于三维坐标。用户问托盘、穴位或可用位置时必须调用此能力，不能用机械臂状态代替；没有有效托盘结果时要明确说明。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "inspect_tray", "description": "主动检查托盘：在机械臂空闲时前往已配置的托盘拍照位，采集当前 RGB-D 快照并调用 ArUco 4x4_100 标记定位接口。识别到 ID 的穴位标为空，未识别到的标为占用；深度只用于坐标换算和网格定位。返回六穴状态、托盘方向、坐标和叠加图。用户要求查看或扫描最新托盘状态时调用；不要只读取旧缓存。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_arm_pose", "description": "读取 10.88 机械臂当前 TCP 位姿和关节角。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_arm_diagnostics", "description": "读取机械臂状态、安全原因、关节加速度、力矩和物理数据。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_gripper", "description": "读取夹爪实时开度、力反馈和保持模式。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_memory", "description": "查询本机系统内存和 CPU 占用。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_gpu_memory", "description": "查询 GPU 显存占用，不能用系统内存代替。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_camera", "description": "查询相机服务、实时帧和采集状态。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "query_calibration", "description": "读取当前相机和机械臂共同使用的手眼标定矩阵。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "create_sort_task", "description": "创建一个由 10.88 机械臂执行的无序整理桌面任务。只有用户明确要求整理、收拾或抓取时才调用。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "control_gripper", "description": "控制夹爪打开或关闭。仅在用户明确要求动作时调用。", "parameters": {"type": "object", "properties": {"action": {"type": "string", "enum": ["open", "close"]}}, "required": ["action"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "move_arm_to_point", "description": "让 10.88 机械臂移动到一个已配置的固定观察点。仅在用户明确要求去初始位/抓取拍照位/托盘拍照位时调用；不要自行编造坐标。", "parameters": {"type": "object", "properties": {"point": {"type": "string", "enum": ["home", "initial", "pick_photo", "tray_photo"]}}, "required": ["point"], "additionalProperties": False}}},
    {"type": "function", "function": {"name": "retry_last_task", "description": "将上一轮失败任务重新放回 TMS 待领取队列，仅在用户要求重试或 Agent 判断需要恢复时调用。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "cancel_current_task", "description": "取消当前由 Agent/Worker 执行的桌面整理 TMS 任务。用户明确说取消、停止或终止当前任务时调用；会先在 TMS 将任务置为 cancelled，再通知 Worker 在当前安全动作边界停止，不得改答为仅去 TMS 页面操作。可选传入任务 UUID。", "parameters": {"type": "object", "properties": {"task_id": {"type": "string", "description": "可选的 TMS 任务 UUID；不确定时留空，由 Agent 查找当前活动任务"}}, "additionalProperties": False}}},
    {"type": "function", "function": {"name": "confirm_tray_space_released", "description": "确认操作员已经从托盘取走一个或多个物体、释放了穴位。只要用户陈述‘我已释放托盘穴位’、‘我拿走了托盘里的物体’或同义意思，就调用此能力，无需用户额外说‘继续’；Worker 会去托盘拍照位重新识别，不会直接假设穴位为空。", "parameters": {"type": "object", "properties": {}, "additionalProperties": False}}},
]
AGENT_TOOL_TRACE = {
    "query_tms_tasks": "我正在读取 TMS 的任务数据。",
    "query_tms_task_details": "我正在读取 TMS 最近任务的详细时间和编号。",
    "query_tms_devices": "我正在查看 TMS 设备管理中的在线状态。",
    "query_worker": "我正在核对 Worker 的实时工作状态。",
    "query_task_progress": "我正在把 TMS、Worker 和视觉反馈合在一起，确认任务现在具体走到哪一步。",
    "query_tray_status": "我正在核对最近一次图像里六个 ArUco 标记的可见情况。",
    "inspect_tray": "我先让机械臂到托盘观察位，再取一帧新图像核对六个标记的可见情况。",
    "query_arm_pose": "我正在读取机械臂当前位姿。",
    "query_arm_diagnostics": "我正在检查机械臂的诊断与安全数据。",
    "query_gripper": "我正在读取夹爪反馈。",
    "query_memory": "我正在查看本机内存资源。",
    "query_gpu_memory": "我正在查看 GPU 显存资源。",
    "query_camera": "我正在确认相机服务和最新画面。",
    "query_calibration": "我正在读取当前生效的标定数据。",
    "create_sort_task": "我已经理解你的操作目标，正在把它交给 TMS 调度。",
    "control_gripper": "我正在根据你的明确指令执行夹爪动作。",
    "move_arm_to_point": "我正在让机械臂前往你指定的固定观察点，并等待运动反馈。",
    "retry_last_task": "我正在检查上一轮任务并安排恢复。",
    "cancel_current_task": "我正在向 TMS 提交当前任务的取消请求，并同步通知 Worker 安全停止。",
    "confirm_tray_space_released": "我收到你已经释放托盘穴位的说明，正在让 Worker 去托盘拍照位复核。",
}

NODE_THOUGHTS = {
    "PICK_OBSERVE": "我先确认机械臂已经回到观察位置，准备读取最新画面。",
    "OBJECT_DETECTING": "相机已拿到新画面，我正在确认物体轮廓、位置和抓取方向。",
    "GRASPING": "视觉结果可靠，我让机械臂沿当前姿态靠近目标。",
    "TRAY_OBSERVE": "我正在核对托盘上的 ArUco 标记，确认当前可用的放置位置。",
    "PLACING": "放置位置已确认，机械臂正在完成摆放。",
    "PLACE_VERIFY": "我正在检查刚才的动作是否确实完成。",
    "VISION_RETRY": "这次视觉结果不够稳定，我让相机重新观察，不把一次异常当成任务失败。",
    "GRASP_RETRY": "机械臂的动作反馈需要再确认，我先回到安全观察位置再试一次。",
    "TRAY_RETRY": "我保持在托盘拍照位重新取一帧，确认穴位状态，不回到抓取位置。",
    "TRAY_RECHECK": "我还在托盘拍照位核对穴位状态，先确认一个真实可用的位置。",
    "TRAY_UNAVAILABLE": "这次没有拿到可靠的可用穴位，我保持在托盘拍照位继续确认。",
    "PLACE_RETRY": "放置动作没有得到稳定反馈，我先回到安全位置并安排恢复。",
    "PLACE_RECHECK": "刚才的放置反馈还不够确定，我回到观察位重新看一眼，不把一次误判当成终点。",
    "PICK_RETRY": "观察位的动作反馈需要再确认，我先重新回到拍照位置。",
    "ROBOT_RECOVERY": "我检测到机械臂进入了安全保护状态，已经停止重复运动并保留当前任务。",
    "ROBOT_RECOVERY_WAIT": "我正在等待机械臂安全状态恢复；状态清除后会自动重新连接并继续当前任务。",
    "TABLE_EMPTY": "我重新确认过桌面，当前没有可靠的可抓取目标了。",
}


@app.get("/")
def index():
    return render_template("index.html")


def tms_url(path: str) -> str:
    return str(CONFIG["tms_base_url"]).rstrip("/") + "/api/v1" + path


def tms_token() -> str:
    global TOKEN
    if TOKEN:
        return TOKEN
    response = requests.post(tms_url("/auth/login"), json={"username": CONFIG["tms_username"], "password": CONFIG["tms_password"]}, timeout=8)
    response.raise_for_status()
    TOKEN = str(response.json()["access_token"])
    return TOKEN


def tms_request(method: str, path: str, **kwargs: Any) -> Any:
    global TOKEN
    headers = {"Authorization": f"Bearer {tms_token()}"}
    response = requests.request(method, tms_url(path), headers=headers, timeout=10, **kwargs)
    if response.status_code == 401:
        TOKEN = None; headers["Authorization"] = f"Bearer {tms_token()}"
        response = requests.request(method, tms_url(path), headers=headers, timeout=10, **kwargs)
    response.raise_for_status()
    return response.json() if response.content else None


def _find_active_sort_task() -> dict[str, Any] | None:
    """Find an existing active desktop-sort task before enqueueing another."""
    candidate_ids: list[str] = []
    if LAST_TASK_ID:
        candidate_ids.append(str(LAST_TASK_ID))
    try:
        worker = _worker_status().get("worker") or {}
        if worker.get("task_id"):
            candidate_ids.append(str(worker["task_id"]))
    except Exception:
        pass
    for task_id in candidate_ids:
        try:
            item = tms_request("GET", f"/tasks/{task_id}") or {}
            if str(item.get("status")) in {"pending", "claimed", "running"}:
                return item
        except Exception:
            continue
    # If Agent restarted while a task was still pending, its in-memory ID is
    # gone.  Look for the active desktop-sort task in TMS before creating a
    # duplicate physical job.
    for status in ("pending", "claimed", "running"):
        try:
            page = tms_request("GET", "/tasks", params={"page": 1, "page_size": 20, "status": status}) or {}
            items = page.get("items", []) if isinstance(page, dict) else []
            for item in items:
                name = str(item.get("name") or "")
                template = str(item.get("template_name") or "")
                if "整理" in name or "抓取" in name or "无序" in template:
                    return item
        except Exception:
            continue
    return None


def create_sort_task() -> dict[str, Any]:
    global LAST_TASK_ID
    # Repeating “收拾一下桌面” while a task is already pending/running must
    # not enqueue duplicate physical jobs.  Reuse the active task instead.
    existing = _find_active_sort_task()
    if existing:
        LAST_TASK_ID = str(existing["id"])
        QUEUES.setdefault(str(existing["id"]), virtual_queue())
        return existing
    task = tms_request("POST", "/tasks", json={
        "template_code": CONFIG["template_code"],
        "device_codes": [CONFIG["device_code"]],
        "name": "展会单臂桌面整理",
        "caller": "api",
        "status": "pending",
    })
    # A natural-language acknowledgement is not proof that a task exists.
    # Read the just-created record back from TMS before exposing its UUID to
    # the Agent/UI. If persistence failed, never claim that it was submitted.
    task_id = str((task or {}).get("id") or "").strip()
    if not task_id:
        raise RuntimeError("TMS 创建接口没有返回任务 ID")
    persisted = tms_request("GET", f"/tasks/{task_id}") or {}
    if str(persisted.get("id") or "") != task_id:
        raise RuntimeError(f"TMS 未能回读刚创建的任务 {task_id}")
    task = persisted
    QUEUES[str(task["id"])] = virtual_queue()
    LAST_TASK_ID = str(task["id"])
    AUTO_RETRY_COUNTS.pop(LAST_TASK_ID, None)
    return task


def _grounded_mutation_reply(tool_results: list[dict[str, Any]]) -> str | None:
    """Build side-effect acknowledgements only from actual tool results."""
    replies: list[str] = []
    for result in tool_results:
        if result.get("_tool_name") not in MUTATING_AGENT_TOOLS:
            continue
        reply = str(result.get("reply") or "").strip()
        if reply:
            replies.append(reply)
    return "\n".join(replies) if replies else None


def _grounded_query_reply(tool_results: list[dict[str, Any]]) -> str | None:
    """Return read-only answers verbatim from local service responses.

    Qwen chooses the query tool, but it must not rewrite task IDs, timestamps,
    counters, or device readings after the tool has returned authoritative
    data.  This prevents plausible-looking but fabricated summaries.
    """
    replies: list[str] = []
    for result in tool_results:
        if result.get("_tool_name") not in READ_ONLY_AGENT_TOOLS:
            continue
        reply = str(result.get("reply") or "").strip()
        if reply:
            replies.append(reply)
    return "\n".join(replies) if replies else None


def _contains_unverified_operational_claim(content: str) -> bool:
    """Detect factual device/TMS claims made without a tool result.

    Codex-style operation requires a skill call before reporting live state.
    This guard does not police ordinary explanations; it only catches the
    common hallucination shapes (task IDs/dates, coordinates, percentages,
    and explicit claims that a device or task is running/finished).
    """
    value = str(content or "").strip()
    if not value:
        return False
    if re.search(r"\bT?\d{8,}[A-Z0-9_-]*\b|\btask[_-]\w+\b|20\d{2}[-年/]\d{1,2}", value, flags=re.I):
        return True
    if re.search(r"(?:x|y|z|rx|ry|rz)\s*[=:：]|(?:TCP|关节角|开度|显存|内存).{0,12}\d", value, flags=re.I):
        return True
    return any(term in value for term in (
        "TMS当前", "TMS 目前", "任务已创建", "任务正在", "任务已完成",
        "机械臂当前", "Worker 当前", "夹爪当前", "当前在线设备",
    ))


def _cancel_current_task(task_id: str | None = None) -> dict[str, Any]:
    """Cancel the active TMS task and signal the local Worker to stop."""
    requested = str(task_id or "").strip()
    task: dict[str, Any] | None = None
    if requested:
        task = tms_request("GET", f"/tasks/{requested}") or {}
    else:
        task = _find_active_sort_task()
    if not isinstance(task, dict) or not task.get("id"):
        return {"success": False, "reply": "当前没有可取消的桌面整理任务。", "data": {}}
    current_id = str(task["id"])
    status = str(task.get("status") or "unknown").lower()
    if status not in {"pending", "claimed", "running"}:
        return {
            "success": False,
            "reply": f"当前任务状态是 {status}，不允许再次取消。",
            "data": {"task": task},
        }
    cancelled = tms_request("POST", f"/tasks/{current_id}/cancel") or {}
    # TMS is the source of truth.  The local signal only asks an in-flight
    # Worker loop to leave at its next safe boundary; it never marks a task
    # cancelled by itself.
    worker_url = str(CONFIG.get("worker_status_url", "http://192.168.10.243:8500")).rstrip("/")
    worker_signal: dict[str, Any] = {}
    try:
        response = requests.post(
            worker_url + "/api/control/cancel-task",
            json={"task_id": current_id},
            timeout=4,
        )
        worker_signal = response.json() if response.content else {"success": response.ok}
    except Exception as exc:
        worker_signal = {"success": False, "error": str(exc)}
        LOG.warning("TMS 任务已取消，但 Worker 停止信号发送失败: %s", exc)
    global LAST_TASK_ID
    LAST_TASK_ID = current_id
    return {
        "success": True,
        "reply": f"已在 TMS 取消任务 {current_id}，Worker 会在当前安全动作结束后停止。",
        "data": {"task": cancelled, "worker_signal": worker_signal},
        "task": cancelled,
    }


def _execute_agent_tool(name: str, arguments: dict[str, Any] | None = None) -> dict[str, Any]:
    """Execute one capability selected by Qwen and return grounded data."""
    arguments = arguments if isinstance(arguments, dict) else {}
    query_tools = {
        "query_tms_tasks": "tms_stats",
        "query_tms_task_details": "tms_task_details",
        "query_tms_devices": "tms_devices",
        "query_worker": "worker",
        "query_task_progress": "task_progress",
            "query_tray_status": "tray_status",
        "query_arm_pose": "arm_pose",
        "query_arm_diagnostics": "arm_diagnostics",
        "query_gripper": "gripper",
        "query_memory": "memory",
        "query_gpu_memory": "gpu",
        "query_camera": "camera",
        "query_calibration": "calibration",
    }
    if name in query_tools:
        task_id = str(arguments.get("task_id") or "").strip() or None
        result = _agent_query(query_tools[name], task_id=task_id)
        return {"kind": "query", "query": query_tools[name], **result}
    if name == "inspect_tray":
        result = _inspect_tray()
        return {"kind": "control", "control": "inspect_tray", **result}
    if name == "create_sort_task":
        task = create_sort_task()
        task_no = str(task.get("task_no") or "未返回")
        return {
            "kind": "task",
            "reply": (
                f"TMS 已确认任务记录：业务编号 {task_no}，UUID {task.get('id')}，"
                f"当前状态 {task.get('status', 'pending')}。如果已有活动任务，我会沿用它，"
                "不重复创建；后续进度以 Worker 的实时反馈为准。"
            ),
            "task": task,
            "virtual_queue": QUEUES[str(task["id"])],
            "data": task,
        }
    if name == "control_gripper":
        action = str(arguments.get("action") or "").lower()
        control = "gripper_open" if action == "open" else "gripper_close" if action == "close" else ""
        result = _agent_control(control)
        return {"kind": "control", "control": control, **result}
    if name == "move_arm_to_point":
        point = str(arguments.get("point") or "").strip().lower()
        result = _agent_control("move_arm", point=point)
        return {"kind": "control", "control": "move_arm", "point": point, **result}
    if name == "retry_last_task":
        result = _agent_query("retry")
        # A completed task is never put back into the TMS queue.  The retry
        # helper may create a fresh task for an explicit "再收拾一次" request;
        # preserve the task envelope so the frontend starts polling the new
        # UUID instead of retaining the finished task.
        if isinstance(result.get("task"), dict) and result.get("task", {}).get("id"):
            return {"kind": "task", "query": "retry", **result,
                    "virtual_queue": QUEUES.setdefault(
                        str(result["task"]["id"]), virtual_queue()
                    )}
        return {"kind": "query", "query": "retry", **result}
    if name == "cancel_current_task":
        task_id = str(arguments.get("task_id") or "").strip() or None
        result = _cancel_current_task(task_id)
        return {"kind": "control", "control": "cancel_task", **result}
    if name == "confirm_tray_space_released":
        result = _confirm_tray_space_released()
        return {"kind": "control", "control": "confirm_tray_space_released", **result}
    return {"kind": "error", "reply": f"没有找到名为 {name} 的能力。", "data": {"error": "unknown_tool"}}


def _tool_call_allowed(name: str, text: str) -> bool:
    """Keep Qwen tool calls inside the user's explicit scope.

    Read-only calls are harmless but still need a matching subject.  Physical
    tools require an unambiguous command; otherwise the call is rejected and
    no device/TMS side effect can occur.
    """
    normalized = str(text or "").replace(" ", "")
    if name in MUTATING_AGENT_TOOLS and any(
        term in normalized for term in ("不要", "别", "不想", "不用", "无需", "不是要", "没有要", "先不", "暂时不")
    ):
        return False
    if name in READ_ONLY_AGENT_TOOLS:
        subjects = {
            "query_tms_tasks": ("任务", "TMS"),
            "query_tms_task_details": ("任务", "编号", "时间", "详情"),
            "query_tms_devices": ("设备", "机器人", "机械臂", "在线"),
            "query_worker": ("worker", "工作状态", "领取任务", "任务状态"),
            "query_task_progress": ("进度", "执行到", "抓取", "识别", "放置"),
            "query_tray_status": ("托盘", "穴位"),
            "query_arm_pose": ("位姿", "姿态", "坐标", "关节", "位置"),
            "query_arm_diagnostics": ("诊断", "急停", "力矩", "加速度", "故障", "机械臂", "机器人", "状态"),
            "query_gripper": ("夹爪", "夹具", "夹子", "抓手"),
            "query_memory": ("内存", "CPU", "资源"),
            "query_gpu_memory": ("显存", "GPU", "显卡"),
            "query_camera": ("相机", "摄像头", "画面", "帧"),
            "query_calibration": ("手眼", "标定", "矩阵"),
        }
        return any(term.lower() in normalized for term in subjects.get(name, ()))
    if name == "create_sort_task":
        positive = ("收拾", "整理", "清理", "抓取", "无序抓取", "处理桌面")
        negative = ("不要", "别", "不想", "没有发布", "为什么会有", "凭空")
        return any(term in normalized for term in positive) and not any(term in normalized for term in negative)
    if name == "cancel_current_task":
        return any(term in normalized for term in ("取消", "停止", "终止", "撤销"))
    if name == "retry_last_task":
        return any(term in normalized for term in ("重试", "再试", "重新执行", "再来一次"))
    if name == "control_gripper":
        return any(term in normalized for term in ("夹爪", "夹具", "夹子", "机械爪", "抓手")) and any(term in normalized for term in ("打开", "张开", "开启", "关闭", "夹紧", "闭合"))
    if name == "move_arm_to_point":
        return any(term in normalized for term in ("托盘拍照位", "托盘观察位", "去托盘位", "抓取拍照位", "抓取观察位", "回初始位", "回到初始位", "回原点"))
    if name == "inspect_tray":
        return any(term in normalized for term in ("检查托盘", "扫描托盘", "托盘拍照", "最新穴位", "触发托盘"))
    if name == "confirm_tray_space_released":
        return any(term in normalized for term in TRAY_RELEASE_CONFIRMATION_TERMS)
    return False


def _ollama_agent(text: str, history: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Run a bounded Qwen tool-use loop rather than a fixed intent switch."""
    messages: list[dict[str, Any]] = [{
        "role": "system",
        "content": (
            "你是一个可以实际操作本地机器人系统的中文 Agent。你拥有一组工具能力，"
            "请先理解用户真正想做什么，再自主选择一个或多个工具获取实时信息或执行动作；"
            "工具只是能力入口，不是固定问答规则。需要时可以连续调用工具并比较结果。"
            "把这些工具当作 Codex 的 skills：先判断目标和对象，再调用最匹配的能力；"
            "没有调用接口就没有实时事实，不能凭空补任务编号、时间、坐标、数量、在线状态或动作结果。"
            "复杂请求按 observe→decide→act→verify 工作：先读取必要状态，再决定是否执行；"
            "一个请求可以连续调用多个互不冲突的只读 skill，并根据后一个结果修正判断。"
            "工具返回异常时要明确说明异常来源，不要用旧历史或猜测填空；用户追问时优先复用最近主题并重新读取实时数据。"
            "查询必须以工具返回的数据为准，禁止凭记忆编造；询问在线机器人/设备时查询 TMS 设备管理，"
             "询问任务数量或成功失败统计时查询 TMS 任务统计，询问显存时查询 GPU 显存，"
             "明确要求打开或关闭夹爪时才控制夹爪，明确要求整理/收拾桌面时才创建任务；"
             "用户明确要求取消、停止或终止当前任务时，调用 cancel_current_task，把取消写入 TMS 并同步 Worker；"
             "用户说去看一眼托盘、开始或触发托盘拍照识别、扫描托盘、查看最新穴位时，调用 inspect_tray 获取新快照；"
             "只有用户明确询问最近一次结果、且不要求重新观察时才调用 query_tray_status；"
             "只有上一轮任务状态为 failed 且用户明确要求重试时才调用 retry_last_task；已完成或已取消的任务已经闭合，用户再次整理必须调用 create_sort_task 获取新的任务号，绝不能恢复历史任务；"
             "创建任务后只能确认提交/复用及当前返回状态，不能自行编造完成百分比、循环次数或正在执行的步骤；"
            "用户明确说已经从托盘拿走物体、释放穴位（即使没有额外说‘继续’）时，调用 confirm_tray_space_released，"
            "不要直接假设穴位已空，也不要因此新建任务。"
            "完成工具调用后，用自然、简洁的中文说明你判断出的结果和已经完成的动作，不要输出 JSON、"
            "不要展示工具名称或内部提示，也不要把普通聊天强行变成机器人任务。"
        ),
    }]
    history_turns = max(0, int(CONFIG.get("ollama_history_turns", 4)))
    history_chars = max(200, int(CONFIG.get("ollama_history_chars", 1200)))
    for item in (history or [])[-history_turns:]:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            content = str(item.get("content") or "").strip()[-history_chars:]
            if content:
                messages.append({"role": item["role"], "content": content})
    messages.append({"role": "user", "content": text})
    tool_results: list[dict[str, Any]] = []
    tool_trace: list[str] = []
    try:
        for _ in range(max(1, int(CONFIG.get("agent_tool_rounds", 6)))):
            response = requests.post(
                str(CONFIG["ollama_url"]).rstrip("/") + "/api/chat",
                json={
                    "model": CONFIG.get("ollama_model", "qwen3:8b"),
                    "messages": messages,
                    "tools": AGENT_TOOLS,
                    "stream": False,
                    "think": bool(CONFIG.get("ollama_think", False)),
                    "options": {
                        "num_ctx": int(CONFIG.get("ollama_num_ctx", 4096)),
                        "num_predict": int(CONFIG.get("ollama_num_predict", 256)),
                        "temperature": float(CONFIG.get("ollama_temperature", 0.2)),
                    },
                },
                timeout=float(CONFIG.get("ollama_timeout_s", 45)),
            )
            response.raise_for_status()
            message = response.json().get("message") or {}
            calls = message.get("tool_calls") or []
            if not calls:
                content = re.sub(r"<think>.*?</think>", "", str(message.get("content") or ""), flags=re.S).strip()
                if content and not tool_results and _contains_unverified_operational_claim(content):
                    # A model-only factual answer is not evidence of a live
                    # device/TMS reading.  Keep the Agent honest and invite a
                    # precise skill request instead of returning invented data.
                    return {
                        "mode": "chat",
                        "reply": "这属于实时设备或 TMS 信息，但我这次还没有成功调用对应接口，因此不把猜测当成事实。请明确说要查询哪个对象，我会先读取实时数据。",
                    }
                if not content:
                    LOG.warning("Ollama returned an empty final message: keys=%s tool_results=%s", list(message.keys()), len(tool_results))
                    # A tool may already have completed successfully even if
                    # Qwen emits only hidden thinking in its final turn.  Do
                    # not turn that grounded result into a misleading 503.
                    last = tool_results[-1] if tool_results else {}
                    grounded_mutation_reply = _grounded_mutation_reply(tool_results)
                    grounded_query_reply = _grounded_query_reply(tool_results)
                    fallback = str(last.get("reply") or "").strip()
                    if grounded_mutation_reply:
                        fallback = grounded_mutation_reply
                    elif grounded_query_reply:
                        fallback = grounded_query_reply
                    if not fallback:
                        return None
                    result = {"mode": "chat", "reply": fallback}
                    if tool_trace:
                        result["tool_trace"] = tool_trace
                    if last.get("kind") in {"task", "query", "control"}:
                        result.update({k: last[k] for k in ("kind", "query", "control", "task", "virtual_queue", "data") if k in last})
                    task_result = next(
                        (item for item in reversed(tool_results) if item.get("kind") == "task"),
                        None,
                    )
                    if task_result is not None:
                        result["kind"] = "task"
                        for key in ("task", "virtual_queue"):
                            if key in task_result:
                                result[key] = task_result[key]
                    return result
                last = tool_results[-1] if tool_results else {}
                grounded_mutation_reply = _grounded_mutation_reply(tool_results)
                grounded_query_reply = _grounded_query_reply(tool_results)
                # A single user turn may legitimately combine an action and a
                # read-only question (for example, "收拾桌面并查一下 TMS").
                # Qwen can call both tools, and the final read-only result used
                # to hide the earlier task result from the HTTP response.  The
                # UI then treated the turn as a plain query and stopped
                # polling the physical task.  Preserve the task envelope
                # whenever any tool in this turn created/reused one.
                task_result = next(
                    (item for item in reversed(tool_results) if item.get("kind") == "task"),
                    None,
                )
                if (
                    last.get("kind") == "control"
                    and isinstance(last.get("data"), dict)
                    and last["data"].get("success") is False
                ):
                    # Never let the model turn a rejected device command into
                    # a success claim (for example, confirming tray space
                    # while no task is actually waiting).
                    content = str(last.get("reply") or content)
                if grounded_mutation_reply:
                    # Physical/TMS side effects are acknowledged with the
                    # actual service result. This also covers multi-tool turns
                    # and rejected commands, so Qwen cannot invent a UUID.
                    content = grounded_mutation_reply
                elif grounded_query_reply:
                    # Query results are authoritative local state.  Keep the
                    # exact IDs, timestamps, counters and measurements instead
                    # of allowing a fluent final turn to alter them.
                    content = grounded_query_reply
                result = {"mode": "chat", "reply": content}
                if tool_trace:
                    result["tool_trace"] = tool_trace
                if last.get("kind") in {"task", "query", "control"}:
                    result.update({k: last[k] for k in ("kind", "query", "control", "task", "virtual_queue", "data") if k in last})
                if task_result is not None:
                    result["kind"] = "task"
                    for key in ("task", "virtual_queue"):
                        if key in task_result:
                            result[key] = task_result[key]
                    # Keep the complete task response available to callers
                    # even when the final tool was a TMS statistics query.
                    if "data" not in result or not isinstance(result.get("data"), dict):
                        result["data"] = task_result.get("data")
                return result
            messages.append(message)
            for call in calls:
                function = call.get("function") or {}
                name = str(function.get("name") or "")
                if name in AGENT_TOOL_TRACE:
                    tool_trace.append(AGENT_TOOL_TRACE[name])
                raw_args = function.get("arguments") or {}
                if isinstance(raw_args, str):
                    try:
                        raw_args = json.loads(raw_args)
                    except json.JSONDecodeError:
                        raw_args = {}
                try:
                    if not _tool_call_allowed(name, text):
                        result = {
                            "kind": "error",
                            "reply": "这项能力与当前表述不匹配，我不会擅自查询或执行；请明确说明要查询的对象或要执行的动作。",
                            "data": {"error": "tool_not_authorized", "tool": name},
                        }
                    else:
                        result = _execute_agent_tool(name, raw_args if isinstance(raw_args, dict) else {})
                except Exception as exc:
                    # Keep the reasoning loop alive so Qwen can explain a
                    # transient backend failure or choose another capability.
                    result = {
                        "kind": "error",
                        "reply": f"调用 {name} 时出现暂时性错误：{exc}",
                        "data": {"error": str(exc)},
                    }
                result["_tool_name"] = name
                tool_results.append(result)
                messages.append({
                    "role": "tool",
                    "tool_name": name,
                    "content": json.dumps(result, ensure_ascii=False, default=str),
                })
        return None
    except requests.exceptions.ReadTimeout as exc:
        # A slow first load or a temporarily busy GPU must not be reported as
        # a generic network failure.  Keep the request side-effect safe: do
        # not retry a tool-use turn whose response may have been lost.
        LOG.warning("Ollama Agent timed out after %s tool calls: %s", len(tool_results), exc)
        return {"mode": "error", "error_code": "OLLAMA_TIMEOUT"}
    except requests.exceptions.ConnectionError as exc:
        LOG.warning("Ollama Agent connection failed after %s tool calls: %s", len(tool_results), exc)
        return {"mode": "error", "error_code": "OLLAMA_UNAVAILABLE"}
    except Exception as exc:
        LOG.exception("Ollama Agent loop failed after %s tool calls: %s", len(tool_results), exc)
        if tool_results:
            last = tool_results[-1]
            grounded_mutation_reply = _grounded_mutation_reply(tool_results)
            grounded_query_reply = _grounded_query_reply(tool_results)
            fallback = str(last.get("reply") or "").strip()
            if grounded_mutation_reply:
                fallback = grounded_mutation_reply
            elif grounded_query_reply:
                fallback = grounded_query_reply
            if fallback:
                result = {"mode": "chat", "reply": fallback}
                if tool_trace:
                    result["tool_trace"] = tool_trace
                if last.get("kind") in {"task", "query", "control"}:
                    result.update({k: last[k] for k in ("kind", "query", "control", "task", "virtual_queue", "data") if k in last})
                task_result = next(
                    (item for item in reversed(tool_results) if item.get("kind") == "task"),
                    None,
                )
                if task_result is not None:
                    result["kind"] = "task"
                    for key in ("task", "virtual_queue"):
                        if key in task_result:
                            result[key] = task_result[key]
                return result
        return None


def _ollama_decide(text: str, history: list[dict[str, Any]] | None = None) -> dict[str, Any] | None:
    """Ask Qwen3 for a small intent decision; never expose hidden reasoning."""
    messages = [{
        "role": "system",
        "content": (
            "你是工厂机器人 Agent。根据上下文判断用户是在聊天、要求 10.88 机械臂整理桌面、"
            "控制夹爪，还是查询设备/系统状态。不要因为措辞不标准就拒绝理解。"
            "只返回严格 JSON，不要 Markdown，不要解释："
            '{"mode":"chat"或"task"或"query"或"control","query":"arm_pose|arm_diagnostics|gripper|worker|task_progress|tray_status|tms_stats|tms_task_details|tms_devices|memory|gpu|camera|calibration|retry|null","control":"gripper_open|gripper_close|move_arm|null","reply":"给用户的简短中文回复"}。'
            "明确要求抓取、整理、收拾、清理桌面、执行动作时 mode=task；明确要求打开或关闭夹爪时 mode=control；"
            "询问机械臂位姿、夹爪、温度、电压、加速度、力矩、急停原因时查询机械臂能力；询问任务进度、当前抓取/识别/放置阶段时选择 task_progress；询问托盘、穴位、空穴、占用情况时只能选择 tray_status；询问 TMS任务总数/成功失败数/正在执行任务、在线机器人/设备列表/设备管理、相机、内存、CPU、手眼标定，或要求再试一次时 mode=query；"
            "其余为普通聊天。query 必须选择最匹配的值。"
        ),
    }]
    history_turns = max(0, int(CONFIG.get("ollama_history_turns", 4)))
    history_chars = max(200, int(CONFIG.get("ollama_history_chars", 1200)))
    for item in (history or [])[-history_turns:]:
        if isinstance(item, dict) and item.get("role") in ("user", "assistant"):
            messages.append({"role": item["role"], "content": str(item.get("content") or "")[-history_chars:]})
    messages.append({"role": "user", "content": text})
    try:
        response = requests.post(
            str(CONFIG["ollama_url"]).rstrip("/") + "/api/chat",
            json={
                "model": CONFIG.get("ollama_model", "qwen3:8b"),
                "messages": messages,
                "stream": False,
                "think": bool(CONFIG.get("ollama_think", False)),
                "options": {
                    "num_ctx": int(CONFIG.get("ollama_num_ctx", 4096)),
                    "num_predict": int(CONFIG.get("ollama_num_predict", 256)),
                    "temperature": float(CONFIG.get("ollama_temperature", 0.2)),
                },
            },
            timeout=float(CONFIG.get("ollama_timeout_s", 45)),
        )
        response.raise_for_status()
        content = str((response.json().get("message") or {}).get("content") or "")
        content = re.sub(r"<think>.*?</think>", "", content, flags=re.S).strip()
        match = re.search(r"\{.*\}", content, flags=re.S)
        if not match:
            return None
        result = json.loads(match.group(0))
        if result.get("mode") not in ("chat", "task", "query", "control"):
            return None
        query = str(result.get("query") or "").strip().lower() or None
        allowed_queries = {"arm_pose", "arm_diagnostics", "gripper", "worker", "task_progress", "tray_status", "tms_stats", "tms_task_details", "tms_devices", "memory", "gpu", "camera", "calibration", "retry"}
        if result["mode"] == "query" and query not in allowed_queries:
            return None
        control = str(result.get("control") or "").strip().lower() or None
        if result["mode"] == "control" and control not in {"gripper_open", "gripper_close", "move_arm"}:
            return None
        return {
            "mode": result["mode"],
            "query": query,
            "control": control,
            "reply": str(result.get("reply") or "").strip(),
        }
    except Exception:
        return None


def _decide(text: str, history: list[dict[str, Any]] | None = None) -> dict[str, Any]:
    parsed = map_text_to_intent(text)
    query_intents = {
        "QUERY_TASK_STATUS": "worker",
        "QUERY_TASK_PROGRESS": "task_progress",
        "QUERY_TRAY_STATUS": "tray_status",
        "QUERY_TMS_STATS": "tms_stats",
        "QUERY_TMS_TASK_DETAILS": "tms_task_details",
        "QUERY_TMS_DEVICES": "tms_devices",
        "QUERY_ARM_POSE": "arm_pose",
        "QUERY_ARM_DIAGNOSTICS": "arm_diagnostics",
        "QUERY_GRIPPER": "gripper",
        "QUERY_SYSTEM_STATUS": "memory",
        "QUERY_GPU_STATUS": "gpu",
        "QUERY_CAMERA_STATUS": "camera",
        "QUERY_CALIBRATION": "calibration",
        "RETRY_TASK": "retry",
    }
    # Operational queries must be grounded in live service data.  Do not let
    # a conversational LLM answer "what is the arm pose?" from memory.
    if parsed["intent"] in query_intents:
        return {"mode": "query", "query": query_intents[parsed["intent"]], "reply": parsed.get("reply") or "我来查一下。"}
    control_intents = {
        "CONTROL_GRIPPER_CLOSE": ("gripper_close", "我来执行夹爪闭合。"),
        "CONTROL_GRIPPER_OPEN": ("gripper_open", "我来执行夹爪打开。"),
    }
    if parsed["intent"] == "CONTROL_ARM_POINT":
        point = str((parsed.get("arguments") or {}).get("point") or "").strip().lower()
        return {"mode": "control", "control": "move_arm", "point": point, "query": None, "reply": parsed.get("reply") or "我来移动机械臂。"}
    if parsed["intent"] in control_intents:
        control, reply = control_intents[parsed["intent"]]
        return {"mode": "control", "control": control, "query": None, "reply": reply}
    decision = _ollama_decide(text, history)
    if decision:
        return decision
    return {
        "mode": "task" if parsed["intent"] == "CREATE_SORT_TASK" else "chat",
        "query": None,
        "reply": parsed.get("reply") or "我在这里，可以和你聊天，也可以帮你执行桌面抓取。",
    }


def _worker_status() -> dict[str, Any]:
    response = requests.get(
        CONFIG.get("worker_status_url", "http://192.168.10.243:8500/api/status"),
        timeout=3,
    )
    response.raise_for_status()
    payload = response.json()
    return payload if isinstance(payload, dict) else {}


def _format_pose(pose: Any) -> str:
    if not isinstance(pose, dict):
        return "暂时没有读到机械臂的实际 TCP 位姿。"
    keys = ("x", "y", "z", "rx", "ry", "rz")
    if not all(key in pose for key in keys):
        return "机械臂在线，但实际 TCP 位姿数据不完整。"
    # Some controller/disconnected responses use an all-zero placeholder
    # (and a unit quaternion) instead of a measured TCP pose.  Never present
    # that sentinel as the robot's real location.
    try:
        values = [float(pose[key]) for key in keys]
        if all(abs(value) < 1e-9 for value in values):
            return "机械臂位姿接口返回全零占位值，当前无法确认实际 TCP 位置。"
    except (TypeError, ValueError):
        return "机械臂实际 TCP 位姿数据格式异常，当前无法确认位置。"
    return (
        "机械臂当前 TCP 位姿为 "
        f"x={float(pose['x']):.4f} m，y={float(pose['y']):.4f} m，z={float(pose['z']):.4f} m；"
        f"rx={float(pose['rx']):.4f}，ry={float(pose['ry']):.4f}，rz={float(pose['rz']):.4f} rad。"
    )


def _system_usage() -> str:
    try:
        import psutil
        vm = psutil.virtual_memory()
        cpu = psutil.cpu_percent(interval=0.15)
        process = psutil.Process(os.getpid()).memory_info().rss / (1024 * 1024)
        return (
            f"本机内存已使用 {vm.percent:.1f}%（{vm.used / (1024 ** 3):.1f}/"
            f"{vm.total / (1024 ** 3):.1f} GB），CPU {cpu:.1f}%；"
            f"Agent 进程约占 {process:.0f} MB。"
        )
    except Exception as exc:
        return f"本机资源暂时无法读取：{exc}"


def _gpu_usage() -> dict[str, Any]:
    """Read VRAM specifically; system RAM is intentionally not substituted."""
    try:
        import torch
        if torch.cuda.is_available():
            devices = []
            for index in range(torch.cuda.device_count()):
                free, total = torch.cuda.mem_get_info(index)
                allocated = torch.cuda.memory_allocated(index)
                reserved = torch.cuda.memory_reserved(index)
                used = int(total - free)
                devices.append({
                    "index": index,
                    "name": torch.cuda.get_device_name(index),
                    "used_bytes": used,
                    "total_bytes": int(total),
                    "allocated_bytes": int(allocated),
                    "reserved_bytes": int(reserved),
                    "usage_percent": (used / total * 100.0) if total else 0.0,
                })
            return {"source": "torch.cuda", "devices": devices}
    except Exception:
        pass
    # Keep a useful answer on hosts without a CUDA-enabled torch build.
    try:
        completed = __import__("subprocess").run(
            ["nvidia-smi", "--query-gpu=name,memory.used,memory.total,utilization.gpu", "--format=csv,noheader,nounits"],
            capture_output=True, text=True, timeout=3, check=True,
        )
        devices = []
        for line in completed.stdout.splitlines():
            fields = [item.strip() for item in line.split(",")]
            if len(fields) >= 4:
                used, total = float(fields[1]), float(fields[2])
                devices.append({"name": fields[0], "used_mb": used, "total_mb": total, "usage_percent": used / total * 100.0 if total else 0.0, "gpu_utilization_percent": float(fields[3])})
        if devices:
            return {"source": "nvidia-smi", "devices": devices}
    except Exception:
        pass
    return {"source": "unavailable", "devices": [], "error": "当前主机没有可读取的 CUDA/NVIDIA 显存信息"}


def _format_gpu_usage() -> tuple[str, dict[str, Any]]:
    data = _gpu_usage()
    devices = data.get("devices") or []
    if not devices:
        return "当前无法读取显存占用（这不是内存占用率）。", data
    parts = []
    for item in devices:
        if "used_bytes" in item:
            used = float(item["used_bytes"]) / (1024 ** 3)
            total = float(item["total_bytes"]) / (1024 ** 3)
            parts.append(f"GPU{item.get('index', 0)} {item.get('name', '')}：{used:.2f}/{total:.2f} GB（{float(item.get('usage_percent', 0)):.1f}%）")
        else:
            parts.append(f"{item.get('name', 'GPU')}：{float(item.get('used_mb', 0)):.0f}/{float(item.get('total_mb', 0)):.0f} MB（{float(item.get('usage_percent', 0)):.1f}%）")
    return "当前显存占用：" + "；".join(parts) + "。", data


def _agent_control(control: str, *, point: str | None = None) -> dict[str, Any]:
    if control == "move_arm":
        point_name = str(point or "").strip().lower()
        base = str(CONFIG.get("worker_control_url") or CONFIG.get("worker_status_url", "")).rstrip("/")
        if base.endswith("/api/status"):
            base = base[:-len("/api/status")]
        try:
            response = requests.post(base + "/api/control/move", json={"point": point_name}, timeout=95)
            payload = response.json() if response.content else {}
            if not response.ok or not payload.get("success", False):
                return {"reply": f"固定点位控制没有执行：{payload.get('error') or response.text}", "data": payload}
            labels = {"home": "初始位", "initial": "初始位", "pick_photo": "抓取拍照位", "tray_photo": "托盘拍照位"}
            return {"reply": f"机械臂已到达{labels.get(point_name, point_name)}。", "data": payload}
        except Exception as exc:
            return {"reply": f"固定点位控制服务暂时无法调用：{exc}", "data": {"error": str(exc)}}
    if control not in {"gripper_open", "gripper_close"}:
        return {"reply": "我暂时不支持这个控制动作。", "data": {}}
    position = 100 if control == "gripper_open" else 0
    base = str(CONFIG.get("worker_control_url") or CONFIG.get("worker_status_url", "")).rstrip("/")
    if base.endswith("/api/status"):
        base = base[:-len("/api/status")]
    url = base + "/api/control/gripper"
    try:
        response = requests.post(
            url,
            json={
                "position": position,
                "force": int(CONFIG.get("gripper_control_force", 75)),
            },
            timeout=12,
        )
        payload = response.json() if response.content else {}
        if not response.ok or not payload.get("success", False):
            return {"reply": f"夹爪控制没有执行：{payload.get('error') or response.text}", "data": payload}
        action = "打开" if position else "关闭"
        return {"reply": f"夹爪已{action}。", "data": payload}
    except Exception as exc:
        return {"reply": f"夹爪控制服务暂时无法调用：{exc}", "data": {"error": str(exc)}}


def _confirm_tray_space_released() -> dict[str, Any]:
    """Pass an explicit operator confirmation to the waiting Worker."""
    base = str(CONFIG.get("worker_control_url") or CONFIG.get("worker_status_url", "")).rstrip("/")
    if base.endswith("/api/status"):
        base = base[:-len("/api/status")]
    try:
        response = requests.post(base + "/api/control/tray-space-released", json={}, timeout=8)
        payload = response.json() if response.content else {}
        if not response.ok or not payload.get("success", False):
            return {"reply": payload.get("error") or "当前没有处于等待托盘空穴的任务。", "data": payload}
        if payload.get("queued"):
            return {"reply": "已收到你释放托盘穴位的说明。通知已排队，Worker 检查到托盘已满时会立即去拍照位复核并继续整理。", "data": payload}
        return {"reply": "已收到你释放托盘穴位的说明。我让 Worker 去托盘拍照位重新确认，确认有空穴后会继续整理。", "data": payload}
    except Exception as exc:
        return {"reply": f"托盘释放通知暂时没有送到 Worker：{exc}", "data": {"error": str(exc)}}


def _inspect_tray() -> dict[str, Any]:
    """Move to the tray pose and perform a fresh point-cloud inspection.

    ``query_tray_status`` deliberately remains a cache-only read.  This
    separate capability is the explicit physical action behind phrases such
    as “去看一眼托盘” so the Agent cannot mistake an empty Worker cache for a
    failed vision algorithm.
    """
    global LAST_AGENT_TRAY_RESULT, LAST_AGENT_TRAY_SNAPSHOT_ID, LAST_AGENT_TRAY_OVERLAY_URL
    try:
        worker_payload = _worker_status()
    except Exception as exc:
        return {"reply": f"我暂时读不到 Worker 状态，无法安全触发托盘识别：{exc}", "data": {"success": False, "error": str(exc)}}
    worker = worker_payload.get("worker") or {}
    worker_status = str(worker.get("status") or "UNKNOWN").upper()
    if worker_status not in {"IDLE", "ERROR", "DEGRADED"}:
        return {
            "reply": f"Worker 当前处于 {worker_status}，正在执行或等待中的任务不能插入独立托盘识别；我先保留当前任务。",
            "data": {"success": False, "error": "WORKER_BUSY", "worker_status": worker_status},
        }

    move_result = _agent_control("move_arm", point="tray_photo")
    move_data = move_result.get("data") if isinstance(move_result, dict) else None
    if not isinstance(move_data, dict) or not move_data.get("success", False):
        return {
            "reply": f"我没有触发托盘识别：{move_result.get('reply') or '机械臂未能到达托盘拍照位'}",
            "data": {"success": False, "stage": "move", "move": move_result},
        }

    pose = move_data.get("pose")
    if not isinstance(pose, dict) or not all(key in pose for key in ("x", "y", "z", "rx", "ry", "rz")):
        try:
            refreshed = _worker_status()
            pose = (((refreshed.get("arm") or {}).get("live") or {}).get("actual_tcp_pose"))
        except Exception:
            pose = None
    if not isinstance(pose, dict) or not all(key in pose for key in ("x", "y", "z", "rx", "ry", "rz")):
        return {"reply": "机械臂已经到达托盘观察位，但没有拿到完整 TCP 位姿，暂未采集快照。", "data": {"success": False, "stage": "pose"}}

    camera_base = str(CONFIG.get("camera_url") or "http://192.168.10.243:8000").rstrip("/")
    try:
        snapshot_response = requests.post(
            camera_base + "/api/cameras/pick/snapshots",
            json={"robot_pose": pose, "purpose": "agent_tray_inspect"},
            timeout=12,
        )
        snapshot_payload = snapshot_response.json() if snapshot_response.content else {}
        if not snapshot_response.ok or not snapshot_payload.get("snapshot_id"):
            return {"reply": f"托盘拍照没有完成：{snapshot_payload.get('error', {}).get('message') or snapshot_response.text}", "data": {"success": False, "stage": "snapshot", "camera": snapshot_payload}}
        snapshot_id = str(snapshot_payload["snapshot_id"])
        vision_response = requests.post(
            camera_base + "/api/vision/aruco_tray",
            json={"snapshot_id": snapshot_id},
            timeout=45,
        )
        vision = vision_response.json() if vision_response.content else {}
        if not vision_response.ok or not vision.get("success", False):
            message = (vision.get("error") or {}).get("message") if isinstance(vision.get("error"), dict) else None
            return {"reply": f"新快照已取得，但 ArUco 托盘识别未通过：{message or vision_response.text}", "data": {"success": False, "stage": "vision", "snapshot": snapshot_payload, "vision": vision}}
    except requests.RequestException as exc:
        return {"reply": f"托盘识别服务暂时无法调用：{exc}", "data": {"success": False, "stage": "request", "error": str(exc)}}

    pockets = [p for p in (vision.get("pockets") or []) if isinstance(p, dict)]
    status_text = "，".join(f"P{p.get('id')}={str(p.get('status') or 'UNKNOWN').upper()}" for p in pockets)
    empty = vision.get("empty_pocket_ids") or []
    occupied = vision.get("occupied_pocket_ids") or []
    unknown = vision.get("unknown_pocket_ids") or []
    tray_pose = ((vision.get("tray") or {}).get("pose_base") or {})
    reply = f"我已在托盘拍照位完成最新 ArUco 标记识别：{status_text or '没有返回穴位数据'}。空穴位 {empty or '无'}，占用穴位 {occupied or '无'}"
    if unknown:
        reply += f"，暂不确定 {unknown}"
    if tray_pose.get("yaw") is not None:
        reply += f"；托盘方向 yaw={float(tray_pose['yaw']):.3f} rad。"
    else:
        reply += "。"
    overlay = vision.get("overlay_url")
    data = {
        "success": True,
        "snapshot_id": snapshot_id,
        "snapshot": snapshot_payload,
        "vision": _compact_tray_result(vision),
        "overlay_url": camera_base + str(overlay) if overlay and str(overlay).startswith("/") else overlay,
    }
    LAST_AGENT_TRAY_RESULT = dict(vision)
    LAST_AGENT_TRAY_SNAPSHOT_ID = snapshot_id
    LAST_AGENT_TRAY_OVERLAY_URL = data["overlay_url"]
    return {"reply": reply, "data": data}


def _thought_for(node: str | None, worker: dict[str, Any], vision: dict[str, Any] | None) -> str | None:
    """Turn a physical node plus live measurements into a natural update.

    The worker remains a deterministic state machine, but the user-facing
    explanation is generated from what just happened rather than exposing a
    rigid pre-authored task queue.
    """
    base = NODE_THOUGHTS.get(node or "")
    cycle = int(worker.get("cycle") or 0)
    grasped = int(worker.get("grasped_count") or 0)
    placed = int(worker.get("placed_count") or 0)
    recovery = int(worker.get("recovery_count") or 0)
    if node == "PICK_OBSERVE" and cycle > 1:
        return f"第 {cycle} 轮重新观察开始；前面已确认抓取 {grasped} 件、放置 {placed} 件，我现在只根据新画面判断桌面是否还有目标。"
    if node == "PICK_OBSERVE":
        return "机械臂已到观察位，我先等它稳定下来，再用当前这一帧判断桌面目标。"
    if node == "OBJECT_DETECTING" and cycle > 1 and not isinstance(vision, dict):
        return f"第 {cycle} 轮的视觉数据还没完整回来，我重新取当前帧，避免把旧结果当成新目标。"
    if node == "OBJECT_DETECTING" and isinstance(vision, dict):
        if vision.get("status") == "NO_OBJECTS":
            return f"这一帧没有找到满足深度条件的目标；已完成放置 {placed} 件，我会再确认一次，不把一次空帧直接当成结束。"
        target = vision.get("target_base")
        if isinstance(target, dict):
            method = (vision.get("depth_filter") or {}).get("grasp_point_method")
            detail = "最高点云区域" if method == "HIGHEST_POINT_CLOUD" else "掩码中心和有效深度"
            return f"当前帧确认到一个目标，我用{detail}得到基座坐标，正在核对末端方向后再靠近。"
    if node == "GRASPING" and isinstance(vision, dict):
        method = (vision.get("depth_filter") or {}).get("grasp_point_method")
        if method == "HIGHEST_POINT_CLOUD":
            return "这个目标轮廓不规则，我采用有效点云的最高区域作为抓取参考，正在靠近。"
        if method == "MASK_CENTER":
            return "这个目标形状比较规整，我采用掩码中心并结合局部深度，正在靠近。"
    if node == "GRASPING":
        return f"抓取动作正在执行；这是第 {cycle or 1} 轮，我会等夹爪反馈稳定后再决定是否继续。"
    if node == "TRAY_OBSERVE" and isinstance(vision, dict) and isinstance(vision.get("pockets"), list):
        empty = vision.get("empty_pocket_ids") or []
        occupied = vision.get("occupied_pocket_ids") or []
        selected = vision.get("selected_empty_pocket_id")
        chosen = f"，当前候选是 P{selected}" if selected is not None else "，暂时没有可直接使用的穴位"
        return f"我正在托盘拍照位核对六个穴位：目前看到 {len(empty)} 个空穴、{len(occupied)} 个占用穴位{chosen}。"
    if node == "TRAY_OBSERVE":
        return "机械臂已经到托盘观察位，我正在等点云结果回来，再决定具体放置位置。"
    if node == "PLACING":
        placement = worker.get("last_place") or {}
        tray_yaw = placement.get("tray_yaw")
        if tray_yaw is None and isinstance(vision, dict):
            tray_yaw = (vision.get("tray") or {}).get("pose_base", {}).get("yaw")
        if tray_yaw is not None:
            pocket_id = placement.get("pocket_id")
            pocket_text = f" P{pocket_id}" if pocket_id is not None else "目标穴位"
            opening = placement.get("gripper_position")
            opening_text = f"，释放开度 {float(opening):.0f}" if opening is not None else ""
            return f"我已根据托盘当前方向把末端转到约 {float(tray_yaw):.3f} rad，正在对准{pocket_text}{opening_text}并下到计算出的高度。"
    if node == "PLACING":
        return "放置动作正在进行，我会在夹爪真正到达穴位上方后才释放。"
    if node == "PLACE_VERIFY":
        tray = vision if isinstance(vision, dict) else worker.get("last_tray_result")
        if isinstance(tray, dict) and isinstance(tray.get("pockets"), list):
            occupied = len(tray.get("occupied_pocket_ids") or [])
            return f"物体已经释放，我正在用新的托盘画面复核落点；当前已确认 {occupied} 个穴位有物体。"
        return "物体已经释放，我正在重新取托盘画面确认它确实落入穴位。"
    if node == "WAIT_TRAY_SPACE":
        next_item = int(worker.get("grasped_count") or 0) + 1
        return f"六个穴位暂时都被占用，但最新桌面画面仍有目标；我先不抓取第 {next_item} 件，等待你释放穴位后再复核。"
    if node == "TRAY_SPACE_CONFIRMED":
        tray = worker.get("last_tray_result")
        empty = tray.get("empty_pocket_ids") if isinstance(tray, dict) else []
        return f"我已经收到新的托盘画面，确认释放后出现空穴 {empty or '待确认'}，接下来回到桌面继续判断。"
    if node in {"ROBOT_RECOVERY", "ROBOT_RECOVERY_WAIT"}:
        return f"我检测到机械臂安全状态需要处理，当前不会重复发运动指令；已记录恢复次数 {recovery}，状态允许后再继续。"
    # A tray retry is performed in-place at tray_photo while the gripper
    # remains closed.  Handle it before the generic recovery text so the UI
    # does not suggest that the arm went back to the pick observation pose.
    if node in {"TRAY_RETRY", "TRAY_RECHECK", "TRAY_UNAVAILABLE"}:
        attempt_text = f"这是第 {recovery} 次自动恢复" if recovery else "我正在做一次补充确认"
        return f"托盘画面暂时没有给出足够确定的穴位结果，{attempt_text}；机械臂仍留在托盘观察位，夹爪保持闭合，不回到抓取画面。"
    if node in {"VISION_RETRY", "GRASP_RETRY", "TRAY_RETRY", "TRAY_RECHECK", "PLACE_RETRY", "PLACE_RECHECK", "PICK_RETRY"}:
        count = int(worker.get("recovery_count") or 0)
        if count:
            return f"刚才的反馈不够确定，我已经自动恢复第 {count} 次；我会根据新的设备和视觉结果决定下一步，不重复刚才的盲动作。"
    return base


def _calibration_status() -> dict[str, Any]:
    """Read the same calibration file used by camera and grasp services.

    Keeping this as a read-only Agent tool makes a calibration question a
    grounded answer instead of asking Qwen3 to remember a matrix.
    """
    path = HERE.parent / "camera_vision" / "handeye_calibration.json"
    payload = json.loads(path.read_text(encoding="utf-8"))
    rows = []
    for name, arm in (payload.get("arms") or {}).items():
        rows.append({
            "arm": name,
            "robot_ip": arm.get("robot_ip"),
            "camera_serial": arm.get("camera_serial"),
            "tcp_T_camera": arm.get("tcp_T_camera"),
        })
    return {"schema_version": payload.get("schema_version"), "arms": rows, "path": str(path)}


_PROGRESS_NODE_LABELS = {
    "PRECHECK": "设备与任务准备",
    "PICK_OBSERVE": "回到抓取观察位",
    "OBJECT_DETECTING": "识别桌面物体与抓取姿态",
    "GRASPING": "靠近并抓取物体",
    "GRASP_MISSED": "确认抓取反馈",
    "TRAY_OBSERVE": "读取托盘 ArUco 标记并按可见性判断穴位",
    "TRAY_CAPACITY_CHECK": "在抓取前确认托盘是否还有空穴",
    "TRAY_CAPACITY_RETRY": "重新确认托盘容量",
    "TRAY_RETRY": "重新确认托盘穴位",
    "TRAY_RECHECK": "复核托盘识别结果",
    "TRAY_UNAVAILABLE": "等待可靠的可用穴位",
    "PLACING": "对准穴位并放置物体",
    "PLACE_VERIFY": "复核物体是否落入穴位",
    "PLACE_RETRY": "恢复放置动作",
    "PLACE_RECHECK": "重新确认放置结果",
    "VISION_RETRY": "重新获取视觉结果",
    "PICK_RETRY": "恢复抓取观察",
    "TABLE_EMPTY": "确认桌面已经清空",
    "WAIT_TRAY_SPACE": "等待人工释放托盘穴位",
    "TRAY_SPACE_CONFIRMED": "确认释放后的可用穴位",
    "HOLDING_OBJECT_UNRESOLVED": "确认夹爪中未完成放置的物体",
    "ROBOT_RECOVERY": "处理机械臂安全状态",
    "ROBOT_RECOVERY_WAIT": "等待机械臂恢复后重试",
}


def _task_from_worker(worker: dict[str, Any]) -> tuple[str | None, dict[str, Any] | None]:
    """Resolve the live/last task and tolerate TMS being briefly unavailable."""
    task_id = worker.get("task_id") or worker.get("last_task_id") or LAST_TASK_ID
    if not task_id:
        return None, None
    try:
        task = tms_request("GET", f"/tasks/{task_id}")
        return str(task_id), task if isinstance(task, dict) else None
    except Exception:
        return str(task_id), None


def _agent_task_progress() -> dict[str, Any]:
    """Return a grounded, human-readable progress report for the current task."""
    try:
        payload = _worker_status()
    except Exception as exc:
        return {"reply": f"我暂时读不到 Worker 的任务进度：{exc}", "data": {"error": str(exc)}}
    worker = payload.get("worker") or {}
    arm = payload.get("arm") or {}
    live_arm = arm.get("live") or {}
    claw = live_arm.get("claw") if isinstance(live_arm, dict) else None
    task_id, task = _task_from_worker(worker)
    if not task_id:
        # A worker restart intentionally clears its in-memory last_task_id.
        # Recover an actually running task from TMS instead of reporting an
        # ambiguous "not read" status.
        try:
            active_page = tms_request("GET", "/tasks", params={"page": 1, "page_size": 20, "status": "running"}) or {}
            active_items = active_page.get("items", []) if isinstance(active_page, dict) else []
            if active_items:
                task = active_items[0]
                task_id = str(task.get("id") or "") or None
        except Exception:
            pass
    tms_status = (task or {}).get("status")
    worker_status = worker.get("status") or "UNKNOWN"
    node = worker.get("node")
    node_label = _PROGRESS_NODE_LABELS.get(str(node), str(node) if node else "尚未进入具体动作")
    cycle = int(worker.get("cycle") or 0)
    grasped = int(worker.get("grasped_count") or 0)
    placed = int(worker.get("placed_count") or 0)
    recovery = int(worker.get("recovery_count") or 0)
    uncertain = int(worker.get("placement_uncertain_count") or 0)
    unplaced = int(worker.get("unplaced_count") or 0)
    parts = []
    if task_id:
        parts.append(f"任务 {task_id}")
    if task_id:
        parts.append(f"TMS 状态为 {tms_status or '已登记'}，Worker 当前为 {worker_status}")
        parts.append(f"正在{node_label}")
    else:
        parts.append(f"当前没有正在执行的 TMS 整理任务，Worker 处于{worker_status}状态")
    if cycle:
        parts.append(f"这是第 {cycle} 轮判断")
    parts.append(f"累计抓取 {grasped} 件、确认放置 {placed} 件")
    if worker.get("snapshot_purpose"):
        purpose = {"unorder_pick": "抓取观察画面", "tray_detect": "托盘识别画面", "tray_verify": "放置复核画面"}.get(str(worker.get("snapshot_purpose")), str(worker.get("snapshot_purpose")))
        parts.append(f"最近使用的是{purpose}")
    if recovery or uncertain or unplaced:
        parts.append(f"自动恢复 {recovery} 次，放置待确认 {uncertain} 次，未稳定放置 {unplaced} 件")
    if worker.get("last_error"):
        parts.append(f"最近反馈：{worker['last_error']}")
    if isinstance(claw, dict) and claw.get("amplitude") is not None:
        amplitude = float(claw["amplitude"])
        # The device feedback is useful even when the worker has no active
        # task.  An intermediate opening is intentionally described as
        # uncertain, never as a fabricated confirmed hold.
        if amplitude <= 1.0:
            parts.append("当前夹爪反馈为闭合")
        elif amplitude >= 95.0:
            parts.append("当前夹爪反馈为接近全开")
        else:
            parts.append(f"当前夹爪开度约 {amplitude:.1f}，是否夹持物体需结合 Worker 携带记录确认")
    if worker_status == "WAITING_TRAY_SPACE" or str(node) == "WAIT_TRAY_SPACE":
        parts.append("请释放一个或多个托盘穴位后告诉我，我会让 Worker 去托盘拍照位复核并继续")
    if str(node) == "TRAY_OBSERVE" or str(worker.get("snapshot_purpose")) in {"tray_detect", "tray_verify"}:
        tray = worker.get("last_tray_result") or worker.get("vision_result")
        if isinstance(tray, dict) and isinstance(tray.get("pockets"), list):
            empty = tray.get("empty_pocket_ids") or []
            occupied = tray.get("occupied_pocket_ids") or []
            parts.append(f"托盘当前识别到 {len(empty)} 个空穴、{len(occupied)} 个占用穴位")
            selected = tray.get("selected_empty_pocket_id")
            if selected is not None:
                parts.append(f"当前候选穴位为 P{selected}")
    worker_for_model = dict(worker)
    if isinstance(worker_for_model.get("last_tray_result"), dict):
        worker_for_model["last_tray_result"] = _compact_tray_result(worker_for_model["last_tray_result"])
    if isinstance(worker_for_model.get("vision_result"), dict) and isinstance(worker_for_model["vision_result"].get("pockets"), list):
        worker_for_model["vision_result"] = _compact_tray_result(worker_for_model["vision_result"])
    return {
        "reply": "；".join(parts) + "。",
        "data": {
            "task_id": task_id,
            "task": task,
            "worker": worker_for_model,
            "node_label": node_label,
        },
    }


def _compact_tray_result(tray: dict[str, Any]) -> dict[str, Any]:
    """Keep model context small while retaining every fact needed to answer."""
    pockets = []
    for pocket in tray.get("pockets") or []:
        if not isinstance(pocket, dict):
            continue
        item = {
            "id": pocket.get("id"),
            "status": pocket.get("status"),
            "classification": pocket.get("classification"),
            "row": pocket.get("row"),
            "column": pocket.get("column"),
            "center_px": pocket.get("center_px"),
            "center_base_top_m": pocket.get("center_base_top_m"),
            "place_pose_base": pocket.get("place_pose_base"),
        }
        pockets.append(item)
    return {
        "success": tray.get("success"),
        "snapshot_id": tray.get("snapshot_id"),
        "captured_at": tray.get("captured_at"),
        "method": tray.get("method"),
        "tray": tray.get("tray"),
        "pockets": pockets,
        "empty_pocket_ids": tray.get("empty_pocket_ids") or [],
        "occupied_pocket_ids": tray.get("occupied_pocket_ids") or [],
        "unknown_pocket_ids": tray.get("unknown_pocket_ids") or [],
        "selected_empty_pocket_id": tray.get("selected_empty_pocket_id"),
        "quality": tray.get("quality"),
        "overlay_url": tray.get("overlay_url"),
    }


def _agent_tray_status() -> dict[str, Any]:
    """Report only tray vision facts; never substitute arm state for them."""
    try:
        payload = _worker_status()
    except Exception as exc:
        return {"reply": f"我暂时读不到托盘视觉状态：{exc}", "data": {"error": str(exc)}}
    worker = payload.get("worker") or {}
    tray = worker.get("last_tray_result")
    if not isinstance(tray, dict):
        tray = LAST_AGENT_TRAY_RESULT
    if not isinstance(tray, dict):
        current = worker.get("vision_result")
        if isinstance(current, dict) and isinstance(current.get("pockets"), list):
            tray = current
    if not isinstance(tray, dict) or not isinstance(tray.get("pockets"), list):
        return {
            "reply": "当前没有有效的托盘 ArUco 识别结果，所以我不能可靠判断六个穴位的状态。",
            "data": {
                "available": False,
                "snapshot_id": worker.get("last_tray_snapshot_id") or LAST_AGENT_TRAY_SNAPSHOT_ID,
                "snapshot_purpose": worker.get("last_tray_snapshot_purpose"),
            },
        }
    pockets = tray.get("pockets") or []
    status_parts = []
    for pocket in pockets:
        if not isinstance(pocket, dict):
            continue
        pocket_id = pocket.get("id")
        status = str(pocket.get("status") or "UNKNOWN").upper()
        status_parts.append(f"P{pocket_id}={status}")
    empty = [int(x) for x in (tray.get("empty_pocket_ids") or [])]
    occupied = [int(x) for x in (tray.get("occupied_pocket_ids") or [])]
    unknown = [int(x) for x in (tray.get("unknown_pocket_ids") or [])]
    selected_id = tray.get("selected_empty_pocket_id")
    selected = next((p for p in pockets if str(p.get("id")) == str(selected_id)), None)
    center = selected.get("center_base_top_m") if isinstance(selected, dict) else None
    yaw = ((tray.get("tray") or {}).get("pose_base") or {}).get("yaw")
    reply = f"最近一次托盘 ArUco 标记识别结果：" + "，".join(status_parts) + f"。空穴位 {empty or '无'}，占用穴位 {occupied or '无'}"
    if unknown:
        reply += f"，暂不确定 {unknown}"
    if selected_id is not None:
        reply += f"；当前选择 P{selected_id}"
        if isinstance(center, list) and len(center) == 3:
            reply += f"，穴位中心基座坐标 x={float(center[0]):.4f}、y={float(center[1]):.4f}、z={float(center[2]):.4f}"
    if yaw is not None:
        reply += f"；托盘方向 yaw={float(yaw):.3f} rad"
    reply += "。"
    return {
        "reply": reply,
        "data": {
            "available": True,
            "snapshot_id": tray.get("snapshot_id") or worker.get("last_tray_snapshot_id"),
            "snapshot_purpose": worker.get("last_tray_snapshot_purpose") or worker.get("snapshot_purpose"),
            "method": tray.get("method"),
            **_compact_tray_result(tray),
            "empty_pocket_ids": empty,
            "occupied_pocket_ids": occupied,
            "unknown_pocket_ids": unknown,
            "selected_empty_pocket_id": selected_id,
            "overlay_url": worker.get("last_tray_overlay_url") or worker.get("overlay_url") or LAST_AGENT_TRAY_OVERLAY_URL,
        },
    }


def _agent_query(query: str, *, task_id: str | None = None) -> dict[str, Any]:
    """Answer read-only operational questions from live local services."""
    query = str(query or "worker").lower()
    if query == "memory":
        return {"reply": _system_usage(), "data": {"source": "local_psutil"}}
    if query == "gpu":
        reply, data = _format_gpu_usage()
        return {"reply": reply, "data": data}
    if query == "camera":
        try:
            response = requests.get(
                str(CONFIG.get("camera_url", "http://192.168.10.243:8000")).rstrip("/") + "/health",
                timeout=3,
            )
            payload = response.json()
            cameras = payload.get("cameras", {}) if isinstance(payload, dict) else {}
            pick = cameras.get("pick", {}) if isinstance(cameras, dict) else {}
            if pick.get("running"):
                return {
                    "reply": f"相机服务在线，当前帧号 {pick.get('frame_number')}，最近一帧约 {float(pick.get('seconds_since_last_frame', 0.0)):.2f} 秒前。",
                    "data": payload,
                }
            return {"reply": "相机服务已响应，但当前没有稳定采集画面。", "data": payload}
        except Exception as exc:
            return {"reply": f"相机服务暂时无法读取：{exc}", "data": {"error": str(exc)}}
    if query == "calibration":
        try:
            data = _calibration_status()
            arm = (data.get("arms") or [{}])[0]
            matrix = arm.get("tcp_T_camera")
            return {
                "reply": f"当前使用 {arm.get('camera_serial', '未知相机')} 的 tcp_T_camera 手眼矩阵：{json.dumps(matrix, ensure_ascii=False)}。",
                "data": data,
            }
        except Exception as exc:
            return {"reply": f"手眼标定文件暂时无法读取：{exc}", "data": {"error": str(exc)}}
    if query == "tms_stats":
        try:
            overview = tms_request("GET", "/monitor/overview") or {}
            # The monitor endpoint provides all counters in one authenticated
            # request, avoiding a second source of truth in the Agent.
            reply = (
                f"TMS 当前共有 {overview.get('task_total', 0)} 条任务记录（包含历史任务）；"
                f"待领取 {overview.get('task_pending', 0)} 个，执行中 {overview.get('task_running', 0)} 个，"
                f"已领取 {overview.get('task_claimed', 0)} 个。"
                f"今天新建 {overview.get('task_today', 0)} 个，其中完成 {overview.get('task_completed_today', 0)} 个、"
                f"失败 {overview.get('task_failed_today', 0)} 个。"
            )
            # Add the current task summary when the caller asks what is active.
            running_page = tms_request("GET", "/tasks", params={"page": 1, "page_size": 20, "status": "running"}) or {}
            items = running_page.get("items", []) if isinstance(running_page, dict) else []
            if items:
                reply += " 当前执行任务：" + "；".join(
                    f"{item.get('name') or item.get('task_no') or item.get('id')}（{item.get('status')}）" for item in items[:5]
                ) + "。"
            else:
                reply += " 当前没有正在执行的任务。"
            recent_page = tms_request("GET", "/tasks", params={"page": 1, "page_size": 5}) or {}
            recent = recent_page.get("items", []) if isinstance(recent_page, dict) else []
            if recent:
                reply += " 最近任务明细：" + "；".join(
                    f"{item.get('task_no') or item.get('id')}（{item.get('status')}，创建 {item.get('created_at') or '未知'}，开始 {item.get('started_at') or '未开始'}，结束 {item.get('finished_at') or '未结束'}）"
                    for item in recent
                ) + "。"
            return {"reply": reply, "data": {"overview": overview, "running": items, "recent": recent}}
        except Exception as exc:
            return {"reply": f"TMS 统计暂时无法读取：{exc}", "data": {"error": str(exc)}}
    if query == "tms_task_details":
        try:
            worker = (_worker_status().get("worker") or {})
        except Exception:
            worker = {}
        requested_id = str(task_id or worker.get("task_id") or worker.get("last_task_id") or LAST_TASK_ID or "").strip()
        task = None
        if requested_id:
            try:
                task = tms_request("GET", f"/tasks/{requested_id}")
            except Exception:
                task = None
            if task_id and not isinstance(task, dict):
                return {
                    "reply": f"TMS 中不存在 UUID 为 {requested_id} 的任务；我不会把它当成已创建任务。",
                    "data": {"available": False, "requested_task_id": requested_id},
                }
        if not isinstance(task, dict):
            page = tms_request("GET", "/tasks", params={"page": 1, "page_size": 1}) or {}
            rows = page.get("items", []) if isinstance(page, dict) else []
            task = rows[0] if rows else None
        if not isinstance(task, dict):
            return {"reply": "TMS 当前还没有可查询的任务记录。", "data": {"available": False}}
        task_no = task.get("task_no") or task.get("id") or "未知"
        reply = (
            f"TMS 任务 {task_no}（UUID {task.get('id') or '未知'}）：状态 {task.get('status') or '未知'}；"
            f"创建时间 {task.get('created_at') or '未知'}；"
            f"开始时间 {task.get('started_at') or '尚未开始'}；"
            f"结束时间 {task.get('finished_at') or '尚未结束'}。"
        )
        if task.get("error_message"):
            reply += f"失败/异常信息：{task['error_message']}。"
        subtasks = task.get("subtasks") or []
        if subtasks:
            reply += " 子任务时间：" + "；".join(
                f"第 {int(item.get('seq', 0)) + 1} 步 {item.get('status') or '未知'}（开始 {item.get('started_at') or '未开始'}，结束 {item.get('completed_at') or '未结束'}）"
                for item in subtasks if isinstance(item, dict)
            ) + "。"
        return {"reply": reply, "data": {"task": task}}
    if query == "tms_devices":
        try:
            page = tms_request(
                "GET",
                "/devices",
                params={"page": 1, "page_size": 100},
            ) or {}
            devices = page.get("items", []) if isinstance(page, dict) else []
            if not devices:
                return {
                    "reply": "TMS 设备管理当前没有登记设备。",
                    "data": page,
                }
            online = [item for item in devices if str(item.get("status", "")).lower() == "online"]
            parts = []
            for item in devices:
                name = item.get("name") or item.get("code") or item.get("id") or "未命名设备"
                code = item.get("code")
                kind = item.get("device_type") or "设备"
                status = str(item.get("status") or "unknown").lower()
                status_text = {"online": "在线", "offline": "离线", "disabled": "已禁用"}.get(status, status)
                suffix = f"（编号 {code}）" if code and code != name else ""
                parts.append(f"{name}{suffix}：{status_text}，类型 {kind}")
            reply = f"TMS 设备管理共登记 {len(devices)} 台设备，当前在线 {len(online)} 台。" + "；".join(parts) + "。"
            return {"reply": reply, "data": {"devices": devices, "online_count": len(online), "total": len(devices)}}
        except Exception as exc:
            return {"reply": f"TMS 设备管理暂时无法读取：{exc}", "data": {"error": str(exc)}}
    if query == "task_progress":
        return _agent_task_progress()
    if query == "tray_status":
        return _agent_tray_status()
    try:
        payload = _worker_status()
    except Exception as exc:
        return {"reply": f"我暂时读不到 Worker 状态：{exc}", "data": {"error": str(exc)}}
    arm = payload.get("arm") or {}
    live = arm.get("live") or {}
    worker = payload.get("worker") or {}
    if query == "arm_pose":
        actual_pose = live.get("actual_tcp_pose")
        reply = _format_pose(actual_pose)
        if reply.startswith("机械臂位姿接口返回全零") or reply.startswith("机械臂实际 TCP 位姿数据格式异常"):
            return {"reply": reply, "data": live}
        joints = live.get("actual_joint_pose")
        if isinstance(joints, list) and joints:
            reply += " 当前关节角为 " + ", ".join(f"{float(value):.4f}" for value in joints) + " rad。"
        robot_state = live.get("robot_state")
        if robot_state:
            reply += f" 机械臂状态：{robot_state}。"
        return {"reply": reply, "data": live}
    if query == "arm_diagnostics":
        state = live.get("robot_state") or "未知"
        estop = live.get("estop_reason") or "未知"
        acc = live.get("actual_joint_acc")
        torque = live.get("actual_joint_torque")
        phy = live.get("phy_data")
        detail = f"机械臂状态：{state}；安全原因：{estop}。"
        if isinstance(acc, list):
            detail += " 当前关节加速度为 " + ", ".join(f"{float(v):.4f}" for v in acc) + "。"
        if isinstance(torque, list):
            detail += " 当前关节力矩为 " + ", ".join(f"{float(v):.4f}" for v in torque) + "。"
        if phy is not None:
            detail += f" 物理数据：{json.dumps(phy, ensure_ascii=False)}。"
        return {"reply": detail, "data": live}
    if query == "gripper":
        claw = live.get("claw")
        if isinstance(claw, dict):
            amplitude = claw.get("amplitude")
            force = claw.get("force")
            parts = []
            if amplitude is not None:
                parts.append(f"开度反馈 {float(amplitude):.1f}")
            if force is not None:
                parts.append(f"力反馈 {float(force):.1f}")
            # ``hold_on`` is the claw's hold-mode flag, not proof that an
            # object is being carried.  Describe the physical opening
            # separately so an empty, fully-open claw is not reported as
            # holding the previous object.
            motion = arm.get("motion") or {}
            open_position = float(motion.get("gripper_open_position", 100.0))
            open_tolerance = max(0.0, float(motion.get("gripper_open_tolerance", 5.0)))
            minimum_amplitude = float(motion.get("minimum_grasp_amplitude", 1.0))
            if amplitude is not None:
                amplitude_value = float(amplitude)
                if amplitude_value >= open_position - open_tolerance:
                    parts.append("当前接近全开")
                elif amplitude_value <= minimum_amplitude:
                    parts.append("当前闭合，未检测到开度")
                else:
                    parts.append("当前为中间开度，可能夹持物体")
            if claw.get("hold_on") is not None:
                parts.append("保持模式已开启" if claw.get("hold_on") else "保持模式未开启")
            return {"reply": "夹爪当前状态：" + "，".join(parts) + "。", "data": claw}
        return {"reply": "暂时没有读到夹爪的实时反馈。", "data": {"claw": claw}}
    if query == "retry":
        task_id = str(LAST_TASK_ID or worker.get("last_task_id") or "")
        if not task_id:
            return {"reply": "目前没有可以重试的任务。", "data": {}}
        try:
            current = tms_request("GET", f"/tasks/{task_id}") or {}
            status = str(current.get("status") or "").lower()
            if status == "failed":
                task = tms_request("POST", f"/tasks/{task_id}/retry")
                AUTO_RETRY_COUNTS[task_id] = 0
                return {"reply": "上一轮任务确实失败了，我已将同一任务重新放回待领取队列，Worker 会自动接着处理。", "data": task, "task": task}
            if status in {"pending", "claimed", "running"}:
                return {"reply": f"任务 {task_id} 仍处于 {status}，我不会重复下发。", "data": current}
            # completed/cancelled tasks are closed records.  A request to do
            # the work again must receive a new TMS UUID rather than reviving
            # historical execution state.
            fresh = create_sort_task()
            return {
                "reply": f"上一轮任务 {task_id} 已结束，我已创建新的整理任务 {fresh.get('id')}，Worker 会按新任务执行。",
                "data": fresh,
                "task": fresh,
            }
        except Exception as exc:
            return {"reply": f"重试没有提交成功：{exc}", "data": {"error": str(exc)}}
    task_id = worker.get("task_id") or worker.get("last_task_id") or LAST_TASK_ID
    task_status = None
    if task_id:
        try:
            task_status = tms_request("GET", f"/tasks/{task_id}")
        except Exception:
            task_status = None
    if query == "worker":
        status = worker.get("status", "未知")
        node = worker.get("node") or "尚未开始动作"
        detail = f"Worker 当前为 {status}，正在处理 {node}；累计抓取 {int(worker.get('grasped_count') or 0)} 件、确认放置 {int(worker.get('placed_count') or 0)} 件。"
        if worker.get("cycle"):
            detail += f"当前是第 {int(worker.get('cycle') or 0)} 轮。"
        tray = worker.get("last_tray_result")
        if isinstance(tray, dict) and isinstance(tray.get("pockets"), list):
            detail += f"最近一次托盘结果有 {len(tray.get('empty_pocket_ids') or [])} 个空穴、{len(tray.get('occupied_pocket_ids') or [])} 个占用穴位。"
        if worker.get("recovery_count"):
            detail += f"本轮已经自动恢复 {worker['recovery_count']} 次。"
        if worker.get("last_error") and status not in ("IDLE", "RECOVERING"):
            detail += f"最近一次异常是：{worker['last_error']}。"
        if task_status and task_status.get("status"):
            detail += f"TMS 任务状态为 {task_status['status']}。"
        return {"reply": detail, "data": {"worker": worker, "arm": arm, "task": task_status}}
    return {"reply": "我已经读取当前设备状态，但这个问题暂时没有更具体的查询项。", "data": payload}


@app.get("/health")
def health():
    voice = {}
    for name in ["asr"]:
        try:
            response = requests.get(str(CONFIG[f"{name}_url"]).rstrip("/") + "/health", timeout=2)
            voice[name] = response.json() if response.ok else {"status": "error", "http": response.status_code}
        except Exception as exc:
            voice[name] = {"status": "offline", "error": str(exc)}
    return jsonify({"status": "ok", "module": "agent", "voice": voice})


@app.post("/api/agent/asr")
def asr():
    audio = request.files.get("file")
    if audio is None:
        return jsonify({"success": False, "error": "缺少录音文件"}), 400
    try:
        response = requests.post(
            str(CONFIG["asr_url"]).rstrip("/") + "/api/asr/transcribe",
            files={"file": (audio.filename or "recording.wav", audio.stream, audio.mimetype or "audio/wav")},
            timeout=90,
        )
        response.raise_for_status()
        return jsonify(response.json())
    except Exception as exc:
        return jsonify({"success": False, "error": f"ASR 服务调用失败: {exc}"}), 502


@app.post("/api/agent/commands")
def command():
    payload = request.get_json(silent=True) or {}
    parsed = validate_intent(payload["parsed_intent"] if isinstance(payload.get("parsed_intent"), dict) else map_text_to_intent(str(payload.get("text") or "")))
    if parsed["intent"] == "CREATE_SORT_TASK":
        try:
            task = create_sort_task()
            return jsonify({"success": True, "intent": parsed, "task": task, "virtual_queue": QUEUES[str(task["id"])]})
        except Exception as exc:
            return jsonify({"success": False, "error": {"code": "TMS_CREATE_FAILED", "message": str(exc)}}), 502
    return jsonify({"success": True, "intent": parsed})


@app.post("/api/agent/chat")
def chat():
    """Natural-language chat with autonomous Qwen tool use."""
    payload = request.get_json(silent=True) or {}
    text = str(payload.get("text") or "").strip()
    if not text:
        return jsonify({"success": False, "error": "请输入内容"}), 400
    # This is an explicit physical confirmation, not a knowledge question.
    # Route it directly so a model paraphrase can never hide or invent the
    # worker's accepted/rejected response.
    normalized = text.replace(" ", "")
    release_terms = TRAY_RELEASE_CONFIRMATION_TERMS
    question_terms = ("怎么", "如何", "是否", "有没有", "能不能")
    command_negation_terms = ("不要", "别", "不想", "不用", "无需", "不是要", "没有要", "先不", "暂时不")
    history_items = payload.get("history") if isinstance(payload.get("history"), list) else []
    history_text = "".join(
        str(item.get("content") or "")
        for item in history_items[-8:]
        if isinstance(item, dict)
    ).replace(" ", "")
    # Resolve short follow-ups against the immediately preceding subject.  A
    # user who first asks about the arm and then says only “具体参数” is still
    # asking for the arm's live diagnostics, not a generic model explanation.
    arm_context = any(term in history_text for term in ("机械臂", "机器人", "TCP", "关节角", "夹爪状态"))
    if (
        arm_context
        and any(term in normalized for term in ("具体参数", "详细参数", "这些参数", "刚才的参数", "参数呢"))
        and not any(term in normalized for term in command_negation_terms)
    ):
        tool_result = _execute_agent_tool("query_arm_diagnostics", {})
        return jsonify({
            "success": True,
            "kind": "query",
            "query": "arm_diagnostics",
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE["query_arm_diagnostics"]],
        })
    # Continue an immediately preceding TMS query when the user says only
    # “重新查询/你确定吗/再看一下”.  The subject is already present in the
    # bounded conversation history, so asking again must hit TMS directly.
    tms_context = any(term in history_text for term in ("TMS", "任务记录", "任务总数", "待领取", "正在执行"))
    if (
        tms_context
        and any(term in normalized for term in ("重新查询", "再查询", "查询一下", "重新看", "再看一下", "你确定", "确定吗", "真的吗"))
    ):
        tool_result = _execute_agent_tool("query_tms_tasks", {})
        return jsonify({
            "success": True,
            "kind": "query",
            "query": "tms_stats",
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE["query_tms_tasks"]],
        })
    if (
        any(term in normalized for term in ("具体参数", "详细参数", "这些参数", "刚才的参数", "参数呢"))
        and not any(term in normalized for term in ("机械臂", "机器人", "夹爪", "托盘", "相机", "TMS", "Worker"))
        and not arm_context
    ):
        return jsonify({
            "success": True,
            "kind": "chat",
            "reply": "你想查询哪一个对象的具体参数？可以说明是机械臂、夹爪、托盘、相机还是 TMS。",
        })
    if any(term in normalized for term in release_terms) and not any(term in normalized for term in question_terms):
        tool_result = _execute_agent_tool("confirm_tray_space_released", {})
        return jsonify({
            "success": True,
            "kind": tool_result.get("kind", "control"),
            "control": "confirm_tray_space_released",
            "reply": tool_result.get("reply") or "已收到托盘穴位释放通知。",
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE["confirm_tray_space_released"]],
        })
    # Questions about where/if a task was created must read TMS directly. A
    # previous assistant message is never evidence that a UUID exists.
    task_lookup_terms = (
        "任务新建到哪里", "任务创建到哪里", "任务建到哪里", "新建成功",
        "创建成功", "没新建成功", "没有新建成功", "找不到任务",
        "没找到任务", "TMS中没有", "TMS里没有", "TMS中找不到", "TMS里找不到",
    )
    if any(term in normalized for term in task_lookup_terms):
        uuid_match = re.search(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            text,
        )
        arguments = {"task_id": uuid_match.group(0)} if uuid_match else {}
        tool_result = _execute_agent_tool("query_tms_task_details", arguments)
        return jsonify({
            "success": True,
            "kind": "query",
            "query": "tms_task_details",
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE["query_tms_task_details"]],
        })
    # Task existence/list/statistics questions must never be answered from
    # chat history.  Qwen can otherwise produce a plausible-looking task
    # number (or an old date) without calling a tool.  Route these questions
    # directly to the authoritative TMS API and return its grounded text.
    task_query_terms = (
        "有哪些任务", "任务列表", "任务情况", "任务统计", "任务总数", "任务数量",
        "当前任务", "正在执行", "待领取", "已领取", "已完成", "失败任务",
        "任务编号", "任务时间", "开始时间", "结束时间", "任务进度",
        "没有发布任务", "没发布任务", "压根没有发布", "凭空捏造任务",
        "凭空出现任务", "为什么会有任务", "2023年", "2023 年",
    )
    task_query_question_terms = question_terms + (
        "查询", "查看", "多少", "哪些", "有没有", "是否", "为什么", "怎么会",
        "列表", "统计", "详情", "编号", "时间", "状态",
    )
    task_assertion_terms = (
        "没有发布任务", "没发布任务", "压根没有发布", "凭空捏造任务",
        "凭空出现任务", "2023年", "2023 年",
    )
    tms_task_question = (
        any(term in normalized for term in ("TMS", "tms"))
        and "任务" in normalized
        and any(term in normalized for term in (
            "现在", "当前", "目前", "有哪些", "多少", "有没有", "是否",
            "查询", "查看", "统计", "列表", "情况", "状态",
        ))
    )
    if (
        "任务" in normalized
        and (any(term in normalized for term in task_query_terms) or tms_task_question)
        and (
            any(term in normalized for term in task_query_question_terms)
            or any(term in normalized for term in task_assertion_terms)
            or tms_task_question
        )
    ):
        uuid_match = re.search(
            r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}",
            text,
        )
        query_name = "query_tms_task_details" if uuid_match or any(
            term in normalized for term in ("任务编号", "开始时间", "结束时间", "任务详情")
        ) else "query_tms_tasks"
        arguments = {"task_id": uuid_match.group(0)} if uuid_match else {}
        tool_result = _execute_agent_tool(query_name, arguments)
        return jsonify({
            "success": True,
            "kind": "query",
            "query": "tms_task_details" if query_name == "query_tms_task_details" else "tms_stats",
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE[query_name]],
        })
    # The keyword mapper is used only as a safety router for unambiguous
    # read-only questions.  It does not decide ordinary conversation or
    # physical actions; it simply prevents Qwen from selecting a neighbouring
    # interface (for example answering an online-device question with Worker
    # state).  The response still comes verbatim from the selected service.
    query_hint_tools = {
        "QUERY_TASK_STATUS": "query_worker",
        "QUERY_TASK_PROGRESS": "query_task_progress",
        "QUERY_TRAY_STATUS": "query_tray_status",
        "QUERY_TMS_STATS": "query_tms_tasks",
        "QUERY_TMS_TASK_DETAILS": "query_tms_task_details",
        "QUERY_TMS_DEVICES": "query_tms_devices",
        "QUERY_ARM_POSE": "query_arm_pose",
        "QUERY_ARM_DIAGNOSTICS": "query_arm_diagnostics",
        "QUERY_GRIPPER": "query_gripper",
        "QUERY_SYSTEM_STATUS": "query_memory",
        "QUERY_GPU_STATUS": "query_gpu_memory",
        "QUERY_CAMERA_STATUS": "query_camera",
        "QUERY_CALIBRATION": "query_calibration",
    }
    parsed_hint = map_text_to_intent(text)
    hinted_tool = query_hint_tools.get(str(parsed_hint.get("intent") or ""))
    explicit_physical_words = (
        "收拾桌面", "整理桌面", "清理桌面", "无序抓取", "取消任务", "停止任务",
        "重试", "再试", "移动机械臂", "去初始位", "去托盘位",
    )
    if hinted_tool and not any(term in normalized for term in explicit_physical_words):
        tool_result = _execute_agent_tool(hinted_tool, {})
        return jsonify({
            "success": True,
            "kind": "query",
            "query": tool_result.get("query"),
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE[hinted_tool]],
        })
    # Cancellation is an explicit physical/TMS command. Route it directly so
    # a model paraphrase cannot turn it into a read-only status answer.
    cancel_terms = ("取消当前任务", "取消任务", "停止当前任务", "终止当前任务", "撤销当前任务", "停止任务", "终止任务")
    if (
        any(term in normalized for term in cancel_terms)
        and not any(term in normalized for term in question_terms)
        and not any(term in normalized for term in command_negation_terms)
    ):
        tool_result = _execute_agent_tool("cancel_current_task", {})
        return jsonify({
            "success": bool(tool_result.get("success", False)),
            "kind": tool_result.get("kind", "control"),
            "control": "cancel_task",
            "reply": tool_result.get("reply") or "已提交当前任务的取消请求。",
            "data": tool_result.get("data", {}),
            "task": tool_result.get("task"),
            "tool_trace": [AGENT_TOOL_TRACE["cancel_current_task"]],
        })
    # Unambiguous gripper commands are physical controls, just like task
    # cancellation.  Route them directly to the same validated Worker tool so
    # Qwen cannot acknowledge an opening/closing request without issuing it.
    gripper_question_terms = question_terms + (
        "为什么", "问题", "异常", "失败", "不行", "不能", "打不开", "没反应", "怎么回事",
        "状态", "反馈", "是否到位",
    )
    # ASR at the exhibition has occasionally transcribed 夹爪 as 夹具、夹子、
    # 机械爪 or even 假装.  Match the action and the object separately while
    # still requiring an unambiguous physical command.
    gripper_object_terms = ("夹爪", "夹具", "夹子", "机械爪", "假装", "加爪", "家爪")
    gripper_open_terms = ("打开", "张开", "开启")
    gripper_close_terms = ("关闭", "夹紧", "闭合")
    gripper_action = None
    if (
        any(term in normalized for term in gripper_open_terms)
        and any(term in normalized for term in gripper_object_terms)
        and not any(term in normalized for term in gripper_question_terms)
        and not any(term in normalized for term in command_negation_terms)
    ):
        gripper_action = "open"
    elif (
        any(term in normalized for term in gripper_close_terms)
        and any(term in normalized for term in gripper_object_terms)
        and not any(term in normalized for term in gripper_question_terms)
        and not any(term in normalized for term in command_negation_terms)
    ):
        gripper_action = "close"
    if gripper_action:
        tool_result = _execute_agent_tool("control_gripper", {"action": gripper_action})
        data = tool_result.get("data") if isinstance(tool_result, dict) else {}
        success = bool(data.get("success", False)) if isinstance(data, dict) else False
        return jsonify({
            "success": success,
            "kind": "control",
            "control": "gripper_open" if gripper_action == "open" else "gripper_close",
            "reply": tool_result.get("reply") or "夹爪控制结果已返回。",
            "data": data or {},
            "tool_trace": [AGENT_TOOL_TRACE["control_gripper"]],
        }), (200 if success else 502)
    # Fixed-point arm movement is also a physical command.  When the user
    # names one of the configured points explicitly, call only that validated
    # capability and return its real acknowledgement; do not let Qwen invent
    # coordinates or substitute a status query.
    move_point = None
    if any(term in normalized for term in ("托盘拍照位", "托盘观察位", "去托盘位")):
        move_point = "tray_photo"
    elif any(term in normalized for term in ("抓取拍照位", "抓取观察位", "回初始位", "回到初始位", "回原点")):
        move_point = "pick_photo"
    move_words = ("去", "到", "前往", "移动", "回", "返回")
    if (
        move_point
        and any(term in normalized for term in move_words)
        and not any(term in normalized for term in question_terms)
        and not any(term in normalized for term in command_negation_terms)
    ):
        tool_result = _execute_agent_tool("move_arm_to_point", {"point": move_point})
        return jsonify({
            "success": bool(tool_result.get("success", False)),
            "kind": "control",
            "control": "move_arm",
            "point": move_point,
            "reply": tool_result.get("reply") or "机械臂移动结果已返回。",
            "data": tool_result.get("data", {}),
            "tool_trace": [AGENT_TOOL_TRACE["move_arm_to_point"]],
        }), (200 if tool_result.get("success", False) else 502)
    # Explicit start/restart wording is a physical command. The Agent may use
    # Qwen for intent understanding in ambiguous conversation, but an
    # unambiguous command must return the UUID read back from TMS rather than
    # a model-generated acknowledgement.
    create_terms = (
        "收拾桌面", "整理桌面", "清理桌面", "开始无序抓取",
        "重新收拾桌面", "重新整理桌面", "再收拾一次", "再整理一次",
        "重建一个", "再建一个整理任务", "重新创建整理任务",
    )
    create_question_terms = question_terms + ("为什么", "哪里", "哪儿", "什么", "查询", "查看", "找不到", "没找到")
    explicit_sort_action = (
        (("桌面" in normalized or "桌子" in normalized)
         and any(term in normalized for term in ("收拾", "整理", "清理")))
        or "无序抓取" in normalized
        or any(term in normalized for term in create_terms)
    )
    # Negated or conversational mentions must never create a physical task.
    # This guard runs before the legacy keyword fallback so phrases such as
    # “我不想整理桌面，只是聊天” cannot be interpreted as an order.
    sort_negation_terms = (
        "不要", "别", "不想", "不用", "无需", "不是要", "没有要",
        "只是聊天", "随便聊", "先不", "暂时不",
    )
    if (
        explicit_sort_action
        and not any(term in normalized for term in create_question_terms)
        and not any(term in normalized for term in sort_negation_terms)
    ):
        try:
            tool_result = _execute_agent_tool("create_sort_task", {})
        except Exception as exc:
            LOG.exception("TMS task creation failed: %s", exc)
            return jsonify({
                "success": False,
                "error": {"code": "TMS_CREATE_FAILED", "message": str(exc)},
                "reply": f"TMS 没有确认任务创建成功：{exc}",
                "tool_trace": [AGENT_TOOL_TRACE["create_sort_task"]],
            }), 502
        task = tool_result.get("task") if isinstance(tool_result.get("task"), dict) else {}
        return jsonify({
            "success": True,
            "kind": "task",
            "reply": tool_result.get("reply"),
            "data": tool_result.get("data", task),
            "task": task,
            "virtual_queue": tool_result.get("virtual_queue", []),
            "tool_trace": [AGENT_TOOL_TRACE["create_sort_task"]],
        })
    # Qwen must decide and call capabilities itself.  Do not silently fall
    # back to the old keyword classifier: that would make the public Agent
    # behave like a preset question/answer script and could trigger an action
    # without the model's decision.
    autonomous = _ollama_agent(text, payload.get("history"))
    if autonomous:
        if autonomous.get("mode") == "error":
            error_code = autonomous.get("error_code")
            if error_code == "OLLAMA_TIMEOUT":
                return jsonify({
                    "success": False,
                    "error": {
                        "code": error_code,
                        "message": "本地 Qwen 推理耗时较长，当前请求未执行设备动作，请稍后重试。",
                    },
                }), 504
            if error_code == "OLLAMA_UNAVAILABLE":
                return jsonify({
                    "success": False,
                    "error": {
                        "code": error_code,
                        "message": "本地 Qwen 当前不可用，未执行设备动作。",
                    },
                }), 503
        kind = autonomous.get("kind", "chat")
        response: dict[str, Any] = {
            "success": True,
            "kind": kind,
            "reply": autonomous.get("reply") or "我已经完成判断。",
        }
        for key in ("query", "control", "data", "task", "virtual_queue", "tool_trace"):
            if key in autonomous:
                response[key] = autonomous[key]
        return jsonify(response)
    return jsonify({
        "success": False,
        "error": {
            "code": "AGENT_UNAVAILABLE",
            "message": "本地 Qwen 当前没有返回结果，未执行任何设备动作。",
        },
    }), 503


@app.post("/api/agent/tasks/<task_id>/retry")
def retry_task(task_id: str):
    """Explicit Agent recovery action for a failed TMS task."""
    try:
        current = tms_request("GET", f"/tasks/{task_id}") or {}
        status = str(current.get("status") or "").lower()
        if status == "failed":
            task = tms_request("POST", f"/tasks/{task_id}/retry")
            AUTO_RETRY_COUNTS[str(task_id)] = 0
        elif status in {"pending", "claimed", "running"}:
            return jsonify({
                "success": False,
                "error": {"code": "TASK_ACTIVE", "message": f"任务当前为 {status}，不能重复重试"},
                "task": current,
            }), 409
        else:
            # Completed/cancelled tasks are immutable history.  Rerunning
            # them is a new physical request and therefore gets a new UUID.
            task = create_sort_task()
        return jsonify({
            "success": True,
            "task": task,
            "reply": (
                "任务已重新排队，Worker 会自动再次领取。"
                if status == "failed" else
                "上一轮任务已结束，已创建新的 TMS 任务，Worker 会自动领取。"
            ),
        })
    except Exception as exc:
        return jsonify({"success": False, "error": {"code": "TMS_RETRY_FAILED", "message": str(exc)}}), 502


@app.get("/api/agent/tasks/<task_id>/virtual-queue")
def queue(task_id: str):
    return jsonify({"task_id": task_id, "items": QUEUES.get(task_id, virtual_queue())})


@app.get("/api/agent/tasks/<task_id>/reply")
def task_reply(task_id: str):
    try:
        task = tms_request("GET", f"/tasks/{task_id}")
    except Exception as exc:
        return jsonify({"success": False, "error": str(exc)}), 502
    auto_retried = False
    # One automatic recovery is useful at an exhibition: transient planning,
    # vision, or placement-confirmation failures should not leave a failed
    # task waiting for a human click.  A bounded count prevents an invisible
    # retry loop; the user can still request another retry through chat.
    if str(task.get("status")) == "failed":
        error_text = str(task.get("error_message") or "")
        retry_limit = max(0, int(CONFIG.get("auto_retry_limit", 1)))
        retry_count = int(AUTO_RETRY_COUNTS.get(str(task_id), 0))
        nonrecoverable = any(word in error_text for word in ("取消", "急停", "碰撞"))
        if retry_count < retry_limit and not nonrecoverable:
            try:
                task = tms_request("POST", f"/tasks/{task_id}/retry")
                AUTO_RETRY_COUNTS[str(task_id)] = retry_count + 1
                auto_retried = True
            except Exception:
                pass
    node = None
    thought = None
    overlay_url = None
    snapshot_url = None
    snapshot_purpose = None
    latest_frame_url = None
    vision_result = None
    worker = {}
    try:
        camera_base = str(CONFIG.get("camera_url", "http://192.168.10.243:8000")).rstrip("/")
        worker_response = requests.get(CONFIG.get("worker_status_url", "http://192.168.10.243:8500/api/status"), timeout=2)
        worker = worker_response.json().get("worker", {}) if worker_response.ok else {}
        # The latest camera frame is always safe to expose.  A processing
        # snapshot/overlay is only valid while this task is actively running;
        # once the task is terminal, the right-hand pane must immediately fall
        # back to the current RGB frame instead of retaining an old tray image.
        latest_frame_url = f"{camera_base}/api/cameras/pick/latest/color.jpg"
        # Only the worker's current task owns an in-progress visual result.
        # ``last_task_id`` is historical state and must never drive the image
        # shown for a newly pending or terminal task.
        worker_task_id = worker.get("task_id")
        active_status = str(task.get("status")) in {"claimed", "running"}
        owns_visual = str(worker_task_id) == str(task_id) and active_status
        if owns_visual:
            node = worker.get("node")
            overlay_url = worker.get("overlay_url")
            vision_result = worker.get("vision_result")
            thought = _thought_for(node, worker, vision_result)
            snapshot_id = str(worker.get("snapshot_id") or "")
            snapshot_purpose = worker.get("snapshot_purpose")
            if snapshot_id and not snapshot_id.startswith("sim-"):
                snapshot_url = f"{camera_base}/api/snapshots/{snapshot_id}/color.jpg"
    except Exception:
        pass
    completed_reply = "任务已经完成，桌面上的工件已整理到托盘。"
    if str(task.get("status")) == "completed" and worker.get("placement_uncertain_count"):
        completed_reply += f"其中有 {worker['placement_uncertain_count']} 次放置反馈不确定，我已自动重新观察后继续。"
    if str(task.get("status")) == "completed" and worker.get("unplaced_count"):
        completed_reply += f"有 {worker['unplaced_count']} 个物体未得到稳定放置确认，已按恢复策略继续流程。"
    replies = {"completed": completed_reply, "failed": "任务执行失败，请查看设备状态。", "running": "机器人正在执行无序抓取。", "claimed": "机器人已领取任务，准备开始。", "pending": "任务已创建，正在等待机器人领取。"}
    if worker.get("status") == "WAITING_TRAY_SPACE":
        replies["running"] = "托盘六个穴位目前都已占用，但桌面仍有待处理物体；任务保持运行，等待你释放穴位后继续。"
    if overlay_url and str(overlay_url).startswith("/"):
        overlay_url = str(CONFIG.get("grasp_vision_url", "http://192.168.10.243:1233")).rstrip("/") + overlay_url
    if thought is None:
        thought = {"pending": "任务已经记下来了，我正在等设备接手。", "claimed": "设备已经接到任务，我正在确认它的状态。", "running": "我在跟踪设备反馈，下一步会根据当前结果继续判断。", "completed": "设备已经完成这一轮处理，我确认一下最终结果。", "failed": "设备反馈出现异常，我先停下来，不继续重复动作。"}.get(task["status"])
    progress = {
        "task_id": str(task_id),
        "tms_status": task.get("status"),
        "worker_status": worker.get("status"),
        "node": node,
        "node_label": _PROGRESS_NODE_LABELS.get(str(node), str(node) if node else None),
        "cycle": worker.get("cycle", 0),
        "grasped_count": worker.get("grasped_count", 0),
        "placed_count": worker.get("placed_count", 0),
        "recovery_count": worker.get("recovery_count", 0),
        "placement_uncertain_count": worker.get("placement_uncertain_count", 0),
        "unplaced_count": worker.get("unplaced_count", 0),
        "snapshot_purpose": snapshot_purpose,
        "tray_space_waiting": bool(worker.get("tray_space_waiting")),
        "tray_space_last_check": worker.get("tray_space_last_check"),
        "last_error": worker.get("last_error"),
    }
    return jsonify({
        "success": True,
        "status": task["status"],
        "auto_retried": auto_retried,
        "can_retry": str(task["status"]) == "failed",
        "node": node,
        "cycle": worker.get("cycle"),
        "worker_status": worker.get("status"),
        "thought": thought,
        "snapshot_url": snapshot_url,
        "snapshot_purpose": snapshot_purpose,
        "latest_frame_url": latest_frame_url,
        "overlay_url": overlay_url,
        "vision": vision_result,
        "progress": progress,
        "reply": replies.get(task["status"], "任务状态已更新。"),
        "recovery": {
            "count": worker.get("recovery_count", 0),
            "placement_uncertain_count": worker.get("placement_uncertain_count", 0),
            "unplaced_count": worker.get("unplaced_count", 0),
            "last_recovery": worker.get("last_recovery"),
        },
        "placement": {
            "tray_yaw": worker.get("tray_yaw"),
            "place_rz": worker.get("place_rz"),
            "last_place": worker.get("last_place"),
        },
    })


if __name__ == "__main__":
    app.run(host=CONFIG.get("host", "192.168.10.243"), port=int(CONFIG.get("port", 8200)), threaded=True, use_reloader=False)
