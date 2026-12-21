"""Redis 异步客户端。提供全局连接池与便捷访问。"""

from redis.asyncio import Redis
from redis.asyncio.connection import ConnectionPool

from app.config import settings
from app.core.logger import logger

_pool: ConnectionPool | None = None
_redis: Redis | None = None


async def init_redis() -> Redis:
    """初始化全局 Redis 连接池。连接失败时不残留坏客户端（以便设备锁降级为内存锁）。"""
    global _pool, _redis
    _pool = ConnectionPool.from_url(settings.redis_url, decode_responses=True)
    _redis = Redis(connection_pool=_pool)
    try:
        await _redis.ping()
    except Exception:
        _redis = None
        _pool = None
        raise
    logger.info("Redis 连接已建立 | host={}", settings.REDIS_HOST)
    return _redis


async def close_redis() -> None:
    """关闭 Redis 连接池。"""
    global _pool, _redis
    if _redis is not None:
        await _redis.aclose()
        _redis = None
    if _pool is not None:
        await _pool.disconnect()
        _pool = None
    logger.info("Redis 连接已关闭")


def get_redis() -> Redis:
    """获取全局 Redis 实例。"""
    if _redis is None:
        raise RuntimeError("Redis 未初始化，请先调用 init_redis()")
    return _redis


__all__ = ["init_redis", "close_redis", "get_redis"]