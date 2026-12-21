"""日志配置。使用 Loguru，支持结构化输出与轮转。"""

import os
import sys

from loguru import logger

_CONFIGURED = False


def setup_logger() -> None:
    """初始化日志（幂等）。"""
    global _CONFIGURED
    if _CONFIGURED:
        return
    from app.config import settings

    log_dir = "logs"
    os.makedirs(log_dir, exist_ok=True)

    logger.remove()
    fmt = (
        "<green>{time:YYYY-MM-DD HH:mm:ss.SSS}</green> | "
        "<level>{level: <8}</level> | "
        "<cyan>{name}</cyan>:<cyan>{function}</cyan>:<cyan>{line}</cyan> - "
        "<level>{message}</level>"
    )
    logger.add(sys.stderr, level=settings.APP_LOG_LEVEL, format=fmt, enqueue=True)
    logger.add(
        f"{log_dir}/tms_{{time:YYYY-MM-DD}}.log",
        level="INFO",
        rotation="00:00",
        retention="14 days",
        compression="zip",
        enqueue=True,
        backtrace=False,
        diagnose=False,
    )
    _CONFIGURED = True


__all__ = ["logger", "setup_logger"]