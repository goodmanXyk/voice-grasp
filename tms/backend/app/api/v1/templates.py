"""任务模板接口。"""

from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import page_params
from app.core.deps import get_current_user, require_admin
from app.core.logger import logger
from app.database import get_db
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.site import Site
from app.models.station import Station
from app.models.task import Task
from app.models.task_template import TaskTemplate, TemplateStep
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.station import StationOut
from app.schemas.task_template import (
    TemplateCreate,
    TemplateDetailOut,
    TemplateOut,
    TemplateStepIn,
    TemplateUpdate,
)

router = APIRouter(prefix="/templates", tags=["任务模板"])


@router.get("", response_model=Page[TemplateOut])
async def list_templates(
    keyword: str | None = Query(default=None, max_length=100),
    site_id: str | None = None,
    is_enabled: bool | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """模板列表。"""
    stmt = (
        select(TaskTemplate)
        .options(selectinload(TaskTemplate.site), selectinload(TaskTemplate.steps))
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(TaskTemplate.name.ilike(like), TaskTemplate.code.ilike(like))
        )
    if site_id:
        stmt = stmt.where(TaskTemplate.site_id == site_id)
    if is_enabled is not None:
        stmt = stmt.where(TaskTemplate.is_enabled.is_(is_enabled))

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(TaskTemplate.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[TemplateOut.model_validate(t) for t in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


async def _validate_steps(
    db: AsyncSession, site_id: str, steps: list[TemplateStepIn]
) -> list[TemplateStep]:
    """校验并构建模板步骤。"""
    result: list[TemplateStep] = []
    for seq, step in enumerate(steps):
        if step.station_id is None and not step.station_code:
            raise ValidationError(f"第 {seq + 1} 步必须指定站点")
        station = None
        if step.station_id:
            station = await db.get(Station, step.station_id)
            if station is None:
                raise NotFoundError(f"第 {seq + 1} 步站点不存在")
            if station.site_id != site_id:
                raise ValidationError(f"第 {seq + 1} 步站点不属于当前场地")
        elif step.station_code:
            station = await db.scalar(
                select(Station).where(
                    Station.site_id == site_id, Station.code == step.station_code
                )
            )
            if station is None:
                raise NotFoundError(f"第 {seq + 1} 步站点编号 '{step.station_code}' 不存在")
        result.append(
            TemplateStep(
                seq=seq,
                station_id=station.id if station else None,
                station_code=station.code if station else step.station_code,
                action=step.action,
                params=step.params or {},
            )
        )
    return result


@router.post("", response_model=TemplateDetailOut, status_code=201)
async def create_template(
    body: TemplateCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
):
    """创建模板。"""
    site = await db.get(Site, body.site_id)
    if site is None:
        raise NotFoundError("场地不存在")
    exists = await db.scalar(
        select(TaskTemplate.id).where(
            TaskTemplate.site_id == body.site_id, TaskTemplate.code == body.code
        )
    )
    if exists:
        raise ConflictError("同一场地内模板编号已存在")

    template = TaskTemplate(
        site_id=body.site_id,
        name=body.name,
        code=body.code,
        description=body.description,
        template_type=body.template_type,
        is_enabled=body.is_enabled,
        created_by=user.id,
    )
    template.steps = await _validate_steps(db, body.site_id, body.steps)
    db.add(template)
    await db.commit()
    logger.info("模板创建成功 | template={}", template.code)
    return await get_template(template.id, db, user)


@router.get("/{template_id}/stations", response_model=list[StationOut])
async def template_stations(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """模板点位集合：该工作场景下机器人可导航的全部站点。"""
    template = await db.get(TaskTemplate, template_id)
    if template is None:
        raise NotFoundError("模板不存在")
    rows = (
        await db.execute(
            select(Station)
            .options(selectinload(Station.site), selectinload(Station.template))
            .where(Station.template_id == template_id)
            .order_by(Station.created_at.asc())
        )
    ).scalars().all()
    return rows


@router.get("/{template_id}", response_model=TemplateDetailOut)
async def get_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """模板详情（含步骤）。"""
    result = await db.execute(
        select(TaskTemplate)
        .options(
            selectinload(TaskTemplate.site),
            selectinload(TaskTemplate.steps).selectinload(TemplateStep.station),
        )
        .where(TaskTemplate.id == template_id)
    )
    template = result.scalar_one_or_none()
    if template is None:
        raise NotFoundError("模板不存在")
    template.steps.sort(key=lambda s: s.seq)
    return template


@router.patch("/{template_id}", response_model=TemplateDetailOut)
async def update_template(
    template_id: str,
    body: TemplateUpdate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(require_admin),
):
    """更新模板（可替换步骤序列）。"""
    result = await db.execute(
        select(TaskTemplate)
        .options(selectinload(TaskTemplate.steps))
        .where(TaskTemplate.id == template_id)
    )
    template = result.scalar_one_or_none()
    if template is None:
        raise NotFoundError("模板不存在")

    data = body.model_dump(exclude_unset=True, exclude={"steps"})
    steps = body.steps
    for field, value in data.items():
        setattr(template, field, value)

    if steps is not None:
        new_steps = await _validate_steps(db, template.site_id, steps)
        template.steps.clear()
        await db.flush()  # flush deletes first
        template.steps.extend(new_steps)

    db.add(template)
    await db.commit()
    logger.info("模板更新成功 | template={}", template.code)
    return await get_template(template_id, db, user)


@router.delete("/{template_id}", status_code=204)
async def delete_template(
    template_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删除模板（被任务引用时禁止删除）。"""
    template = await db.get(TaskTemplate, template_id)
    if template is None:
        raise NotFoundError("模板不存在")
    task_count = await db.scalar(
        select(func.count()).select_from(Task).where(Task.template_id == template_id)
    )
    if task_count:
        raise ConflictError(f"模板已被 {task_count} 个任务引用，禁止删除")
    await db.delete(template)
    await db.commit()
    logger.info("模板删除成功 | template={}", template.code)


__all__ = ["router"]