"""通用 Schema: 分页响应与查询参数。"""

from typing import Generic, TypeVar

from pydantic import BaseModel, Field

T = TypeVar("T")


class Page(BaseModel, Generic[T]):
    """通用分页响应。"""

    items: list[T]
    total: int
    page: int
    page_size: int
    total_pages: int


class PageParams(BaseModel):
    """分页查询参数。"""

    page: int = Field(default=1, ge=1)
    page_size: int = Field(default=10, ge=1, le=100)


__all__ = ["Page", "PageParams"]