"""健康检查接口。"""

from datetime import datetime, timezone

from fastapi import APIRouter

from app.config import settings

router = APIRouter(tags=["健康检查"])


@router.get("/healthz")
async def healthz():
    """存活探针。"""
    return {
        "status": "ok",
        "app": settings.APP_NAME,
        "env": settings.APP_ENV,
        "time": datetime.now(timezone.utc).isoformat(),
    }


__all__ = ["router"]