"""add batch jobs

Revision ID: c59b7e2a4f16
Revises: b58e1f5a3d48
Create Date: 2026-11-16 18:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c59b7e2a4f16"
down_revision: str | Sequence[str] | None = "b58e1f5a3d48"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "batch_job",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=16), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("estimated_count", sa.Integer(), nullable=False),
        sa.Column("estimated_tokens", sa.BigInteger(), nullable=False),
        sa.Column("processed_count", sa.Integer(), server_default="0", nullable=False),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.Column(
            "cancel_requested", sa.Boolean(), server_default=sa.text("false"), nullable=False
        ),
        sa.Column(
            "started_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint("kind IN ('reprocess', 'eval')", name=op.f("ck_batch_job_kind")),
        sa.CheckConstraint(
            "estimated_count >= 0", name=op.f("ck_batch_job_estimated_count_non_negative")
        ),
        sa.CheckConstraint(
            "estimated_tokens >= 0", name=op.f("ck_batch_job_estimated_tokens_non_negative")
        ),
        sa.CheckConstraint(
            "processed_count >= 0", name=op.f("ck_batch_job_processed_non_negative")
        ),
        sa.CheckConstraint(
            "finished_at IS NULL OR finished_at >= started_at",
            name=op.f("ck_batch_job_finish_order"),
        ),
        sa.CheckConstraint(
            "("
            "status = 'running' AND reason IS NULL AND finished_at IS NULL"
            ") OR ("
            "status = 'rejected' AND reason IN ('batch_size', 'budget') "
            "AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'succeeded' AND reason = 'completed' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'cancelled' AND reason = 'cancelled' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'budget_exhausted' AND reason = 'budget' AND finished_at IS NOT NULL"
            ") OR ("
            "status = 'failed' AND reason = 'failed' AND finished_at IS NOT NULL"
            ")",
            name=op.f("ck_batch_job_status"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_batch_job")),
    )


def downgrade() -> None:
    op.drop_table("batch_job")
