"""API 公共依赖。"""

from fastapi import Query

from app.schemas.common import PageParams


async def page_params(
    page: int = Query(default=1, ge=1),
    page_size: int = Query(default=10, ge=1, le=100),
) -> PageParams:
    """分页查询参数。"""
    return PageParams(page=page, page_size=page_size)


__all__ = ["page_params"]