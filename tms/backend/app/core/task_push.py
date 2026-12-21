"""任务/子任务/设备状态 WebSocket 推送。"""

from datetime import datetime, timezone

from app.core.logger import logger
from app.core.ws_manager import manager
from app.models.device import Device
from app.models.task import SubTask, Task


def _format_subtask(st: SubTask) -> dict:
    return {
        "id": st.id,
        "seq": st.seq,
        "action": st.action.value if hasattr(st.action, "value") else str(st.action),
        "station_id": st.station_id,
        "station_name": st.station_name,
        "station_code": st.station_code,
        "trigger_type": st.trigger_type,
        "target_x": st.target_x,
        "target_y": st.target_y,
        "target_r": st.target_r,
        "status": st.status.value if hasattr(st.status, "value") else str(st.status),
        "error_message": st.error_message,
        "started_at": st.started_at,
        "completed_at": st.completed_at,
    }


def _format_task(task: Task) -> dict:
    return {
        "id": task.id,
        "task_no": task.task_no,
        "site_id": task.site_id,
        "template_id": task.template_id,
        "name": task.name,
        "caller": task.caller.value if hasattr(task.caller, "value") else str(task.caller),
        "device_id": task.device_id,
        "priority": task.priority,
        "status": task.status.value if hasattr(task.status, "value") else str(task.status),
        "error_message": task.error_message,
        "started_at": task.started_at,
        "finished_at": task.finished_at,
        "subtasks": [_format_subtask(st) for st in task.subtasks],
    }


def _format_device(device: Device) -> dict:
    return {
        "id": device.id,
        "site_id": device.site_id,
        "name": device.name,
        "code": device.code,
        "status": device.status.value if hasattr(device.status, "value") else str(device.status),
        "is_enabled": device.is_enabled,
        "last_seen_at": device.last_seen_at,
    }


async def push_task_update(task: Task, event: str) -> None:
    """推送任务状态变更。event: task_created/task_started/task_claimed/task_completed/task_failed/task_cancelled/task_updated。"""
    message = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task": _format_task(task),
    }
    await manager.broadcast(message)
    logger.info("推送任务状态 | event={} task={}", event, task.task_no)


async def push_subtask_update(task: Task, subtask: SubTask, event: str = "subtask_update") -> None:
    """推送子任务状态变更。"""
    message = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "task_id": task.id,
        "task_status": task.status.value if hasattr(task.status, "value") else str(task.status),
        "subtask": _format_subtask(subtask),
    }
    await manager.broadcast(message)
    logger.info("推送子任务状态 | event={} task={} step={}", event, task.task_no, subtask.seq)


async def push_device_update(device: Device, event: str = "device_update") -> None:
    """推送设备状态变更。"""
    message = {
        "event": event,
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "device": _format_device(device),
    }
    await manager.broadcast(message)
    logger.info("推送设备状态 | event={} device={}", event, device.code)


__all__ = ["push_task_update", "push_subtask_update", "push_device_update"]