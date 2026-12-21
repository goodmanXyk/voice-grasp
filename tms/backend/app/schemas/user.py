"""用户管理 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import UserRole


class UserCreate(BaseModel):
    """创建用户。"""

    username: str = Field(min_length=2, max_length=64, pattern=r"^[a-zA-Z0-9_.-]+$")
    password: str = Field(min_length=6, max_length=128)
    display_name: str = Field(min_length=1, max_length=64)
    role: UserRole = UserRole.OPERATOR


class UserUpdate(BaseModel):
    """更新用户。"""

    display_name: str | None = Field(default=None, min_length=1, max_length=64)
    role: UserRole | None = None
    is_active: bool | None = None
    password: str | None = Field(default=None, min_length=6, max_length=128)


class UserOut(BaseModel):
    """用户信息响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    username: str
    display_name: str
    role: UserRole
    is_active: bool
    last_login_at: datetime | None = None
    created_at: datetime


__all__ = ["UserCreate", "UserUpdate", "UserOut"]