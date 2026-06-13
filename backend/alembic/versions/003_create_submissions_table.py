"""create submissions table

Revision ID: 003
Revises: 002
Create Date: 2026-04-07
"""

from alembic import op
import sqlalchemy as sa

revision = "003"
down_revision = "002"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "submissions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("challenge_id", sa.Integer(), sa.ForeignKey("challenges.id"), nullable=False),
        sa.Column("user_id", sa.Integer(), sa.ForeignKey("users.id"), nullable=False),
        sa.Column("solution_file_s3_key", sa.String(length=512), nullable=False),
        sa.Column("csv_file_s3_key", sa.String(length=512), nullable=False),
        sa.Column("score", sa.Float(), nullable=True),
        sa.Column(
            "status",
            sa.Enum("pending_review", "grading", "accepted", "rejected",
                    name="submissionstatus", native_enum=False),
            nullable=False,
            server_default="pending_review",
        ),
        sa.Column("reviewer_note", sa.Text(), nullable=True),
        sa.Column("graded_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.func.now(),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index("ix_submissions_challenge_id", "submissions", ["challenge_id"])
    op.create_index("ix_submissions_user_id", "submissions", ["user_id"])
    # Unique constraint: one submission per user per challenge
    op.create_unique_constraint(
        "uq_submissions_user_challenge", "submissions", ["user_id", "challenge_id"]
    )


def downgrade() -> None:
    op.drop_constraint("uq_submissions_user_challenge", "submissions", type_="unique")
    op.drop_index("ix_submissions_user_id", table_name="submissions")
    op.drop_index("ix_submissions_challenge_id", table_name="submissions")
    op.drop_table("submissions")
