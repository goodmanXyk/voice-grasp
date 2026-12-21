"""设备互斥锁。

优先使用 Redis（生产：跨实例互斥 + TTL）；Redis 不可用时自动降级为
进程内内存锁（本地开发无需安装 Redis）。单进程部署下内存锁同样有效。
"""

import asyncio

from app.core.logger import logger
from app.redis_client import get_redis

LOCK_PREFIX = "tms:device:lock:"
LOCK_TTL = 300  # 秒

_RELEASE_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("del", KEYS[1])
else
    return 0
end
"""

_RENEW_LUA = """
if redis.call("get", KEYS[1]) == ARGV[1] then
    return redis.call("expire", KEYS[1], ARGV[2])
else
    return 0
end
"""

# ---------- 内存锁降级（Redis 不可用时） ----------
_memory_locks: dict[str, str] = {}
_memory_lock_guard = asyncio.Lock()
_memory_mode = False


def _redis() -> object | None:
    """获取 Redis；不可用时返回 None。"""
    global _memory_mode
    try:
        return get_redis()
    except Exception:
        _memory_mode = True
        return None


async def _acquire_memory(device_id: str, task_id: str) -> bool:
    async with _memory_lock_guard:
        key = f"{LOCK_PREFIX}{device_id}"
        if key in _memory_locks:
            return False
        _memory_locks[key] = task_id
        return True


async def _release_memory(device_id: str, task_id: str) -> bool:
    async with _memory_lock_guard:
        key = f"{LOCK_PREFIX}{device_id}"
        if _memory_locks.get(key) == task_id:
            _memory_locks.pop(key, None)
            return True
        return False


async def acquire_device_lock(device_id: str, task_id: str) -> bool:
    """尝试获取设备锁。"""
    redis = _redis()
    if redis is None:
        ok = await _acquire_memory(device_id, task_id)
        if ok:
            logger.info("设备锁获取成功(内存) | device={} task={}", device_id, task_id)
        else:
            logger.warning("设备锁获取失败(内存, 已被占用) | device={} task={}", device_id, task_id)
        return ok

    ok = await redis.set(f"{LOCK_PREFIX}{device_id}", task_id, nx=True, ex=LOCK_TTL)
    if ok:
        logger.info("设备锁获取成功 | device={} task={}", device_id, task_id)
    else:
        logger.warning("设备锁获取失败 (已被占用) | device={} task={}", device_id, task_id)
    return bool(ok)


async def release_device_lock(device_id: str, task_id: str) -> bool:
    """释放设备锁（仅持有者可释放）。"""
    redis = _redis()
    if redis is None:
        ok = await _release_memory(device_id, task_id)
        if ok:
            logger.info("设备锁释放成功(内存) | device={} task={}", device_id, task_id)
        else:
            logger.warning("设备锁释放失败(内存, 非持有者) | device={} task={}", device_id, task_id)
        return ok

    lock_key = f"{LOCK_PREFIX}{device_id}"
    try:
        result = await redis.eval(_RELEASE_LUA, 1, lock_key, task_id)
    except Exception:
        value = await redis.get(lock_key)
        if value == task_id:
            await redis.delete(lock_key)
            result = 1
        else:
            result = 0
    if result:
        logger.info("设备锁释放成功 | device={} task={}", device_id, task_id)
    else:
        logger.warning("设备锁释放失败 (非持有者) | device={} task={}", device_id, task_id)
    return bool(result)


async def check_device_locked(device_id: str) -> str | None:
    """检查设备是否被锁定，返回持有锁的任务ID。"""
    redis = _redis()
    if redis is None:
        return _memory_locks.get(f"{LOCK_PREFIX}{device_id}")
    return await redis.get(f"{LOCK_PREFIX}{device_id}")


async def clear_all_device_locks() -> None:
    """清空所有设备锁（服务启动时调用）。"""
    global _memory_mode
    async with _memory_lock_guard:
        _memory_locks.clear()
    try:
        redis = _redis()
        if redis is not None:
            keys = []
            async for key in redis.scan_iter(match=f"{LOCK_PREFIX}*", count=100):
                keys.append(key)
            if keys:
                await redis.delete(*keys)
                logger.info("已清空 {} 个设备锁", len(keys))
    except Exception as e:
        logger.warning("清空设备锁失败 | error={}", e)


__all__ = [
    "acquire_device_lock",
    "release_device_lock",
    "check_device_locked",
    "clear_all_device_locks",
]