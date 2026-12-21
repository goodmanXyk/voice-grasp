"""任务状态机服务。

状态机（对齐设备端流程）：
- 母任务: pending(待领取) -> claimed(已领取) -> running(正在执行) -> completed(完成) / failed(失败) / cancelled(取消)
- 子任务: pending(待领取) -> claimed(已领取) -> running(正在执行) -> completed(完成) / failed(失败) / skipped(跳过)
- 子任务 = 一台设备的一个执行阶段（不包含导航步骤；导航由机器人程序自行决定）
"""

from app.core.time_utils import now_local

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession
from sqlalchemy.orm import selectinload

from app.core.device_lock import (
    acquire_device_lock,
    check_device_locked,
    release_device_lock,
)
from app.core.logger import logger
from app.core.task_push import push_subtask_update, push_task_update
from app.exceptions import ConflictError, NotFoundError, ValidationError
from app.models.device import Device
from app.models.enums import (
    SubTaskStatus,
    TaskStatus,
    TemplateStepAction,
)
from app.models.station import Station
from app.models.task import SubTask, Task
from app.models.task_template import TaskTemplate
from app.schemas.task import TaskCreate

INITIAL_STATUSES = {
    TaskStatus.PENDING,
    TaskStatus.CLAIMED,
    TaskStatus.RUNNING,
    TaskStatus.COMPLETED,
    TaskStatus.FAILED,
}


async def _reload_task(db: AsyncSession, task_id: str) -> Task:
    """重新查询任务（含子任务，按 seq 排序）。"""
    result = await db.execute(
        select(Task)
        .options(
            selectinload(Task.site),
            selectinload(Task.device),
            selectinload(Task.template),
            selectinload(Task.subtasks).selectinload(SubTask.device),
        )
        .where(Task.id == task_id)
    )
    task = result.scalar_one()
    task.subtasks.sort(key=lambda st: st.seq)
    return task


async def create_task(
    db: AsyncSession, body: TaskCreate, created_by: str
) -> Task:
    """创建任务。

    - 模板 = 工作场景 + 点位集合（不定义执行顺序）
    - 任务 = 模板 + 目标放置点（可选）+ 执行设备（单设备或多设备阶段序列）
    - 子任务 = 执行阶段（一台设备一个阶段，action=execute）
    """
    # ---- 模板：支持 ID 或 编号(code) ----
    if body.template_id:
        template = await db.get(TaskTemplate, body.template_id)
    elif body.template_code:
        stmt = select(TaskTemplate).where(TaskTemplate.code == body.template_code)
        if body.site_id:
            stmt = stmt.where(TaskTemplate.site_id == body.site_id)
        template = await db.scalar(stmt)
        if template is None:
            raise NotFoundError(f"模板编号 '{body.template_code}' 不存在")
    else:
        raise ValidationError("请提供 template_id 或 template_code")
    if template is None:
        raise NotFoundError("任务模板不存在")
    if not template.is_enabled:
        raise ValidationError("任务模板已禁用，无法创建任务")

    site_id = body.site_id or template.site_id
    if site_id != template.site_id:
        raise ValidationError("任务场地与模板场地不一致")

    # 初始状态校验
    if body.status not in INITIAL_STATUSES:
        raise ValidationError("初始状态仅支持 待领取/已领取/正在执行/完成/失败")

    # ---- 解析设备：支持 设备ID列表 / 设备编号列表 / 单个设备ID ----
    subtask_device_ids = list(body.subtask_device_ids) if body.subtask_device_ids else None
    if subtask_device_ids is None and body.device_codes:
        subtask_device_ids = []
        for code in body.device_codes:
            d = await db.scalar(
                select(Device).where(Device.site_id == template.site_id, Device.code == code)
            )
            if d is None:
                raise NotFoundError(f"设备编号 '{code}' 不存在（或不属于该模板场地）")
            subtask_device_ids.append(d.id)
    primary_device_id = body.device_id
    if subtask_device_ids:
        if primary_device_id is None:
            primary_device_id = subtask_device_ids[0]
        for did in subtask_device_ids:
            d = await db.get(Device, did)
            if d is None:
                raise NotFoundError("设备不存在")
            if not d.is_enabled:
                raise ValidationError(f"设备 {d.code} 未启用，无法创建任务")
            if d.site_id != template.site_id:
                raise ValidationError(f"设备 {d.code} 与模板不属于同一场地")
    else:
        if primary_device_id is None:
            raise ValidationError("请提供设备：device_id / subtask_device_ids / device_codes")

    device = await db.get(Device, primary_device_id)
    if device is None:
        raise NotFoundError("设备不存在")
    if not device.is_enabled:
        raise ValidationError("设备未启用，无法创建任务")
    if device.site_id != template.site_id:
        raise ValidationError("设备与模板不属于同一场地")

    # ---- 目标放置点（可选，须属于模板点位集合） ----
    target_station = None
    if body.target_station_code:
        target_station = await db.scalar(
            select(Station).where(
                Station.site_id == template.site_id,
                Station.code == body.target_station_code,
            )
        )
        if target_station is None:
            raise NotFoundError(f"放置点 '{body.target_station_code}' 不存在")
        if target_station.template_id != template.id:
            raise ValidationError(f"放置点 '{body.target_station_code}' 不在该模板的点位集合中，请先绑定到模板")

    name = body.name or f"{template.name} · {device.name}"
    task = Task(
        site_id=template.site_id,
        template_id=template.id,
        name=name,
        caller=body.caller,
        device_id=device.id,
        target_station_id=target_station.id if target_station else None,
        target_station_name=target_station.name if target_station else None,
        target_station_code=target_station.code if target_station else None,
        priority=int(body.priority),
        params={},
        status=body.status,
        created_by=created_by,
    )
    db.add(task)
    await db.flush()

    # ---- 子任务 = 执行阶段（一台设备一个阶段，无站点步骤） ----
    if subtask_device_ids:
        for idx, did in enumerate(subtask_device_ids):
            db.add(
                SubTask(
                    task_id=task.id,
                    seq=idx,
                    action=TemplateStepAction.EXECUTE,
                    status=SubTaskStatus.PENDING,
                    device_id=did,
                )
            )
    else:
        db.add(
            SubTask(
                task_id=task.id,
                seq=0,
                action=TemplateStepAction.EXECUTE,
                status=SubTaskStatus.PENDING,
                device_id=device.id,
            )
        )

    await db.commit()
    task = await _reload_task(db, task.id)
    logger.info("任务创建成功 | task={} subtasks={} target={}", task.task_no, len(task.subtasks), task.target_station_code)
    await push_task_update(task, "task_created")
    return task




async def claim_subtask(db: AsyncSession, task: Task, subtask: SubTask) -> Task:
    """设备接受子任务：PENDING -> CLAIMED（已领取）。"""
    if task.status not in (TaskStatus.PENDING, TaskStatus.CLAIMED, TaskStatus.RUNNING):
        raise ValidationError(f"任务状态 {task.status.value} 不允许领取")
    if subtask.status != SubTaskStatus.PENDING:
        raise ValidationError(f"子任务状态 {subtask.status.value} 不允许领取")

    for st in task.subtasks:
        if st.seq < subtask.seq and st.status != SubTaskStatus.COMPLETED:
            raise ValidationError(f"前序阶段 {st.seq + 1} 尚未完成，不能领取本阶段")

    device_id = subtask.device_id or task.device_id
    if not device_id:
        raise ValidationError("子任务未分配设备")

    holder = await check_device_locked(device_id)
    if holder is not None and holder != task.id:
        raise ConflictError("设备已被其他任务占用")
    if holder is None:
        locked = await acquire_device_lock(device_id, task.id)
        if not locked:
            raise ConflictError("设备已被其他任务占用")

    subtask.status = SubTaskStatus.CLAIMED
    if task.status == TaskStatus.PENDING:
        task.status = TaskStatus.CLAIMED

    db.add(subtask)
    db.add(task)
    await db.commit()
    task = await _reload_task(db, task.id)
    subtask = next((x for x in task.subtasks if x.seq == subtask.seq), subtask)
    await push_subtask_update(task, subtask, "subtask_claimed")
    if task.status == TaskStatus.CLAIMED:
        await push_task_update(task, "task_claimed")
    logger.info("子任务已领取 | task={} step={} device={}", task.task_no, subtask.seq + 1, device_id)
    return task


async def start_subtask(db: AsyncSession, task: Task, subtask: SubTask) -> Task:
    """设备开始执行：CLAIMED -> RUNNING（正在执行）。"""
    if subtask.status != SubTaskStatus.CLAIMED:
        raise ValidationError(f"子任务状态 {subtask.status.value} 不允许开始执行，请先领取")

    now = now_local()
    subtask.status = SubTaskStatus.RUNNING
    subtask.started_at = now
    if task.status == TaskStatus.CLAIMED:
        task.status = TaskStatus.RUNNING
        task.started_at = now

    db.add(subtask)
    db.add(task)
    await db.commit()
    task = await _reload_task(db, task.id)
    subtask = next((x for x in task.subtasks if x.seq == subtask.seq), subtask)
    await push_subtask_update(task, subtask, "subtask_started")
    if task.status == TaskStatus.RUNNING:
        await push_task_update(task, "task_started")
    logger.info("子任务开始执行 | task={} step={}", task.task_no, subtask.seq + 1)
    return task


async def finish_subtask(db: AsyncSession, task: Task, subtask: SubTask) -> Task:
    """设备完成子任务：RUNNING -> COMPLETED；最后一个阶段完成时母任务完成。"""
    if subtask.status != SubTaskStatus.RUNNING:
        raise ValidationError(f"子任务状态 {subtask.status.value} 不允许完成")

    now = now_local()
    subtask.status = SubTaskStatus.COMPLETED
    subtask.completed_at = now
    db.add(subtask)

    remaining = [
        st for st in task.subtasks
        if st.status in (SubTaskStatus.PENDING, SubTaskStatus.CLAIMED, SubTaskStatus.RUNNING)
    ]
    if not remaining:
        task.status = TaskStatus.COMPLETED
        task.finished_at = now
        device_id = subtask.device_id or task.device_id
        if device_id:
            await release_device_lock(device_id, task.id)
    db.add(task)
    await db.commit()

    task = await _reload_task(db, task.id)
    subtask = next((x for x in task.subtasks if x.seq == subtask.seq), subtask)
    await push_subtask_update(task, subtask, "subtask_completed")
    if task.status == TaskStatus.COMPLETED:
        await push_task_update(task, "task_completed")
    logger.info("子任务已完成 | task={} step={}", task.task_no, subtask.seq + 1)
    return task


async def fail_subtask(db: AsyncSession, task: Task, subtask: SubTask, message: str) -> Task:
    """设备上报失败：子任务 FAILED，母任务 FAILED，其余阶段跳过。"""
    if subtask.status not in (SubTaskStatus.PENDING, SubTaskStatus.CLAIMED, SubTaskStatus.RUNNING):
        raise ValidationError(f"子任务状态 {subtask.status.value} 不允许上报失败")

    now = now_local()
    subtask.status = SubTaskStatus.FAILED
    subtask.error_message = message
    subtask.completed_at = now
    task.status = TaskStatus.FAILED
    task.error_message = message
    task.finished_at = now
    for st in task.subtasks:
        if st.status in (SubTaskStatus.PENDING, SubTaskStatus.CLAIMED):
            st.status = SubTaskStatus.SKIPPED
    device_id = subtask.device_id or task.device_id
    if device_id:
        await release_device_lock(device_id, task.id)
    db.add(task)
    await db.commit()

    task = await _reload_task(db, task.id)
    subtask = next((x for x in task.subtasks if x.seq == subtask.seq), subtask)
    await push_subtask_update(task, subtask, "subtask_failed")
    await push_task_update(task, "task_failed")
    logger.warning("子任务失败 | task={} step={} reason={}", task.task_no, subtask.seq + 1, message)
    return task


async def cancel_task(db: AsyncSession, task: Task) -> Task:
    """取消任务：PENDING/CLAIMED/RUNNING -> CANCELLED。"""
    if task.status not in (TaskStatus.PENDING, TaskStatus.CLAIMED, TaskStatus.RUNNING):
        raise ValidationError(f"当前状态 {task.status.value} 不允许取消")

    now = now_local()
    task.status = TaskStatus.CANCELLED
    task.finished_at = now
    for st in task.subtasks:
        if st.status in (SubTaskStatus.PENDING, SubTaskStatus.CLAIMED, SubTaskStatus.RUNNING):
            st.status = SubTaskStatus.SKIPPED
            if st.completed_at is None:
                st.completed_at = now

    if task.device_id:
        await release_device_lock(task.device_id, task.id)
    for st in task.subtasks:
        if st.device_id and st.device_id != task.device_id:
            await release_device_lock(st.device_id, task.id)

    db.add(task)
    await db.commit()
    task = await _reload_task(db, task.id)
    logger.info("任务已取消 | task={}", task.task_no)
    await push_task_update(task, "task_cancelled")
    return task


async def retry_task(db: AsyncSession, task: Task) -> Task:
    """重试失败任务：FAILED -> PENDING（重置子任务为待领取）。"""
    if task.status != TaskStatus.FAILED:
        raise ValidationError(f"当前状态 {task.status.value} 不允许重试")

    task.status = TaskStatus.PENDING
    task.error_message = None
    task.started_at = None
    task.finished_at = None
    for st in task.subtasks:
        st.status = SubTaskStatus.PENDING
        st.error_message = None
        st.started_at = None
        st.completed_at = None

    db.add(task)
    await db.commit()
    task = await _reload_task(db, task.id)
    logger.info("任务已重置为待领取 | task={}", task.task_no)
    await push_task_update(task, "task_created")
    return task


async def list_pending_tasks(db: AsyncSession, device_id: str) -> list[Task]:
    """设备轮询：返回该设备可领取的任务（按创建时间升序）。

    判定：任务状态为 PENDING/CLAIMED/RUNNING，且按顺序第一个状态为 PENDING 的子任务属于该设备。
    """
    result = await db.execute(
        select(Task)
        .where(Task.status.in_([TaskStatus.PENDING, TaskStatus.CLAIMED, TaskStatus.RUNNING]))
        .options(
            selectinload(Task.site),
            selectinload(Task.device),
            selectinload(Task.template),
            selectinload(Task.subtasks).selectinload(SubTask.device),
        )
        .order_by(Task.created_at.asc())
    )
    tasks = result.scalars().all()
    out: list[Task] = []
    for task in tasks:
        task.subtasks.sort(key=lambda st: st.seq)
        pending = [st for st in task.subtasks if st.status == SubTaskStatus.PENDING]
        if not pending:
            continue
        nxt = pending[0]
        if nxt.device_id is not None and nxt.device_id != device_id:
            continue
        if nxt.device_id is None and task.device_id != device_id:
            continue
        out.append(task)
    return out




__all__ = [
    "create_task",
    "claim_subtask",
    "start_subtask",
    "finish_subtask",
    "fail_subtask",
    "cancel_task",
    "retry_task",
    "list_pending_tasks",
    "_reload_task",
    "INITIAL_STATUSES",
]