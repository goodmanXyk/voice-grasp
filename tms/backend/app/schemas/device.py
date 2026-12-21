"""设备 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import DeviceStatus


class DeviceCreate(BaseModel):
    """创建设备。"""

    site_id: str
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    device_type: str = Field(default="chassis", max_length=50)
    vendor: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=64)
    chassis_code: str | None = Field(default=None, max_length=50)
    vehicle_code: str | None = Field(default=None, max_length=50)
    ip: str | None = Field(default=None, max_length=45)
    mac: str | None = Field(default=None, max_length=17)
    is_enabled: bool = True
    description: str | None = Field(default=None, max_length=500)


class DeviceUpdate(BaseModel):
    """更新设备。"""

    site_id: str | None = None
    name: str | None = Field(default=None, min_length=1, max_length=100)
    device_type: str | None = Field(default=None, max_length=50)
    vendor: str | None = Field(default=None, max_length=64)
    model: str | None = Field(default=None, max_length=64)
    chassis_code: str | None = Field(default=None, max_length=50)
    vehicle_code: str | None = Field(default=None, max_length=50)
    ip: str | None = Field(default=None, max_length=45)
    mac: str | None = Field(default=None, max_length=17)
    is_enabled: bool | None = None
    description: str | None = Field(default=None, max_length=500)


class DeviceOut(BaseModel):
    """设备响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    site_id: str
    site_name: str | None = None
    name: str
    code: str
    device_type: str
    vendor: str | None = None
    model: str | None = None
    chassis_code: str | None = None
    vehicle_code: str | None = None
    ip: str | None = None
    mac: str | None = None
    is_enabled: bool
    status: DeviceStatus
    last_seen_at: datetime | None = None
    description: str | None = None
    created_at: datetime
    updated_at: datetime


__all__ = ["DeviceCreate", "DeviceUpdate", "DeviceOut"]