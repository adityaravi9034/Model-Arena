"""007 – add company_name column to users table

Revision ID: 007
Revises: 006
"""

from alembic import op
import sqlalchemy as sa

revision = "007"
down_revision = "006"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("company_name", sa.String(256), nullable=True))


def downgrade() -> None:
    op.drop_column("users", "company_name")
