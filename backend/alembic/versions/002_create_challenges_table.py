"""create challenges table

Revision ID: 002
Revises: 001
Create Date: 2026-04-07
"""

from alembic import op
import sqlalchemy as sa

revision = "002"
down_revision = "001"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "challenges",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("title", sa.String(length=256), nullable=False),
        sa.Column("description", sa.Text(), nullable=False),
        sa.Column(
            "domain",
            sa.Enum("tabular", "nlp", "vision", "timeseries", "other",
                    name="challengedomain", native_enum=False),
            nullable=False,
        ),
        sa.Column("created_by_user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("dataset_s3_key", sa.String(length=512), nullable=False),
        sa.Column("evaluation_metric", sa.String(length=64), nullable=False),
        sa.Column("baseline_score", sa.Float(), nullable=False),
        sa.Column("deadline", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "status",
            sa.Enum("pending_review", "active", "closed",
                    name="challengestatus", native_enum=False),
            nullable=False,
            server_default="pending_review",
        ),
        sa.Column("reviewer_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=True),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("approved_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_challenges_status", "challenges", ["status"])
    op.create_index("ix_challenges_created_by", "challenges", ["created_by_user_id"])


def downgrade() -> None:
    op.drop_index("ix_challenges_created_by", table_name="challenges")
    op.drop_index("ix_challenges_status", table_name="challenges")
    op.drop_table("challenges")
