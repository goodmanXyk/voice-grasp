"""init tms tables

Revision ID: 2026_08_05_0001
Revises:
Create Date: 2026-08-05
"""
from alembic import op

revision = "2026_08_05_0001"
down_revision = None
branch_labels = None
depends_on = None


def upgrade() -> None:
    """基于模型元数据创建全部表。"""
    bind = op.get_bind()
    from app.models import Base

    Base.metadata.create_all(bind=bind)


def downgrade() -> None:
    """删除全部表。"""
    bind = op.get_bind()
    from app.models import Base

    Base.metadata.drop_all(bind=bind)