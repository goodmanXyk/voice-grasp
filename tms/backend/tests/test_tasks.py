"""任务状态机测试（待领取->已领取->正在执行->完成/失败）。"""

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
from app.models.task import Task
from app.models.task_template import TaskTemplate, TemplateStep


def _create_task(client, headers, seeded_data, **extra):
    payload = {
        "template_id": seeded_data["template"]["id"],
        "device_id": seeded_data["device"]["id"],
    }
    payload.update(extra)
    resp = client.post("/api/v1/tasks", json=payload, headers=headers)
    assert resp.status_code == 201, resp.text
    return resp.json()


async def _seed_async():
    async with async_session_factory() as db:
        site = Site(name="东京仓库", code="SITE-001")
        db.add(site)
        await db.flush()
        st1 = Station(site_id=site.id, name="拣选点A", code="A1", x=1.0, y=2.0, r=0.0,
                      station_type=StationType.WORK, trigger_type=StationTrigger.NO_TRIGGER)
        st2 = Station(site_id=site.id, name="拣选点B", code="B1", x=3.0, y=4.0, r=90.0,
                      station_type=StationType.WORK, trigger_type=StationTrigger.NO_TRIGGER)
        dev = Device(site_id=site.id, name="机器人01", code="ROB-01", device_type="chassis")
        tpl = TaskTemplate(site_id=site.id, name="货架拣选模板", code="TPL-001", template_type="货架")
        db.add_all([st1, st2, dev, tpl])
        await db.flush()
        db.add_all([
            TemplateStep(template_id=tpl.id, seq=0, station_id=st1.id, station_code="A1", action=TemplateStepAction.NAVIGATE),
            TemplateStep(template_id=tpl.id, seq=1, station_id=st2.id, station_code="B1", action=TemplateStepAction.NAVIGATE),
        ])
        await db.commit()
        return {"site": site, "st1": st1, "st2": st2, "device": dev, "template": tpl}


# ---------------- API 层（同步） ----------------

def test_create_task_snapshots_subtasks(client, admin_headers, seeded_data):
    task = _create_task(client, admin_headers, seeded_data)
    assert task["status"] == "pending"
    assert task["task_no"].startswith("T")
    # 单设备任务 = 1 个执行阶段子任务（无站点步骤）
    assert len(task["subtasks"]) == 1
    st = task["subtasks"][0]
    assert st["device_id"] == seeded_data["device"]["id"]
    assert st["status"] == "pending"
    assert st["station_code"] is None


def test_list_tasks_can_search_by_uuid(client, admin_headers, seeded_data):
    task = _create_task(client, admin_headers, seeded_data, name="Agent 创建的整理任务")
    resp = client.get(
        "/api/v1/tasks",
        params={"keyword": task["id"]},
        headers=admin_headers,
    )
    assert resp.status_code == 200, resp.text
    assert [item["id"] for item in resp.json()["items"]] == [task["id"]]


def test_create_task_disabled_template_rejected(client, admin_headers, seeded_data):
    tpl = seeded_data["template"]
    client.patch(f"/api/v1/templates/{tpl['id']}", json={"is_enabled": False}, headers=admin_headers)
    resp = client.post(
        "/api/v1/tasks",
        json={"template_id": tpl["id"], "device_id": seeded_data["device"]["id"]},
        headers=admin_headers,
    )
    assert resp.status_code == 422


def test_create_task_wrong_site_device_rejected(client, admin_headers, seeded_data):
    other_site = client.post(
        "/api/v1/sites",
        json={"name": "B场", "code": "B-1"},
        headers=admin_headers,
    ).json()
    other_dev = client.post(
        "/api/v1/devices",
        json={"site_id": other_site["id"], "name": "B机", "code": "B-ROB"},
        headers=admin_headers,
    ).json()
    resp = client.post(
        "/api/v1/tasks",
        json={
            "template_id": seeded_data["template"]["id"],
            "device_id": other_dev["id"],
        },
        headers=admin_headers,
    )
    assert resp.status_code == 422


def test_claim_holds_lock(client, admin_headers, seeded_data):
    t1 = _create_task(client, admin_headers, seeded_data, name="任务1")
    resp = client.post(f"/api/v1/tasks/{t1['id']}/subtasks/0/claim", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "claimed"

    t2 = _create_task(client, admin_headers, seeded_data, name="任务2")
    resp = client.post(f"/api/v1/tasks/{t2['id']}/subtasks/0/claim", headers=admin_headers)
    assert resp.status_code == 409


def test_cancel_releases_lock(client, admin_headers, seeded_data):
    t1 = _create_task(client, admin_headers, seeded_data, name="任务1")
    client.post(f"/api/v1/tasks/{t1['id']}/subtasks/0/claim", headers=admin_headers)
    resp = client.post(f"/api/v1/tasks/{t1['id']}/cancel", headers=admin_headers)
    assert resp.status_code == 200
    assert resp.json()["status"] == "cancelled"
    assert all(st["status"] == "skipped" for st in resp.json()["subtasks"])

    t2 = _create_task(client, admin_headers, seeded_data, name="任务2")
    resp = client.post(f"/api/v1/tasks/{t2['id']}/subtasks/0/claim", headers=admin_headers)
    assert resp.status_code == 200


def test_cancel_pending_ok_and_repeat_rejected(client, admin_headers, seeded_data):
    task = _create_task(client, admin_headers, seeded_data)
    resp = client.post(f"/api/v1/tasks/{task['id']}/cancel", headers=admin_headers)
    assert resp.status_code == 200
    resp2 = client.post(f"/api/v1/tasks/{task['id']}/cancel", headers=admin_headers)
    assert resp2.status_code == 422


def test_operator_can_create_claim_cancel(client, operator_headers, seeded_data):
    task = _create_task(client, operator_headers, seeded_data)
    assert task["status"] == "pending"
    resp = client.post(f"/api/v1/tasks/{task['id']}/subtasks/0/claim", headers=operator_headers)
    assert resp.status_code == 200
    resp = client.post(f"/api/v1/tasks/{task['id']}/cancel", headers=operator_headers)
    assert resp.status_code == 200


def test_delete_rules(client, admin_headers, seeded_data):
    # 待领取可删除
    t1 = _create_task(client, admin_headers, seeded_data, name="待领取可删")
    assert client.delete(f"/api/v1/tasks/{t1['id']}", headers=admin_headers).status_code == 204

    # 已领取禁止删除
    t2 = _create_task(client, admin_headers, seeded_data, name="已领取不可删")
    client.post(f"/api/v1/tasks/{t2['id']}/subtasks/0/claim", headers=admin_headers)
    resp = client.delete(f"/api/v1/tasks/{t2['id']}", headers=admin_headers)
    assert resp.status_code == 422
    assert "已领取或正在执行" in resp.json()["message"]

    # 已取消可删除
    t3 = _create_task(client, admin_headers, seeded_data, name="已取消可删")
    client.post(f"/api/v1/tasks/{t3['id']}/cancel", headers=admin_headers)
    assert client.delete(f"/api/v1/tasks/{t3['id']}", headers=admin_headers).status_code == 204


# ---------------- 模拟器 / 恢复（纯异步） ----------------

@pytest.mark.asyncio
async def test_retry_failed_task(fake_redis):
    from app.core.task_service import _reload_task, create_task, retry_task
    from app.schemas.task import TaskCreate

    ctx = await _seed_async()
    async with async_session_factory() as db:
        task = await create_task(
            db,
            TaskCreate(template_id=ctx["template"].id, device_id=ctx["device"].id, status="failed"),
            "test-user",
        )
    assert task.status == TaskStatus.FAILED

    async with async_session_factory() as db:
        task = await retry_task(db, task)
    assert task.status == TaskStatus.PENDING
    assert all(st.status == SubTaskStatus.PENDING for st in task.subtasks)


@pytest.mark.asyncio
async def test_startup_recovery_marks_running_failed(fake_redis):
    from app.core.recovery import startup_recovery
    from app.core.task_service import _reload_task, create_task, start_subtask, claim_subtask
    from app.schemas.task import TaskCreate
    from sqlalchemy import select
    from sqlalchemy.orm import selectinload

    ctx = await _seed_async()
    async with async_session_factory() as db:
        task = await create_task(
            db,
            TaskCreate(template_id=ctx["template"].id, device_id=ctx["device"].id),
            "test-user",
        )
        task = await claim_subtask(db, task, task.subtasks[0])
        task = await start_subtask(db, task, task.subtasks[0])

    # 模拟服务崩溃时任务停留在 running
    async with async_session_factory() as db:
        t = (
            await db.execute(
                select(Task)
                .options(selectinload(Task.subtasks))
                .where(Task.id == task.id)
            )
        ).scalar_one()
        t.status = TaskStatus.RUNNING
        for st in t.subtasks:
            st.status = SubTaskStatus.RUNNING
        await db.commit()

    await startup_recovery()

    async with async_session_factory() as db:
        task = await _reload_task(db, task.id)
    assert task.status == TaskStatus.FAILED
    assert "重启" in (task.error_message or "")
    assert task.subtasks[0].status == SubTaskStatus.FAILED
