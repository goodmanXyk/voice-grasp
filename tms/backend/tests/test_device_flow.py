"""设备协同流程测试：待领取轮询 / 领取(已领取) / 开始执行 / 完成 / 失败。"""

import pytest

from app.database import async_session_factory
from app.models.device import Device
from app.models.enums import (
    StationTrigger,
    StationType,
    SubTaskStatus,
    TaskStatus,
    TemplateStepAction,
)
from app.models.site import Site
from app.models.station import Station
from app.models.task_template import TaskTemplate, TemplateStep


async def _seed_two_devices():
    async with async_session_factory() as db:
        site = Site(name="协同场地", code="COOP-1")
        db.add(site)
        await db.flush()
        st1 = Station(site_id=site.id, name="出餐口", code="OUT-1", x=1, y=2, station_type=StationType.WORK)
        st2 = Station(site_id=site.id, name="工位A", code="DESK-1", x=3, y=4, station_type=StationType.WORK)
        d1 = Device(site_id=site.id, name="咖啡机器人", code="COFFEE-1", device_type="other")
        d2 = Device(site_id=site.id, name="Lumi", code="LUMI-1", device_type="composite")
        tpl = TaskTemplate(site_id=site.id, name="咖啡配送模板", code="TPL-COFFEE", template_type="配送")
        db.add_all([st1, st2, d1, d2, tpl])
        await db.flush()
        db.add_all([
            TemplateStep(template_id=tpl.id, seq=0, station_id=st1.id, station_code="OUT-1", action=TemplateStepAction.NAVIGATE),
            TemplateStep(template_id=tpl.id, seq=1, station_id=st2.id, station_code="DESK-1", action=TemplateStepAction.NAVIGATE),
        ])
        await db.commit()
        return {"site": site, "d1": d1, "d2": d2, "tpl": tpl}


async def _make_task(body_kwargs):
    from app.core.task_service import create_task
    from app.schemas.task import TaskCreate

    async with async_session_factory() as db:
        return await create_task(db, TaskCreate(**body_kwargs), "device-test")


@pytest.mark.asyncio
async def test_multi_device_claim_start_complete_flow(fake_redis):
    from app.core.task_service import (
        claim_subtask,
        finish_subtask,
        list_pending_tasks,
        start_subtask,
        _reload_task,
    )

    ctx = await _seed_two_devices()
    task = await _make_task({
        "template_id": ctx["tpl"].id,
        "subtask_device_ids": [ctx["d1"].id, ctx["d2"].id],
        "name": "咖啡配送订单",
    })

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
    assert task.status == TaskStatus.PENDING
    assert task.subtasks[0].device_id == ctx["d1"].id
    assert task.subtasks[1].device_id == ctx["d2"].id

    # 咖啡机轮询到任务
    async with async_session_factory() as db:
        pending1 = await list_pending_tasks(db, ctx["d1"].id)
        pending2 = await list_pending_tasks(db, ctx["d2"].id)
    assert len(pending1) == 1 and pending1[0].id == task.id
    assert len(pending2) == 0

    # 咖啡机：领取(已领取) -> 开始执行 -> 完成
    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        task = await claim_subtask(db, task, task.subtasks[0])
    assert task.subtasks[0].status == SubTaskStatus.CLAIMED
    assert task.status == TaskStatus.CLAIMED

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        task = await start_subtask(db, task, task.subtasks[0])
    assert task.subtasks[0].status == SubTaskStatus.RUNNING
    assert task.status == TaskStatus.RUNNING

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        task = await finish_subtask(db, task, task.subtasks[0])
    assert task.subtasks[0].status == SubTaskStatus.COMPLETED
    assert task.subtasks[1].status == SubTaskStatus.PENDING
    assert task.status == TaskStatus.RUNNING

    # 轮到 Lumi 轮询
    async with async_session_factory() as db:
        pending1 = await list_pending_tasks(db, ctx["d1"].id)
        pending2 = await list_pending_tasks(db, ctx["d2"].id)
    assert len(pending1) == 0
    assert len(pending2) == 1 and pending2[0].id == task.id

    # Lumi：领取 -> 开始 -> 完成 -> 母任务完成
    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        task = await claim_subtask(db, task, task.subtasks[1])
        task = await start_subtask(db, task, task.subtasks[1])
        task = await finish_subtask(db, task, task.subtasks[1])
    assert task.status == TaskStatus.COMPLETED
    assert all(st.status == SubTaskStatus.COMPLETED for st in task.subtasks)
    assert task.finished_at is not None


@pytest.mark.asyncio
async def test_subtask_fail_fails_parent(fake_redis):
    from app.core.task_service import (
        claim_subtask,
        fail_subtask,
        _reload_task,
    )

    ctx = await _seed_two_devices()
    task = await _make_task({
        "template_id": ctx["tpl"].id,
        "subtask_device_ids": [ctx["d1"].id, ctx["d2"].id],
        "name": "失败场景",
    })

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        task = await claim_subtask(db, task, task.subtasks[0])
        task = await fail_subtask(db, task, task.subtasks[0], "咖啡机制作失败")

    assert task.status == TaskStatus.FAILED
    assert task.subtasks[0].status == SubTaskStatus.FAILED
    assert task.subtasks[1].status == SubTaskStatus.SKIPPED
    assert "咖啡机制作失败" in (task.error_message or "")


@pytest.mark.asyncio
async def test_claim_requires_order(fake_redis):
    from app.core.task_service import _reload_task, claim_subtask
    from app.exceptions import ValidationError

    ctx = await _seed_two_devices()
    task = await _make_task({
        "template_id": ctx["tpl"].id,
        "subtask_device_ids": [ctx["d1"].id, ctx["d2"].id],
        "name": "顺序校验",
    })

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
        with pytest.raises(ValidationError):
            await claim_subtask(db, task, task.subtasks[1])