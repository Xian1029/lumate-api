"""Persist Studio launch authorization and verified learning evidence."""

from alembic import op
import sqlalchemy as sa
from models.compat import CompatJSONB, CompatUUID

revision = "0037_studio_integration"
down_revision = "0036_per_user_ai_mode"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "studio_launches",
        sa.Column("id", CompatUUID(), primary_key=True),
        sa.Column("user_id", CompatUUID(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("course_id", CompatUUID(), sa.ForeignKey("courses.id"), nullable=False),
        sa.Column("chapter_id", sa.String(64), nullable=False),
        sa.Column("knowledge_point_id", CompatUUID(), sa.ForeignKey("knowledge_nodes.id"), nullable=False),
        sa.Column("learning_task_id", CompatUUID(), nullable=True),
        sa.Column("asset_id", CompatUUID(), nullable=False),
        sa.Column("asset_version", sa.Integer(), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
    )
    op.create_index("ix_studio_launches_user_id", "studio_launches", ["user_id"])
    op.create_table(
        "studio_learning_results",
        sa.Column("id", CompatUUID(), primary_key=True),
        sa.Column("client_id", sa.String(64), nullable=False),
        sa.Column("event_id", CompatUUID(), nullable=False),
        sa.Column("launch_id", CompatUUID(), sa.ForeignKey("studio_launches.id"), nullable=False),
        sa.Column("studio_session_id", CompatUUID(), nullable=False),
        sa.Column("completion_status", sa.String(16), nullable=False),
        sa.Column("asset_version", sa.Integer(), nullable=False),
        sa.Column("evidence", CompatJSONB(), nullable=False),
        sa.Column("processing_status", sa.String(24), nullable=False, server_default="recorded_only"),
        sa.Column("processing_reason", sa.String(200), nullable=True),
        sa.Column("received_at", sa.DateTime(timezone=True), server_default=sa.func.now()),
        sa.UniqueConstraint("client_id", "event_id", name="uq_studio_result_client_event"),
        sa.UniqueConstraint("client_id", "studio_session_id", name="uq_studio_result_client_session"),
    )


def downgrade() -> None:
    op.drop_table("studio_learning_results")
    op.drop_index("ix_studio_launches_user_id", table_name="studio_launches")
    op.drop_table("studio_launches")
