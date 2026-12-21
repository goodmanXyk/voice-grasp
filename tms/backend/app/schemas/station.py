"""站点 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import StationTrigger, StationType


class StationCreate(BaseModel):
    """创建站点。"""

    site_id: str
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_:+-]+$")
    x: float
    y: float
    r: float = 0.0
    variable_name: str | None = Field(default=None, max_length=100)
    slot_no: str | None = Field(default=None, max_length=50)
    trigger_type: StationTrigger = StationTrigger.NO_TRIGGER
    station_type: StationType = StationType.WORK
    template_id: str | None = Field(default=None, description="绑定的任务模板（可选）")
    template_seq: int | None = Field(default=None, ge=0, description="在模板中的步骤序号（可选，默认追加到最后）")
    description: str | None = Field(default=None, max_length=500)


class StationUpdate(BaseModel):
    """更新站点。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    x: float | None = None
    y: float | None = None
    r: float | None = None
    variable_name: str | None = Field(default=None, max_length=100)
    slot_no: str | None = Field(default=None, max_length=50)
    trigger_type: StationTrigger | None = None
    station_type: StationType | None = None
    template_id: str | None = Field(default=None, description="绑定的任务模板，传 null 解绑")
    template_seq: int | None = Field(default=None, ge=0, description="在模板中的步骤序号")
    description: str | None = Field(default=None, max_length=500)


class StationOut(BaseModel):
    """站点响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    site_id: str
    site_name: str | None = None
    name: str
    code: str
    x: float
    y: float
    r: float
    variable_name: str | None = None
    slot_no: str | None = None
    trigger_type: StationTrigger
    station_type: StationType
    template_id: str | None = None
    template_name: str | None = None
    template_seq: int | None = None
    description: str | None = None
    created_at: datetime
    updated_at: datetime


__all__ = ["StationCreate", "StationUpdate", "StationOut"]