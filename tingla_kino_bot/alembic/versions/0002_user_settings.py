"""User settings (kino language)

Revision ID: 0002_user_settings
Revises: 0001_initial_tingla
Create Date: 2026-12-15
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_user_settings"
down_revision = "0001_initial_tingla"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "user_settings",
        sa.Column("telegram_id", sa.BigInteger(), autoincrement=False, nullable=False),
        sa.Column("kino_lang", sa.String(length=8), nullable=True),
        sa.PrimaryKeyConstraint("telegram_id"),
    )


def downgrade() -> None:
    op.drop_table("user_settings")
