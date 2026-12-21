"""服务重启恢复：遗留运行中任务置为失败，清空设备锁。"""

from app.core.time_utils import now_local

from sqlalchemy import select
from sqlalchemy.orm import selectinload

from app.core.device_lock import clear_all_device_locks
from app.core.logger import logger
from app.database import async_session_factory
from app.models.enums import SubTaskStatus, TaskStatus
from app.models.task import Task


async def startup_recovery() -> None:
    """启动时恢复现场。"""
    async with async_session_factory() as db:
        result = await db.execute(
            select(Task)
            .options(selectinload(Task.subtasks))
            .where(Task.status == TaskStatus.RUNNING)
        )
        tasks = result.scalars().all()
        now = now_local()
        for task in tasks:
            task.status = TaskStatus.FAILED
            task.error_message = "服务重启导致任务中断"
            task.finished_at = now
            for st in task.subtasks:
                if st.status == SubTaskStatus.RUNNING:
                    st.status = SubTaskStatus.FAILED
                    st.error_message = "服务重启导致任务中断"
        if tasks:
            await db.commit()
            logger.warning("启动恢复：{} 个运行中任务标记为失败", len(tasks))

    await clear_all_device_locks()
    logger.info("启动恢复完成")


__all__ = ["startup_recovery"]