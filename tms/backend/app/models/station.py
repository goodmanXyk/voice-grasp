"""站点模型。机器人的导航目标点，可绑定到任务模板（站点侧绑定）。"""

from sqlalchemy import Enum, Float, ForeignKey, Integer, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel
from app.models.enums import StationTrigger, StationType


class Station(BaseModel):
    """站点表。"""

    __tablename__ = "stations"
    __table_args__ = (
        UniqueConstraint("site_id", "code", name="uq_station_site_code"),
        {"comment": "站点表"},
    )

    site_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sites.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="站点名称")
    code: Mapped[str] = mapped_column(String(50), nullable=False, comment="站点编号")
    x: Mapped[float] = mapped_column(Float, nullable=False, comment="X 坐标")
    y: Mapped[float] = mapped_column(Float, nullable=False, comment="Y 坐标")
    r: Mapped[float] = mapped_column(Float, default=0.0, nullable=False, comment="朝向角度")
    variable_name: Mapped[str | None] = mapped_column(
        String(100), nullable=True, comment="变量名称"
    )
    slot_no: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="库位")
    trigger_type: Mapped[StationTrigger] = mapped_column(
        Enum(StationTrigger, name="station_trigger", native_enum=False),
        default=StationTrigger.NO_TRIGGER,
        nullable=False,
        comment="触发类型",
    )
    station_type: Mapped[StationType] = mapped_column(
        Enum(StationType, name="station_type", native_enum=False),
        default=StationType.WORK,
        nullable=False,
        comment="站点类型",
    )
    template_id: Mapped[str | None] = mapped_column(
        String(36), ForeignKey("task_templates.id", ondelete="SET NULL"), nullable=True,
        comment="绑定的任务模板",
    )
    template_seq: Mapped[int | None] = mapped_column(
        Integer, nullable=True, comment="在模板中的步骤序号(从0开始)"
    )
    description: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="描述")

    site: Mapped["Site"] = relationship("Site")
    template: Mapped["TaskTemplate"] = relationship("TaskTemplate")

    @property
    def site_name(self) -> str | None:
        return self.site.name if self.site is not None else None

    @property
    def template_name(self) -> str | None:
        return self.template.name if self.template is not None else None


__all__ = ["Station"]