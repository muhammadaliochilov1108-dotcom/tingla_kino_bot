"""VIP obuna, to'lovlar, kunlik limit va sozlamalar

Revision ID: 0002_vip
Revises: 0001_initial_tingla
Create Date: 2026-12-15
"""
from alembic import op
import sqlalchemy as sa

revision = "0002_vip"
down_revision = "0001_initial_tingla"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.add_column("users", sa.Column("vip_until", sa.DateTime(), nullable=True))
    op.add_column("users", sa.Column("vip_reminded", sa.Boolean(), nullable=False, server_default=sa.text("0")))
    op.add_column("users", sa.Column("is_banned", sa.Boolean(), nullable=False, server_default=sa.text("0")))
    op.add_column("users", sa.Column("last_seen_at", sa.DateTime(), nullable=True))

    op.create_table(
        "payments",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("charge_id", sa.String(length=255), nullable=False),
        sa.Column("stars", sa.Integer(), nullable=False),
        sa.Column("days", sa.Integer(), nullable=False),
        sa.Column("refunded", sa.Boolean(), nullable=False, server_default=sa.text("0")),
        sa.Column("created_at", sa.DateTime(), server_default=sa.func.now(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint("charge_id"),
    )
    op.create_index("ix_payments_user_id", "payments", ["user_id"])

    op.create_table(
        "daily_usage",
        sa.Column("user_id", sa.Integer(), nullable=False),
        sa.Column("day", sa.String(length=10), nullable=False),
        sa.Column("count", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(["user_id"], ["users.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("user_id", "day"),
    )
    op.create_table(
        "bot_settings",
        sa.Column("key", sa.String(length=40), nullable=False),
        sa.Column("value", sa.Integer(), nullable=False),
        sa.PrimaryKeyConstraint("key"),
    )


def downgrade() -> None:
    op.drop_table("bot_settings")
    op.drop_table("daily_usage")
    op.drop_index("ix_payments_user_id", table_name="payments")
    op.drop_table("payments")
    for name in ("last_seen_at", "is_banned", "vip_reminded", "vip_until"):
        op.drop_column("users", name)
