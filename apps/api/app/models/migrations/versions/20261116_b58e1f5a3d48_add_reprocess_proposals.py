"""add reprocess proposals

Revision ID: b58e1f5a3d48
Revises: a56d0e4f2c37
Create Date: 2026-11-16 17:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b58e1f5a3d48"
down_revision: str | Sequence[str] | None = "a56d0e4f2c37"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "reprocess_proposal",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=True),
        sa.Column("classified_message_id", sa.BigInteger(), nullable=True),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("proposed", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("diff", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'applied', 'discarded')",
            name=op.f("ck_reprocess_proposal_status"),
        ),
        sa.ForeignKeyConstraint(
            ["classified_message_id"],
            ["message.id"],
            name=op.f("fk_reprocess_proposal_classified_message_id_message"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_reprocess_proposal_effective_config_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_reprocess_proposal_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_reprocess_proposal")),
    )
    op.create_index(op.f("ix_reprocess_proposal_thread_id"), "reprocess_proposal", ["thread_id"])
    op.create_index(
        "uq_reprocess_proposal_pending_thread",
        "reprocess_proposal",
        ["thread_id"],
        unique=True,
        postgresql_where=sa.text("status = 'pending'"),
    )


def downgrade() -> None:
    op.drop_index("uq_reprocess_proposal_pending_thread", table_name="reprocess_proposal")
    op.drop_index(op.f("ix_reprocess_proposal_thread_id"), table_name="reprocess_proposal")
    op.drop_table("reprocess_proposal")
