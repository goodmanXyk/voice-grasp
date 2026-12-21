"""监控接口：概览统计 + WebSocket 实时推送。"""

from datetime import date, datetime, time, timedelta

from fastapi import APIRouter, Depends, Query, WebSocket, WebSocketDisconnect
from sqlalchemy import func, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.deps import get_current_user
from app.core.logger import logger
from app.core.security import decode_access_token
from app.core.ws_manager import manager
from app.database import get_db
from app.models.device import Device
from app.models.enums import DeviceStatus, TaskStatus
from app.models.site import Site
from app.models.task import Task
from app.models.user import User
from app.exceptions import UnauthorizedError

router = APIRouter(prefix="/monitor", tags=["监控"])


def _today_range() -> tuple[datetime, datetime]:
    """返回本地自然日（东八区）起止时间。"""
    start = datetime.combine(date.today(), time.min)
    return start, start + timedelta(days=1)


@router.get("/overview")
async def overview(
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """任务/设备概览统计。"""
    device_total = await db.scalar(select(func.count()).select_from(Device)) or 0
    device_online = (
        await db.scalar(
            select(func.count())
            .select_from(Device)
            .where(Device.status == DeviceStatus.ONLINE)
        )
        or 0
    )
    device_offline = (
        await db.scalar(
            select(func.count())
            .select_from(Device)
            .where(Device.status == DeviceStatus.OFFLINE)
        )
        or 0
    )
    site_total = await db.scalar(select(func.count()).select_from(Site)) or 0

    task_total = await db.scalar(select(func.count()).select_from(Task)) or 0
    task_running = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.status == TaskStatus.RUNNING)
        )
        or 0
    )
    task_pending = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.status == TaskStatus.PENDING)
        )
        or 0
    )
    task_claimed = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.status == TaskStatus.CLAIMED)
        )
        or 0
    )

    start, end = _today_range()
    task_today = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(Task.created_at >= start, Task.created_at < end)
        )
        or 0
    )
    task_completed_today = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.status == TaskStatus.COMPLETED,
                Task.finished_at >= start,
                Task.finished_at < end,
            )
        )
        or 0
    )
    task_failed_today = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.status == TaskStatus.FAILED,
                Task.finished_at >= start,
                Task.finished_at < end,
            )
        )
        or 0
    )
    task_cancelled_today = (
        await db.scalar(
            select(func.count())
            .select_from(Task)
            .where(
                Task.status == TaskStatus.CANCELLED,
                Task.finished_at >= start,
                Task.finished_at < end,
            )
        )
        or 0
    )

    return {
        "device_total": device_total,
        "device_online": device_online,
        "device_offline": device_offline,
        "device_disabled": max(device_total - device_online - device_offline, 0),
        "site_total": site_total,
        "task_total": task_total,
        "task_pending": task_pending,
        "task_claimed": task_claimed,
        "task_running": task_running,
        "task_today": task_today,
        "task_completed_today": task_completed_today,
        "task_failed_today": task_failed_today,
        "task_cancelled_today": task_cancelled_today,
    }


@router.websocket("/ws")
async def monitor_ws(ws: WebSocket, token: str = Query(default="")):
    """实时推送 WebSocket。连接时通过 token 鉴权。"""
    try:
        payload = decode_access_token(token)
        if not payload.get("sub"):
            raise UnauthorizedError()
    except Exception:
        await ws.close(code=4401)
        return

    await manager.connect(ws)
    try:
        while True:
            await ws.receive_text()
    except WebSocketDisconnect:
        manager.disconnect(ws)
    except Exception as e:
        logger.debug("WebSocket 异常断开 | error={}", e)
        manager.disconnect(ws)


__all__ = ["router"]