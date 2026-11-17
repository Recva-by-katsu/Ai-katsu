"""add sandbox job/command tables

Revision ID: d8e2f4a1c903
Revises: c7a1f2d3e4b5
Create Date: 2026-11-16 10:20:00.000000
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = "d8e2f4a1c903"
down_revision: Union[str, None] = "c7a1f2d3e4b5"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "sandbox_jobs",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("title", sa.String(length=200), nullable=False),
        sa.Column("goal", sa.Text(), nullable=True),
        sa.Column("status", sa.String(length=20), nullable=False, server_default="pending"),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sandbox_jobs_user_id", "sandbox_jobs", ["user_id"])

    op.create_table(
        "sandbox_commands",
        sa.Column("id", sa.String(length=36), nullable=False),
        sa.Column("job_id", sa.String(length=36), nullable=False),
        sa.Column("user_id", sa.String(length=36), nullable=False),
        sa.Column("cmd", sa.Text(), nullable=False),
        sa.Column("risk", sa.String(length=10), nullable=False, server_default="low"),
        sa.Column("exit_code", sa.Integer(), nullable=True),
        sa.Column("stdout", sa.Text(), nullable=True),
        sa.Column("stderr", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["job_id"], ["sandbox_jobs.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_sandbox_commands_job_id", "sandbox_commands", ["job_id"])
    op.create_index("ix_sandbox_commands_user_id", "sandbox_commands", ["user_id"])


def downgrade() -> None:
    op.drop_index("ix_sandbox_commands_user_id", table_name="sandbox_commands")
    op.drop_index("ix_sandbox_commands_job_id", table_name="sandbox_commands")
    op.drop_table("sandbox_commands")
    op.drop_index("ix_sandbox_jobs_user_id", table_name="sandbox_jobs")
    op.drop_table("sandbox_jobs")
