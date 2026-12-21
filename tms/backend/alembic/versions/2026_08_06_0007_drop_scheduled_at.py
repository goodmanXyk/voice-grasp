"""drop scheduled_at

Revision ID: 2026_08_06_0007
Revises: 2026_08_06_0006
Create Date: 2026-08-06
"""
from alembic import op
import sqlalchemy as sa

revision = "2026_08_06_0007"
down_revision = "2026_08_06_0006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("tasks", "scheduled_at")


def downgrade() -> None:
    op.add_column("tasks", sa.Column("scheduled_at", sa.DateTime(timezone=True), nullable=True))