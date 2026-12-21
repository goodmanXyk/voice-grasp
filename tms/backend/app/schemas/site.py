"""场地 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import SiteStatus


class SiteCreate(BaseModel):
    """创建场地。"""

    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    address: str | None = Field(default=None, max_length=255)
    manager: str | None = Field(default=None, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    status: SiteStatus = SiteStatus.ACTIVE
    remark: str | None = Field(default=None, max_length=500)


class SiteUpdate(BaseModel):
    """更新场地。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    address: str | None = Field(default=None, max_length=255)
    manager: str | None = Field(default=None, max_length=64)
    phone: str | None = Field(default=None, max_length=32)
    status: SiteStatus | None = None
    remark: str | None = Field(default=None, max_length=500)


class SiteOut(BaseModel):
    """场地响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    name: str
    code: str
    address: str | None = None
    manager: str | None = None
    phone: str | None = None
    status: SiteStatus
    remark: str | None = None
    created_at: datetime
    updated_at: datetime


__all__ = ["SiteCreate", "SiteUpdate", "SiteOut"]