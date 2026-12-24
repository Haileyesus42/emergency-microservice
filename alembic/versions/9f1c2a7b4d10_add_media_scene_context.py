"""add media and scene context

Revision ID: 9f1c2a7b4d10
Revises: c6b56abdc4a9
Create Date: 2026-12-24 22:55:00.000000

"""
from __future__ import annotations

from alembic import op
import sqlalchemy as sa


revision = "9f1c2a7b4d10"
down_revision = "c6b56abdc4a9"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "emergency_media",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("capture_id", sa.String(length=64), nullable=False),
        sa.Column("object_key", sa.String(length=1024), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("content_type", sa.String(length=128), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("captured_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("width", sa.Integer(), nullable=True),
        sa.Column("height", sa.Integer(), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["emergency_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("object_key", name="uq_emergency_media_object_key"),
    )
    op.create_index("ix_emergency_media_case_id", "emergency_media", ["case_id"], unique=False)
    op.create_index("ix_emergency_media_capture_id", "emergency_media", ["capture_id"], unique=False)
    op.create_index(
        "ix_emergency_media_case_capture",
        "emergency_media",
        ["case_id", "capture_id"],
        unique=False,
    )

    op.create_table(
        "emergency_scene_context",
        sa.Column("id", sa.String(length=64), nullable=False),
        sa.Column("case_id", sa.String(length=64), nullable=False),
        sa.Column("capture_id", sa.String(length=64), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("provider", sa.String(length=64), nullable=False),
        sa.Column("model", sa.String(length=128), nullable=True),
        sa.Column("summary", sa.Text(), nullable=False),
        sa.Column("hazards_json", sa.Text(), nullable=False),
        sa.Column("people_count", sa.Integer(), nullable=True),
        sa.Column("environment", sa.String(length=128), nullable=True),
        sa.Column("confidence", sa.Float(), nullable=True),
        sa.Column("needs_human_review", sa.Boolean(), nullable=False),
        sa.Column("frame_media_ids_json", sa.Text(), nullable=False),
        sa.Column("analyzed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["emergency_cases.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("case_id", "capture_id", name="uq_scene_case_capture"),
    )
    op.create_index(
        "ix_emergency_scene_context_case_id",
        "emergency_scene_context",
        ["case_id"],
        unique=False,
    )
    op.create_index(
        "ix_emergency_scene_context_case_created",
        "emergency_scene_context",
        ["case_id", "created_at"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index("ix_emergency_scene_context_case_created", table_name="emergency_scene_context")
    op.drop_index("ix_emergency_scene_context_case_id", table_name="emergency_scene_context")
    op.drop_table("emergency_scene_context")
    op.drop_index("ix_emergency_media_case_capture", table_name="emergency_media")
    op.drop_index("ix_emergency_media_capture_id", table_name="emergency_media")
    op.drop_index("ix_emergency_media_case_id", table_name="emergency_media")
    op.drop_table("emergency_media")
