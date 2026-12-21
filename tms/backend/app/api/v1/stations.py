"""站点管理接口。站点可绑定任务模板（站点侧绑定，自动维护模板步骤）。"""

from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import page_params
from app.core.deps import get_current_user, require_admin
from app.database import get_db
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.enums import StationTrigger, StationType, TemplateStepAction
from app.models.site import Site
from app.models.station import Station
from app.models.task_template import TaskTemplate, TemplateStep
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.station import StationCreate, StationOut, StationUpdate

router = APIRouter(prefix="/stations", tags=["站点"])


async def _sync_template_step(
    db: AsyncSession,
    station: Station,
    template_id: str | None,
    template_seq: int | None,
) -> int | None:
    """根据站点绑定的模板，同步 template_steps（绑定/解绑/改序）。"""
    existing = await db.scalar(
        select(TemplateStep).where(TemplateStep.station_id == station.id)
    )

    # 模板与序号都没变化：仅刷新站点编号快照
    if existing is not None and existing.template_id == template_id and template_seq is None:
        existing.station_code = station.code
        return existing.seq

    if existing is not None:
        await db.delete(existing)

    if template_id is None:
        return None

    tpl = await db.get(TaskTemplate, template_id)
    if tpl is None:
        raise NotFoundError("任务模板不存在")
    if tpl.site_id != station.site_id:
        raise ValidationError("任务模板与站点不属于同一场地")

    if template_seq is None:
        max_seq = await db.scalar(
            select(func.max(TemplateStep.seq)).where(TemplateStep.template_id == template_id)
        )
        template_seq = (max_seq + 1) if max_seq is not None else 0
    else:
        occupied = await db.scalar(
            select(TemplateStep.id).where(
                TemplateStep.template_id == template_id,
                TemplateStep.seq == template_seq,
                TemplateStep.station_id != station.id,
            )
        )
        if occupied:
            raise ConflictError("该模板此步骤序号已被其他站点占用")

    db.add(
        TemplateStep(
            template_id=template_id,
            seq=template_seq,
            station_id=station.id,
            station_code=station.code,
            action=TemplateStepAction.NAVIGATE,
        )
    )
    return template_seq


@router.get("", response_model=Page[StationOut])
async def list_stations(
    keyword: str | None = Query(default=None, max_length=100),
    site_id: str | None = None,
    station_type: StationType | None = None,
    trigger_type: StationTrigger | None = None,
    template_id: str | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """站点列表。"""
    stmt = select(Station).options(
        selectinload(Station.site), selectinload(Station.template)
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(Station.name.ilike(like), Station.code.ilike(like), Station.variable_name.ilike(like))
        )
    if site_id:
        stmt = stmt.where(Station.site_id == site_id)
    if station_type:
        stmt = stmt.where(Station.station_type == station_type)
    if trigger_type:
        stmt = stmt.where(Station.trigger_type == trigger_type)
    if template_id:
        stmt = stmt.where(Station.template_id == template_id)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(Station.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[StationOut.model_validate(s) for s in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


@router.post("", response_model=StationOut, status_code=201)
async def create_station(
    body: StationCreate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """创建站点（可选绑定任务模板）。"""
    site = await db.get(Site, body.site_id)
    if site is None:
        raise NotFoundError("场地不存在")
    exists = await db.scalar(
        select(Station.id).where(
            Station.site_id == body.site_id, Station.code == body.code
        )
    )
    if exists:
        raise ConflictError("同一场地内站点编号已存在")

    station = Station(
        site_id=body.site_id,
        name=body.name,
        code=body.code,
        x=body.x,
        y=body.y,
        r=body.r,
        variable_name=body.variable_name,
        slot_no=body.slot_no,
        trigger_type=body.trigger_type,
        station_type=body.station_type,
        description=body.description,
        template_id=body.template_id,
        template_seq=body.template_seq,
    )
    db.add(station)
    await db.flush()
    station.template_seq = await _sync_template_step(db, station, body.template_id, body.template_seq)
    await db.commit()
    await db.refresh(station, ["site", "template"])
    return station


@router.get("/{station_id}", response_model=StationOut)
async def get_station(
    station_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """站点详情。"""
    station = await db.get(
        Station,
        station_id,
        options=[selectinload(Station.site), selectinload(Station.template)],
    )
    if station is None:
        raise NotFoundError("站点不存在")
    return station


@router.patch("/{station_id}", response_model=StationOut)
async def update_station(
    station_id: str,
    body: StationUpdate,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """更新站点（可绑定/解绑/调整模板步骤）。"""
    station = await db.get(
        Station,
        station_id,
        options=[selectinload(Station.site), selectinload(Station.template)],
    )
    if station is None:
        raise NotFoundError("站点不存在")

    data = body.model_dump(exclude_unset=True)
    tpl_provided = "template_id" in data
    tpl_seq_provided = "template_seq" in data
    tpl_id = data.pop("template_id", None)
    tpl_seq = data.pop("template_seq", None)

    if data.get("code") and data["code"] != station.code:
        exists = await db.scalar(
            select(Station.id).where(
                Station.site_id == station.site_id, Station.code == data["code"]
            )
        )
        if exists:
            raise ConflictError("同一场地内站点编号已存在")

    for field, value in data.items():
        setattr(station, field, value)

    if tpl_provided or tpl_seq_provided:
        new_tpl_id = tpl_id if tpl_provided else station.template_id
        new_tpl_seq = tpl_seq if tpl_seq_provided else station.template_seq
        station.template_id = new_tpl_id
        station.template_seq = await _sync_template_step(db, station, new_tpl_id, new_tpl_seq)

    db.add(station)
    await db.commit()
    await db.refresh(station, ["site", "template"])
    return station


@router.delete("/{station_id}", status_code=204)
async def delete_station(
    station_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删除站点（被模板引用时禁止删除）。"""
    station = await db.get(Station, station_id)
    if station is None:
        raise NotFoundError("站点不存在")
    ref_count = await db.scalar(
        select(func.count())
        .select_from(TemplateStep)
        .where(TemplateStep.station_id == station_id)
    )
    if ref_count:
        raise ConflictError(f"站点已绑定任务模板，请先从模板解绑")
    await db.delete(station)
    await db.commit()


__all__ = ["router"]