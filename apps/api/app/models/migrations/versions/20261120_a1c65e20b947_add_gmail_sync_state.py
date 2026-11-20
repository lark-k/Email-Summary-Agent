"""add gmail_sync_state

Revision ID: a1c65e20b947
Revises: e87f6d2b4c09
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a1c65e20b947"
down_revision: str | Sequence[str] | None = "e87f6d2b4c09"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gmail_sync_state",
        sa.Column("id", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("history_id", sa.String(length=32), nullable=True),
        sa.Column("last_success_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("latest_seen_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("phase", sa.String(length=16), server_default="idle", nullable=False),
        sa.Column("manual", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("backfill_after", sa.DateTime(timezone=True), nullable=True),
        sa.Column("backfill_before", sa.DateTime(timezone=True), nullable=True),
        sa.Column("page_token", sa.Text(), nullable=True),
        sa.Column("pending_history_id", sa.String(length=32), nullable=True),
        sa.Column("pages_done", sa.Integer(), server_default="0", nullable=False),
        sa.Column("messages_seen", sa.Integer(), server_default="0", nullable=False),
        sa.Column("pause_reason", sa.String(length=32), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("id = 1", name=op.f("ck_gmail_sync_state_single_row")),
        sa.CheckConstraint("pages_done >= 0", name=op.f("ck_gmail_sync_state_pages_non_negative")),
        sa.CheckConstraint(
            "messages_seen >= 0", name=op.f("ck_gmail_sync_state_messages_non_negative")
        ),
        sa.CheckConstraint(
            "phase IN ('idle', 'history', 'backfill')", name=op.f("ck_gmail_sync_state_phase")
        ),
        sa.CheckConstraint(
            "pause_reason IS NULL OR pause_reason IN ('page_limit', 'time_limit')",
            name=op.f("ck_gmail_sync_state_pause_reason"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gmail_sync_state")),
    )


def downgrade() -> None:
    op.drop_table("gmail_sync_state")
