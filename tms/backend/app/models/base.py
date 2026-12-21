"""SQLAlchemy 声明式基类与公共模型基类。"""

import uuid
from datetime import datetime

from app.core.time_utils import now_local

from sqlalchemy import DateTime, String
from sqlalchemy.orm import DeclarativeBase, Mapped, mapped_column


def _utcnow() -> datetime:
    return now_local()


class Base(DeclarativeBase):
    """SQLAlchemy 2.0 声明式基类。"""


class BaseModel(Base):
    """公共模型基类：id / created_at / updated_at。"""

    __abstract__ = True

    id: Mapped[str] = mapped_column(
        String(36),
        primary_key=True,
        default=lambda: str(uuid.uuid4()),
        comment="UUID 主键",
    )
    created_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        nullable=False,
        comment="创建时间",
    )
    updated_at: Mapped[datetime] = mapped_column(
        DateTime(timezone=True),
        default=_utcnow,
        onupdate=_utcnow,
        nullable=False,
        comment="更新时间",
    )


__all__ = ["Base", "BaseModel"]