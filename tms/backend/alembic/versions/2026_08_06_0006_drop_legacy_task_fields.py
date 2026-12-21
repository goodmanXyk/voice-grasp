"""drop legacy task fields

Revision ID: 2026_08_06_0006
Revises: 2026_08_06_0004
Create Date: 2026-08-06
"""
from alembic import op

revision = "2026_08_06_0006"
down_revision = "2026_08_06_0004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.drop_column("tasks", "work_type")
    op.drop_column("tasks", "grab_type")


def downgrade() -> None:
    op.add_column("tasks", sa_column_work())
    op.add_column("tasks", sa_column_grab())


def sa_column_work():
    import sqlalchemy as sa
    return sa.Column("work_type", sa.String(50), nullable=True)


def sa_column_grab():
    import sqlalchemy as sa
    return sa.Column("grab_type", sa.String(50), nullable=True)