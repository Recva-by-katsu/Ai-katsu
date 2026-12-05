"""Persist video templates, remote assets and immutable native project snapshots.

Revision ID: a2b4c6d8e001
Revises: f1a3c5d7e902
"""
from alembic import op
import sqlalchemy as sa

revision = "a2b4c6d8e001"
down_revision = "f1a3c5d7e902"
branch_labels = None
depends_on = None


def common():
    return [sa.Column("id", sa.String(36), primary_key=True),
            sa.Column("user_id", sa.String(36), sa.ForeignKey("users.id", ondelete="CASCADE"), nullable=False),
            sa.Column("created_at", sa.DateTime(timezone=True), nullable=False)]


def upgrade():
    op.create_table("video_templates", *common(),
                    sa.Column("config", sa.JSON(), nullable=False),
                    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    op.create_table("video_assets", *common(),
                    sa.Column("editor_origin", sa.String(1024), nullable=False),
                    sa.Column("path", sa.String(512), nullable=False),
                    sa.Column("kind", sa.String(10), nullable=False),
                    sa.Column("size", sa.Integer(), nullable=False),
                    sa.Column("media_metadata", sa.JSON(), nullable=False))
    op.create_table("video_projects", *common(),
                    sa.Column("title", sa.String(200), nullable=False),
                    sa.Column("editor_origin", sa.String(1024), nullable=False),
                    sa.Column("plan", sa.JSON(), nullable=False),
                    sa.Column("template_snapshot", sa.JSON(), nullable=False),
                    sa.Column("native_project", sa.JSON(), nullable=False),
                    sa.Column("warnings", sa.JSON(), nullable=False),
                    sa.Column("status", sa.String(20), nullable=False),
                    sa.Column("progress", sa.Float(), nullable=False),
                    sa.Column("result_path", sa.String(512), nullable=False),
                    sa.Column("error", sa.String(500), nullable=False),
                    sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False))
    for table in ("video_templates", "video_assets", "video_projects"):
        op.create_index(f"ix_{table}_user_id", table, ["user_id"])
    op.create_index("ix_video_projects_status", "video_projects", ["status"])


def downgrade():
    for table in ("video_projects", "video_assets", "video_templates"):
        op.drop_table(table)
