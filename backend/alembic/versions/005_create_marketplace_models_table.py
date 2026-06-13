"""005 – create marketplace_models table

Revision ID: 005
Revises: 004
"""

from alembic import op
import sqlalchemy as sa

revision = "005"
down_revision = "004"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "marketplace_models",
        sa.Column("id", sa.Integer, primary_key=True, autoincrement=True),
        sa.Column("domain", sa.String(64), nullable=False, index=True),
        sa.Column("display_name", sa.String(256), nullable=False),
        sa.Column("description", sa.Text, nullable=False),
        sa.Column("accuracy_summary", sa.JSON, nullable=True),
        sa.Column("deployment_endpoint", sa.String(512), nullable=True),
        sa.Column(
            "status",
            sa.Enum("available", "deprecated", name="marketplacemodelstatus", native_enum=False),
            server_default="available",
            nullable=False,
        ),
        sa.Column("agent_run_id", sa.String(256), nullable=True),
        sa.Column("mlflow_model_uri", sa.String(512), nullable=True),
        sa.Column("created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("updated_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
    )


def downgrade() -> None:
    op.drop_table("marketplace_models")
