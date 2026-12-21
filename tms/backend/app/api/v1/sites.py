"""场地管理接口。"""

from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession

from app.api.deps import page_params
from app.core.deps import get_current_user, require_admin
from app.database import get_db
from app.exceptions import ConflictError, NotFoundError
from app.models.device import Device
from app.models.enums import SiteStatus
from app.models.site import Site
from app.models.station import Station
from app.models.task_template import TaskTemplate
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.site import SiteCreate, SiteOut, SiteUpdate

router = APIRouter(prefix="/sites", tags=["场地"])


@router.get("", response_model=Page[SiteOut])
async def list_sites(
    keyword: str | None = Query(default=None, max_length=100),
    status: SiteStatus | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """场地列表。"""
    stmt = select(Site)
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(or_(Site.name.ilike(like), Site.code.ilike(like), Site.manager.ilike(like)))
    if status:
        stmt = stmt.where(Site.status == status)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(Site.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[SiteOut.model_validate(s) for s in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


@router.post("", response_model=SiteOut, status_code=201)
async def create_site(
    body: SiteCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """创建场地。"""
    exists = await db.scalar(select(Site.id).where(Site.code == body.code))
    if exists:
        raise ConflictError("场地编号已存在")
    site = Site(**body.model_dump())
    db.add(site)
    await db.commit()
    return site


@router.get("/{site_id}", response_model=SiteOut)
async def get_site(
    site_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """场地详情。"""
    site = await db.get(Site, site_id)
    if site is None:
        raise NotFoundError("场地不存在")
    return site


@router.patch("/{site_id}", response_model=SiteOut)
async def update_site(
    site_id: str,
    body: SiteUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """更新场地。"""
    site = await db.get(Site, site_id)
    if site is None:
        raise NotFoundError("场地不存在")
    for field, value in body.model_dump(exclude_unset=True).items():
        setattr(site, field, value)
    db.add(site)
    await db.commit()
    return site


@router.delete("/{site_id}", status_code=204)
async def delete_site(
    site_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删除场地（存在关联资源时禁止删除）。"""
    site = await db.get(Site, site_id)
    if site is None:
        raise NotFoundError("场地不存在")

    device_count = await db.scalar(
        select(func.count()).select_from(Device).where(Device.site_id == site_id)
    )
    station_count = await db.scalar(
        select(func.count()).select_from(Station).where(Station.site_id == site_id)
    )
    template_count = await db.scalar(
        select(func.count()).select_from(TaskTemplate).where(TaskTemplate.site_id == site_id)
    )
    if device_count or station_count or template_count:
        raise ConflictError(
            f"场地仍有关联资源（设备 {device_count} / 站点 {station_count} / 模板 {template_count}），请先清理"
        )

    await db.delete(site)
    await db.commit()


__all__ = ["router"]