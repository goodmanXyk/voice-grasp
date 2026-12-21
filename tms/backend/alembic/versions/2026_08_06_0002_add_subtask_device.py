"""add subtask device

Revision ID: 2026_08_06_0002
Revises: 2026_08_05_0001
Create Date: 2026-08-06
"""
from alembic import op
import sqlalchemy as sa

revision = "2026_08_06_0002"
down_revision = "2026_08_05_0001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("subtasks", sa.Column("device_id", sa.String(36), nullable=True, comment="执行该子任务的设备ID"))


def downgrade() -> None:
    op.drop_column("subtasks", "device_id")