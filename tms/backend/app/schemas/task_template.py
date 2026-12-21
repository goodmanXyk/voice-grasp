"""任务模板 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import TemplateStepAction


class TemplateStepIn(BaseModel):
    """模板步骤输入。"""

    station_id: str | None = None
    station_code: str | None = Field(default=None, max_length=50)
    action: TemplateStepAction = TemplateStepAction.NAVIGATE
    params: dict = Field(default_factory=dict)


class TemplateStepOut(BaseModel):
    """模板步骤响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    seq: int
    station_id: str | None = None
    station_code: str | None = None
    station_name: str | None = None
    action: TemplateStepAction
    params: dict = Field(default_factory=dict)


class TemplateCreate(BaseModel):
    """创建模板。"""

    site_id: str
    name: str = Field(min_length=1, max_length=100)
    code: str = Field(min_length=1, max_length=50, pattern=r"^[A-Za-z0-9_-]+$")
    description: str | None = Field(default=None, max_length=2000)
    template_type: str = Field(default="货架", max_length=50)
    is_enabled: bool = True
    steps: list[TemplateStepIn] = Field(default_factory=list)


class TemplateUpdate(BaseModel):
    """更新模板。"""

    name: str | None = Field(default=None, min_length=1, max_length=100)
    description: str | None = Field(default=None, max_length=2000)
    template_type: str | None = Field(default=None, max_length=50)
    is_enabled: bool | None = None
    steps: list[TemplateStepIn] | None = None


class TemplateOut(BaseModel):
    """模板列表响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    site_id: str
    site_name: str | None = None
    name: str
    code: str
    description: str | None = None
    template_type: str
    is_enabled: bool
    step_count: int = 0
    created_by: str | None = None
    created_at: datetime
    updated_at: datetime


class TemplateDetailOut(TemplateOut):
    """模板详情响应（含步骤）。"""

    steps: list[TemplateStepOut] = Field(default_factory=list)


__all__ = [
    "TemplateStepIn",
    "TemplateStepOut",
    "TemplateCreate",
    "TemplateUpdate",
    "TemplateOut",
    "TemplateDetailOut",
]