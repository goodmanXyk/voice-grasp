# -*- coding: utf-8 -*-
"""幂等创建展会单臂演示所需的 TMS 基础数据。"""

import asyncio

from sqlalchemy import select

from app.core.password import hash_password
from app.database import async_session_factory, engine
from app.models import (
    Device,
    Site,
    Station,
    TaskTemplate,
    TemplateStep,
    User,
)
from app.models.enums import TemplateStepAction, UserRole


async def main() -> None:
    async with async_session_factory() as db:
        admin = await db.scalar(select(User).where(User.username == "admin"))

        for username, display_name in (
            ("agent", "语音任务 Agent"),
            ("robot_worker", "10.88 机械臂 Worker"),
        ):
            user = await db.scalar(select(User).where(User.username == username))
            if user is None:
                db.add(User(
                    username=username,
                    password_hash=hash_password("change-me"),
                    display_name=display_name,
                    role=UserRole.OPERATOR,
                    is_active=True,
                ))

        site = await db.scalar(select(Site).where(Site.code == "EXPO-SINGLE-ARM"))
        if site is None:
            site = Site(name="展会单臂演示区", code="EXPO-SINGLE-ARM", remark="10.88 单臂无序抓取演示")
            db.add(site)
            await db.flush()

        station = await db.scalar(
            select(Station).where(Station.site_id == site.id, Station.code == "PICK-WORKSPACE")
        )
        if station is None:
            station = Station(
                site_id=site.id,
                name="无序抓取工作区",
                code="PICK-WORKSPACE",
                x=0.0,
                y=0.0,
                r=0.0,
                description="由 10.88 机械臂执行无序抓取",
            )
            db.add(station)
            await db.flush()

        device = await db.scalar(
            select(Device).where(Device.site_id == site.id, Device.code == "single-arm-worker-01")
        )
        if device is None:
            db.add(Device(
                site_id=site.id,
                name="10.88 无序抓取机械臂",
                code="single-arm-worker-01",
                device_type="arm",
                ip="192.168.10.88",
                is_enabled=True,
                description="展会单臂方案唯一执行设备",
            ))

        template = await db.scalar(
            select(TaskTemplate).where(
                TaskTemplate.site_id == site.id,
                TaskTemplate.code == "SINGLE-ARM-SORT-V01",
            )
        )
        if template is None:
            template = TaskTemplate(
                site_id=site.id,
                name="单臂无序抓取",
                code="SINGLE-ARM-SORT-V01",
                description="Agent 下发，10.88 机械臂领取并执行无序抓取；当前演示跳过托盘识别。",
                template_type="无序抓取",
                is_enabled=True,
                created_by=admin.id if admin else None,
            )
            template.steps = [TemplateStep(
                seq=0,
                station_id=station.id,
                station_code=station.code,
                action=TemplateStepAction.EXECUTE,
                params={"workflow_mode": "pick_only", "robot_ip": "192.168.10.88"},
            )]
            db.add(template)

        await db.commit()

    await engine.dispose()
    print("[OK] 单臂演示基础数据已就绪")


if __name__ == "__main__":
    asyncio.run(main())
