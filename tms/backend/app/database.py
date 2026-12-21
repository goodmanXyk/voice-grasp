"""异步数据库引擎与会话工厂。基于 SQLAlchemy 2.0 异步 API。"""

from collections.abc import AsyncGenerator

from sqlalchemy.ext.asyncio import (
    AsyncSession,
    async_sessionmaker,
    create_async_engine,
)

from app.config import settings

_engine_kwargs: dict = {"echo": False, "pool_pre_ping": True}
if settings.database_url.startswith(("postgresql", "mysql")):
    # 连接池参数仅适用于 PostgreSQL（SQLite/NullPool 不支持）
    _engine_kwargs.update(pool_size=10, max_overflow=20)

engine = create_async_engine(settings.database_url, **_engine_kwargs)

async_session_factory = async_sessionmaker(
    engine,
    class_=AsyncSession,
    expire_on_commit=False,
)


async def get_db() -> AsyncGenerator[AsyncSession, None]:
    """FastAPI 依赖注入: 提供数据库异步会话。"""
    async with async_session_factory() as session:
        try:
            yield session
        except Exception:
            await session.rollback()
            raise
        finally:
            await session.close()


__all__ = ["engine", "async_session_factory", "get_db"]