"""任务 Schema。"""

from datetime import datetime

from pydantic import BaseModel, ConfigDict, Field

from app.models.enums import (
    SubTaskStatus,
    TaskCaller,
    TaskPriority,
    TaskStatus,
    TemplateStepAction,
)


class TaskCreate(BaseModel):
    """创建任务（基于模板生成子任务快照）。

    - 单设备任务：只需传 device_id，所有子任务由该设备执行。
    - 多设备（母任务/子任务协同）：传 subtask_device_ids，
      按模板步骤顺序为每个子任务指定执行设备；device_id 可省略（默认取第一个）。
    """

    template_id: str | None = Field(default=None, description="模板ID（与 template_code 二选一）")
    template_code: str | None = Field(default=None, description="模板编号（如 CF-001）")
    device_id: str | None = Field(default=None, description="主设备ID（可选）")
    device_codes: list[str] | None = Field(default=None, description="设备编号列表（如 [Coffee-01, Lumi-01]，与 device_id/subtask_device_ids 二选一）")
    subtask_device_ids: list[str] | None = Field(
        default=None,
        description="按步骤顺序为每个子任务指定设备ID，长度必须等于模板步骤数",
    )
    target_station_code: str | None = Field(
        default=None,
        description="目标放置点站点编号（下单时确定，须属于模板的点位集合）",
    )
    site_id: str | None = None
    name: str | None = Field(default=None, max_length=200)
    caller: TaskCaller = TaskCaller.MANUAL
    priority: TaskPriority = TaskPriority.NORMAL
    status: TaskStatus = Field(default=TaskStatus.PENDING, description="初始状态：pending(待领取)/claimed(已领取)/running(正在执行)/completed(完成)/failed(失败)")


class SubTaskOut(BaseModel):
    """子任务响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    seq: int
    action: TemplateStepAction
    station_id: str | None = None
    station_name: str | None = None
    station_code: str | None = None
    trigger_type: str | None = None
    target_x: float | None = None
    target_y: float | None = None
    target_r: float | None = None
    params: dict = Field(default_factory=dict)
    device_id: str | None = None
    device_name: str | None = None
    status: SubTaskStatus
    error_message: str | None = None
    started_at: datetime | None = None
    completed_at: datetime | None = None


class TaskOut(BaseModel):
    """任务列表响应。"""

    model_config = ConfigDict(from_attributes=True)

    id: str
    task_no: str
    site_id: str
    site_name: str | None = None
    template_id: str | None = None
    template_name: str | None = None
    name: str
    caller: TaskCaller
    device_id: str | None = None
    device_name: str | None = None
    target_station_id: str | None = None
    target_station_name: str | None = None
    target_station_code: str | None = None
    priority: int
    status: TaskStatus
    error_message: str | None = None
    created_by: str | None = None
    started_at: datetime | None = None
    finished_at: datetime | None = None
    created_at: datetime
    updated_at: datetime


class TaskDetailOut(TaskOut):
    """任务详情响应（含子任务）。"""

    subtasks: list[SubTaskOut] = Field(default_factory=list)


__all__ = ["TaskCreate", "TaskOut", "TaskDetailOut", "SubTaskOut"]