"""add task target station

Revision ID: 2026_08_06_0004
Revises: 2026_08_06_0003
Create Date: 2026-08-06
"""
from alembic import op
import sqlalchemy as sa

revision = "2026_08_06_0004"
down_revision = "2026_08_06_0003"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("tasks", sa.Column("target_station_id", sa.String(36), nullable=True, comment="目标放置点站点ID"))
    op.add_column("tasks", sa.Column("target_station_name", sa.String(100), nullable=True, comment="目标放置点名称快照"))
    op.add_column("tasks", sa.Column("target_station_code", sa.String(50), nullable=True, comment="目标放置点编号快照"))


def downgrade() -> None:
    op.drop_column("tasks", "target_station_code")
    op.drop_column("tasks", "target_station_name")
    op.drop_column("tasks", "target_station_id")