"""任务与子任务模型。子任务为执行时快照，防止模板/站点后续改动影响历史任务。"""

import uuid
from datetime import datetime

from sqlalchemy import JSON, DateTime, Enum, Float, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel
from app.models.enums import (
    SubTaskStatus,
    TaskCaller,
    TaskPriority,
    TaskStatus,
    TemplateStepAction,
)


def generate_task_no() -> str:
    """生成任务编号: T + 时间戳 + 随机后缀。"""
    return f"T{datetime.now().strftime('%Y%m%d%H%M%S')}{uuid.uuid4().hex[:4].upper()}"


class Task(BaseModel):
    """任务表（母任务）。"""

    __tablename__ = "tasks"
    __table_args__ = ({"comment": "任务表"},)

    task_no: Mapped[str] = mapped_column(
        String(40), unique=True, nullable=False, default=generate_task_no, comment="任务编号"
    )
    site_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sites.id", ondelete="RESTRICT"), nullable=False
    )
    template_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("task_templates.id", ondelete="SET NULL"), nullable=True
    )
    name: Mapped[str] = mapped_column(String(200), nullable=False, comment="任务名称")
    caller: Mapped[TaskCaller] = mapped_column(
        Enum(TaskCaller, name="task_caller", native_enum=False),
        default=TaskCaller.MANUAL,
        nullable=False,
        comment="呼叫者",
    )
    device_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True,
        comment="主设备ID（子任务可指定不同设备）",
    )
    priority: Mapped[int] = mapped_column(
        Integer, default=TaskPriority.NORMAL, nullable=False, comment="优先级(1-10)"
    )
    target_station_id: Mapped[str | None] = mapped_column(
        String(36), nullable=True, comment="目标放置点站点ID（下单时确定）"
    )
    target_station_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="目标放置点名称快照"
    )
    target_station_code: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="目标放置点编号快照"
    )
    params: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
        comment="任务参数(含模拟器测试开关)",
    )
    status: Mapped[TaskStatus] = mapped_column(
        Enum(TaskStatus, name="task_status", native_enum=False),
        default=TaskStatus.PENDING,
        nullable=False,
        comment="任务状态",
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="错误信息")
    created_by: Mapped[str | None] = mapped_column(String(36), nullable=True, comment="创建者")
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="开始执行时间"
    )
    finished_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="结束时间"
    )

    subtasks: Mapped[list["SubTask"]] = relationship(
        "SubTask",
        back_populates="task",
        cascade="all, delete-orphan",
        order_by="SubTask.seq",
    )
    device: Mapped["Device"] = relationship("Device")
    template: Mapped["TaskTemplate"] = relationship("TaskTemplate")
    site: Mapped["Site"] = relationship("Site")

    @property
    def site_name(self) -> str | None:
        return self.site.name if self.site is not None else None

    @property
    def device_name(self) -> str | None:
        return self.device.name if self.device is not None else None

    @property
    def template_name(self) -> str | None:
        return self.template.name if self.template is not None else None


class SubTask(BaseModel):
    """子任务表（任务执行步骤快照）。每个子任务可指定执行设备（异构设备协同）。"""

    __tablename__ = "subtasks"
    __table_args__ = (
        UniqueConstraint("task_id", "seq", name="uq_subtask_task_seq"),
        {"comment": "子任务表"},
    )

    task_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("tasks.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="步骤序号(从0开始)")
    action: Mapped[TemplateStepAction] = mapped_column(
        Enum(TemplateStepAction, name="subtask_action", native_enum=False),
        nullable=False,
        comment="动作",
    )
    station_id: Mapped[str | None] = mapped_column(String(36), nullable=True)
    station_name: Mapped[str | None] = mapped_column(String(100), nullable=True, comment="站点名称快照")
    station_code: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="站点编号快照")
    trigger_type: Mapped[str | None] = mapped_column(String(20), nullable=True, comment="触发类型快照")
    target_x: Mapped[float | None] = mapped_column(Float, nullable=True, comment="X 坐标快照")
    target_y: Mapped[float | None] = mapped_column(Float, nullable=True, comment="Y 坐标快照")
    target_r: Mapped[float | None] = mapped_column(Float, nullable=True, comment="朝向快照")
    params: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
        comment="额外参数",
    )
    device_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("devices.id", ondelete="SET NULL"), nullable=True,
        comment="执行该子任务的设备ID（为空则用任务主设备）",
    )
    status: Mapped[SubTaskStatus] = mapped_column(
        Enum(SubTaskStatus, name="subtask_status", native_enum=False),
        default=SubTaskStatus.PENDING,
        nullable=False,
        comment="子任务状态",
    )
    error_message: Mapped[str | None] = mapped_column(Text, nullable=True, comment="错误信息")
    started_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="开始时间"
    )
    completed_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="完成时间"
    )

    task: Mapped["Task"] = relationship("Task", back_populates="subtasks")
    device: Mapped["Device"] = relationship("Device")

    @property
    def device_name(self) -> str | None:
        return self.device.name if self.device is not None else None


__all__ = ["Task", "SubTask", "generate_task_no"]