"""场地模型。替代旧系统“门店”，作为资源分组单元。"""

from sqlalchemy import Enum, String
from sqlalchemy.orm import Mapped, mapped_column

from app.models.base import BaseModel
from app.models.enums import SiteStatus


class Site(BaseModel):
    """场地表。"""

    __tablename__ = "sites"
    __table_args__ = ({"comment": "场地表"},)

    name: Mapped[str] = mapped_column(String(100), nullable=False, comment="场地名称")
    code: Mapped[str] = mapped_column(
        String(50), unique=True, nullable=False, comment="场地编号"
    )
    address: Mapped[str | None] = mapped_column(String(255), nullable=True, comment="地址")
    manager: Mapped[str | None] = mapped_column(String(64), nullable=True, comment="负责人")
    phone: Mapped[str | None] = mapped_column(String(32), nullable=True, comment="联系电话")
    status: Mapped[SiteStatus] = mapped_column(
        Enum(SiteStatus, name="site_status", native_enum=False),
        default=SiteStatus.ACTIVE,
        nullable=False,
        comment="状态",
    )
    remark: Mapped[str | None] = mapped_column(String(500), nullable=True, comment="备注")


__all__ = ["Site"]