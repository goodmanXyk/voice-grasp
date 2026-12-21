"""任务管理接口。"""

from datetime import datetime
from math import ceil

from fastapi import APIRouter, Depends, Query
from sqlalchemy import func, or_, select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.api.deps import page_params
from app.core.deps import get_current_user, require_admin
from app.core.logger import logger
from app.core.task_service import (
    _reload_task,
    cancel_task,
    claim_subtask,
    create_task,
    fail_subtask,
    finish_subtask,
    list_pending_tasks,
    retry_task,
    start_subtask,
)
from app.database import get_db
from app.exceptions import NotFoundError, ValidationError
from app.models.enums import TaskCaller, TaskStatus
from app.models.task import SubTask, Task
from app.models.user import User
from app.schemas.common import Page, PageParams
from app.schemas.task import TaskCreate, TaskDetailOut, TaskOut

router = APIRouter(prefix="/tasks", tags=["任务"])


@router.get("", response_model=Page[TaskOut])
async def list_tasks(
    keyword: str | None = Query(default=None, max_length=200),
    site_id: str | None = None,
    device_id: str | None = None,
    status: TaskStatus | None = None,
    caller: TaskCaller | None = None,
    date_from: datetime | None = None,
    date_to: datetime | None = None,
    params: PageParams = Depends(page_params),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """任务列表。"""
    stmt = (
        select(Task)
        .options(
            selectinload(Task.site),
            selectinload(Task.device),
            selectinload(Task.template),
        )
    )
    if keyword:
        like = f"%{keyword}%"
        stmt = stmt.where(
            or_(
                Task.id.ilike(like),
                Task.name.ilike(like),
                Task.task_no.ilike(like),
            )
        )
    if site_id:
        stmt = stmt.where(Task.site_id == site_id)
    if device_id:
        stmt = stmt.where(Task.device_id == device_id)
    if status:
        stmt = stmt.where(Task.status == status)
    if caller:
        stmt = stmt.where(Task.caller == caller)
    if date_from:
        stmt = stmt.where(Task.created_at >= date_from)
    if date_to:
        stmt = stmt.where(Task.created_at <= date_to)

    total = await db.scalar(select(func.count()).select_from(stmt.subquery())) or 0
    rows = (
        (await db.execute(
            stmt.order_by(Task.created_at.desc())
            .offset((params.page - 1) * params.page_size)
            .limit(params.page_size)
        ))
        .scalars()
        .all()
    )
    return Page(
        items=[TaskOut.model_validate(t) for t in rows],
        total=total,
        page=params.page,
        page_size=params.page_size,
        total_pages=ceil(total / params.page_size) if total else 0,
    )


@router.post("", response_model=TaskDetailOut, status_code=201)
async def create_task_api(
    body: TaskCreate,
    db: AsyncSession = Depends(get_db),
    user: User = Depends(get_current_user),
):
    """创建任务（基于模板生成子任务快照）。"""
    task = await create_task(db, body, user.id)
    return await _reload_task(db, task.id)


@router.get("/pending", response_model=Page[TaskDetailOut])
async def pending_tasks(
    device_id: str = Query(..., description="设备ID"),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备轮询：返回该设备当前可领取的任务（按创建时间升序）。"""
    tasks = await list_pending_tasks(db, device_id)
    return Page(
        items=[TaskDetailOut.model_validate(t) for t in tasks],
        total=len(tasks),
        page=1,
        page_size=max(len(tasks), 1),
        total_pages=1 if tasks else 0,
    )


@router.get("/{task_id}", response_model=TaskDetailOut)
async def get_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """任务详情（含子任务）。"""
    task = await db.get(
        Task,
        task_id,
        options=[
            selectinload(Task.site),
            selectinload(Task.device),
            selectinload(Task.template),
            selectinload(Task.subtasks).selectinload(SubTask.device),
        ],
    )
    if task is None:
        raise NotFoundError("任务不存在")
    task.subtasks.sort(key=lambda s: s.seq)
    return task




@router.post("/{task_id}/cancel", response_model=TaskDetailOut)
async def cancel_task_api(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """取消任务。"""
    task = await _load_task(db, task_id)
    task = await cancel_task(db, task)
    return await _reload_task(db, task.id)


@router.post("/{task_id}/retry", response_model=TaskDetailOut)
async def retry_task_api(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """重试失败任务。"""
    task = await _load_task(db, task_id)
    task = await retry_task(db, task)
    return await _reload_task(db, task.id)


@router.post("/{task_id}/subtasks/{seq}/claim", response_model=TaskDetailOut)
async def claim_subtask_api(
    task_id: str,
    seq: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备领取子任务（子任务 PENDING -> RUNNING，母任务进入执行中）。"""
    task = await _load_task(db, task_id)
    subtask = _find_subtask(task, seq)
    task = await claim_subtask(db, task, subtask)
    return await _reload_task(db, task.id)


@router.post("/{task_id}/subtasks/{seq}/start", response_model=TaskDetailOut)
async def start_subtask_api(
    task_id: str,
    seq: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备开始执行已领取的子任务（已领取 -> 正在执行）。"""
    task = await _load_task(db, task_id)
    subtask = _find_subtask(task, seq)
    task = await start_subtask(db, task, subtask)
    return await _reload_task(db, task.id)


@router.post("/{task_id}/subtasks/{seq}/complete", response_model=TaskDetailOut)
async def complete_subtask_api(
    task_id: str,
    seq: int,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备上报子任务完成；最后一个子任务完成时母任务自动完成。"""
    task = await _load_task(db, task_id)
    subtask = _find_subtask(task, seq)
    task = await finish_subtask(db, task, subtask)
    return await _reload_task(db, task.id)


@router.post("/{task_id}/subtasks/{seq}/fail", response_model=TaskDetailOut)
async def fail_subtask_api(
    task_id: str,
    seq: int,
    message: str = Query(default="设备执行失败"),
    db: AsyncSession = Depends(get_db),
    _: User = Depends(get_current_user),
):
    """设备上报子任务失败（母任务标记失败，其余步骤跳过）。"""
    task = await _load_task(db, task_id)
    subtask = _find_subtask(task, seq)
    task = await fail_subtask(db, task, subtask, message)
    return await _reload_task(db, task.id)


def _find_subtask(task, seq: int):
    subtask = next((st for st in task.subtasks if st.seq == seq), None)
    if subtask is None:
        raise NotFoundError("子任务不存在")
    return subtask


@router.delete("/{task_id}", status_code=204)
async def delete_task(
    task_id: str,
    db: AsyncSession = Depends(get_db),
    _: User = Depends(require_admin),
):
    """删除任务（仅限非排队/运行状态，管理员）。"""
    task = await db.get(Task, task_id)
    if task is None:
        raise NotFoundError("任务不存在")
    if task.status in (TaskStatus.CLAIMED, TaskStatus.RUNNING):
        raise ValidationError("已领取或正在执行的任务不能删除，请先取消")
    await db.delete(task)
    await db.commit()
    logger.info("任务删除成功 | task={}", task.task_no)


async def _load_task(db: AsyncSession, task_id: str) -> Task:
    task = await db.get(
        Task,
        task_id,
        options=[
            selectinload(Task.site),
            selectinload(Task.device),
            selectinload(Task.template),
            selectinload(Task.subtasks).selectinload(SubTask.device),
        ],
    )
    if task is None:
        raise NotFoundError("任务不存在")
    task.subtasks.sort(key=lambda s: s.seq)
    return task


__all__ = ["router"]
