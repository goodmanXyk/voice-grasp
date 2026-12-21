"""设备模型。面向异构机器人/设备，v1 以台账 + 在线状态为主，协议适配器后续接入。"""

from datetime import datetime

from sqlalchemy import Boolean, DateTime, Enum, ForeignKey, String, UniqueConstraint
from sqlalchemy.orm import Mapped, mapped_column, relationship

from app.models.base import BaseModel
from app.models.enums import DeviceStatus


class Device(BaseModel):
    """设备表（机器人/异构设备）。"""

    __tablename__ = "devices"
    __table_args__ = (
        UniqueConstraint("site_id", "code", name="uq_device_site_code"),
        {"comment": "设备表"},
    )

    site_id: Mapped[str] = mapped_column(
        String(36), ForeignKey("sites.id", ondelete="CASCADE"), nullable=False
    )
    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="设备名称")
    code: Mapped[str] = mapped_column(String(50), nullable=False, comment="设备编号")
    device_type: Mapped[str] = mapped_column(
        String(50), default="chassis", nullable=False, comment="设备类型 (chassis/arm/composite)"
    )
    vendor: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="厂商")
    model: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="型号")
    chassis_code: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="底盘编号")
    vehicle_code: Mapped[str | None] = mapped_column(String(50), nullable=True, comment="车辆编号")
    ip: Mapped[str | None] = mapped_column(String(45), nullable=True, comment="IP 地址")
    mac: Mapped[str | None] = mapped_column(String(17), nullable=True, comment="MAC 地址")
    is_enabled: Mapped[bool] = mapped_column(
        Boolean, default=True, nullable=False, comment="是否启用"
    )
    status: Mapped[DeviceStatus] = mapped_column(
        Enum(DeviceStatus, name="device_status", native_enum=False),
        default=DeviceStatus.OFFLINE,
        nullable=False,
        comment="在线状态",
    )
    last_seen_at: Mapped[datetime | None] = mapped_column(
        DateTime(timezone=True), nullable=True, comment="最后心跳时间"
    )
    description: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="描述")

    site: Mapped["Site"] = relationship("Site")

    @property
    def site_name(self) -> str | None:
        return self.site.name if self.site is not None else None


__all__ = ["Device"]