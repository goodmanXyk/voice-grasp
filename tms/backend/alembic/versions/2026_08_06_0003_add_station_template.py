"""add station template binding

Revision ID: 2026_08_06_0003
Revises: 2026_08_06_0002
Create Date: 2026-08-06
"""
from alembic import op
import sqlalchemy as sa

revision = "2026_08_06_0003"
down_revision = "2026_08_06_0002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("stations", sa.Column("template_id", sa.String(36), nullable=True, comment="绑定的任务模板"))
    op.add_column("stations", sa.Column("template_seq", sa.Integer(), nullable=True, comment="在模板中的步骤序号"))


def downgrade() -> None:
    op.drop_column("stations", "template_seq")
    op.drop_column("stations", "template_id")