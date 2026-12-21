"""任务模板模型。模板 = 场地 + 基本信息 + 有序站点步骤。"""

from sqlalchemy import JSON, Boolean, Enum, ForeignKey, Integer, String, Text, UniqueConstraint
from sqlalchemy.dialects.postgresql import JSONB
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel
from app.models.enums import TemplateStepAction


class TaskTemplate(BaseModel):
    """任务模板表。"""

    __tablename__ = "task_templates"
    __table_args__ = (
        UniqueConstraint("site_id", "code", name="uq_template_site_code"),
        {"comment": "任务模板表"},
    )

    site_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sites.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="模板名称")
    code: Mapped[str] = mapped_column(String(50), nullable=False, comment="模板编号")
    description: Mapped[str | None] = mapped_column(Text, nullable=True, comment="模板描述")
    template_type: Mapped[str] = mapped_column(
        String(50), default="货架", nullable=False, comment="模板类型"
    )
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, comment="是否启用"
    )
    created_by: Mapped[str | None] = mapped_column(
        String(36), nullable=True, comment="创建者用户ID"
    )

    steps: Mapped[list["TemplateStep"]] = relationship(
        "TemplateStep",
        back_populates="template",
        cascade="all, delete-orphan",
        order_by="TemplateStep.seq",
    )
    site: Mapped["Site"] = relationship("Site")

    @property
    def site_name(self) -> str | None:
        return self.site.name if self.site is not None else None

    @property
    def step_count(self) -> int:
        return len(self.steps)


class TemplateStep(BaseModel):
    """模板步骤表（有序站点序列）。"""

    __tablename__ = "template_steps"
    __table_args__ = (
        UniqueConstraint("template_id", "seq", name="uq_template_step_seq"),
        {"comment": "模板步骤表"},
    )

    template_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("task_templates.id", ondelete="CASCADE"), nullable=False
    )
    seq: Mapped[int] = mapped_column(Integer, nullable=False, comment="步骤序号(从0开始)")
    station_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("stations.id", ondelete="SET NULL"), nullable=True
    )
    station_code: Mapped[str | None] = mapped_column(
        String(50), nullable=True, comment="站点编号快照"
    )
    action: Mapped[TemplateStepAction] = mapped_column(
        Enum(TemplateStepAction, name="template_step_action", native_enum=False),
        default=TemplateStepAction.NAVIGATE,
        nullable=False,
        comment="动作",
    )
    params: Mapped[dict] = mapped_column(
        JSON().with_variant(JSONB(), "postgresql"),
        default=dict,
        nullable=False,
        comment="额外参数",
    )

    template: Mapped["TaskTemplate"] = relationship("TaskTemplate", back_populates="steps")
    station: Mapped["Station"] = relationship("Station")

    @property
    def station_name(self) -> str | None:
        return self.station.name if self.station is not None else None


__all__ = ["TaskTemplate", "TemplateStep"]