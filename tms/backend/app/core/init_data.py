"""初始化数据：首次启动创建超级管理员。"""

from sqlalchemy import select

from app.config import settings
from app.core.logger import logger
from app.core.password import hash_password
from app.database import async_session_factory
from app.models.enums import UserRole
from app.models.user import User


async def init_super_admin() -> None:
    """确保超级管理员账号存在。"""
    async with async_session_factory() as db:
        result = await db.execute(
            select(User).where(User.username == settings.SUPER_ADMIN_USERNAME)
        )
        user = result.scalar_one_or_none()
        if user is None:
            db.add(
                User(
                    username=settings.SUPER_ADMIN_USERNAME,
                    password_hash=hash_password(settings.SUPER_ADMIN_PASSWORD),
                    display_name=settings.SUPER_ADMIN_DISPLAY_NAME,
                    role=UserRole.ADMIN,
                    is_active=True,
                )
            )
            await db.commit()
            logger.info("超级管理员初始化完成 | username={}", settings.SUPER_ADMIN_USERNAME)
        else:
            logger.debug("超级管理员已存在 | username={}", settings.SUPER_ADMIN_USERNAME)


__all__ = ["init_super_admin"]