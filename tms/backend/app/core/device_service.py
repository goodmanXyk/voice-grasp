"""设备在线状态服务：心跳仿真 + 离线扫描。"""

from datetime import timedelta
from app.core.time_utils import now_local

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.config import settings
from app.core.logger import logger
from app.core.task_push import push_device_update
from app.models.device import Device
from app.models.enums import DeviceStatus


async def scan_offline_devices(db: AsyncSession) -> None:
    """心跳超时设备自动置离线。"""
    timeout = settings.DEVICE_HEARTBEAT_TIMEOUT_SECONDS
    cutoff = now_local() - timedelta(seconds=timeout)
    result = await db.execute(
        select(Device).where(
            Device.is_enabled.is_(True),
            Device.status == DeviceStatus.ONLINE,
            (Device.last_seen_at.is_(None)) | (Device.last_seen_at < cutoff),
        )
    )
    devices = result.scalars().all()
    if not devices:
        return
    for device in devices:
        device.status = DeviceStatus.OFFLINE
        logger.info("设备心跳超时置离线 | device={}", device.code)
        await push_device_update(device, "device_offline")
    await db.commit()


__all__ = ["scan_offline_devices"]