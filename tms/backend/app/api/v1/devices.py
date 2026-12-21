"""设备管理接口。"""

from app.core.time_utils import now_local
from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import page_params
from app.core.deps import get_current_user, require_admin
from app.core.logger import logger
from app.core.task_push import push_device_update
from app.database import get_db
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.device import Device
from app.models.enums import DeviceStatus, TaskStatus
from app.models.site import Site
from app.models.task import Task
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.device import DeviceCreate, DeviceOut, DeviceUpdate

router = APIRouter(prefix="/devices", tags=["设备"])


@router.get("", response_model=Page[DeviceOut])
async def list_devices(
    keyword: str | None = Query(default=None, max_length=100),
    site_id: str | None = None,
    status: DeviceStatus | None = None,
    is_enabled: bool | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备列表。"""
    stmt = select(Device).options(selectinload(Device.site))
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                Device.name.ilike(like),
                Device.code.ilike(like),
                Device.chassis_code.ilike(like),
                Device.vehicle_code.ilike(like),
                Device.ip.ilike(like),
            )
        )
    if site_id:
        stmt = stmt.where(Device.site_id == site_id)
    if status:
        stmt = stmt.where(Device.status == status)
    if is_enabled is not None:
        stmt = stmt.where(Device.is_enabled.is_(is_enabled))

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(Device.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[DeviceOut.model_validate(d) for d in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


@router.post("", response_model=DeviceOut, status_code=201)
async def create_device(
    body: DeviceCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """创建设备。"""
    site = await db.get(Site, body.site_id)
    if site is None:
        raise NotFoundError("场地不存在")
    exists = await db.scalar(
        select(Device.id).where(
            Device.site_id == body.site_id, Device.code == body.code
        )
    )
    if exists:
        raise ConflictError("同一场地内设备编号已存在")
    device = Device(**body.model_dump(), status=DeviceStatus.OFFLINE)
    db.add(device)
    await db.commit()
    await db.refresh(device, ["site"])
    logger.info("设备创建成功 | device={}", device.code)
    return device


@router.get("/{device_id}", response_model=DeviceOut)
async def get_device(
    device_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备详情。"""
    device = await db.get(Device, device_id, options=[selectinload(Device.site)])
    if device is None:
        raise NotFoundError("设备不存在")
    return device


@router.patch("/{device_id}", response_model=DeviceOut)
async def update_device(
    device_id: str,
    body: DeviceUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """更新设备。"""
    device = await db.get(Device, device_id, options=[selectinload(Device.site)])
    if device is None:
        raise NotFoundError("设备不存在")
    data = body.model_dump(exclude_unset=True)
    if "site_id" in data and data["site_id"] != device.site_id:
        site = await db.get(Site, data["site_id"])
        if site is None:
            raise NotFoundError("场地不存在")
    if data.get("code") and data["code"] != device.code:
        exists = await db.scalar(
            select(Device.id).where(
                Device.site_id == device.site_id, Device.code == data["code"]
            )
        )
        if exists:
            raise ConflictError("同一场地内设备编号已存在")
    if data.get("is_enabled") is False and device.status != DeviceStatus.DISABLED:
        device.status = DeviceStatus.DISABLED
    if data.get("is_enabled") is True and device.status == DeviceStatus.DISABLED:
        device.status = DeviceStatus.OFFLINE

    for field, value in data.items():
        setattr(device, field, value)
    db.add(device)
    await db.commit()
    await db.refresh(device, ["site"])
    return device


@router.delete("/{device_id}", status_code=204)
async def delete_device(
    device_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删除设备（存在排队/运行任务时禁止删除）。"""
    device = await db.get(Device, device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    active_count = await db.scalar(
        select(func.count())
        .select_from(Task)
        .where(
            Task.device_id == device_id,
            Task.status.in_([TaskStatus.PENDING, TaskStatus.CLAIMED, TaskStatus.RUNNING]),
        )
    )
    if active_count:
        raise ConflictError("设备存在排队或运行中的任务，请先处理")
    await db.delete(device)
    await db.commit()
    logger.info("设备删除成功 | device={}", device.code)


@router.post("/{device_id}/heartbeat", response_model=DeviceOut)
async def device_heartbeat(
    device_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备心跳上报（真实设备接入时使用）。"""
    device = await db.get(Device, device_id, options=[selectinload(Device.site)])
    if device is None:
        raise NotFoundError("设备不存在")
    if not device.is_enabled:
        raise ValidationError("设备未启用")
    device.status = DeviceStatus.ONLINE
    device.last_seen_at = now_local()
    db.add(device)
    await db.commit()
    await push_device_update(device, "device_online")
    return device


__all__ = ["router"]