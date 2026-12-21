"""请求日志中间件。"""

import time

from starlette.middleware.base import BaseHTTPMiddleware
from starlette.requests import Request

from app.core.logger import logger


class RequestLoggerMiddleware(BaseHTTPMiddleware):
    """记录请求方法与耗时。"""

    async def dispatch(self, request: Request, call_next):
        start = time.perf_counter()
        response = await call_next(request)
        duration_ms = (time.perf_counter() - start) * 1000
        logger.info(
            "{} {} -> {} | {:.1f}ms",
            request.method,
            request.url.path,
            response.status_code,
            duration_ms,
        )
        return response


__all__ = ["RequestLoggerMiddleware"]