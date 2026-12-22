"""record historical labels and frozen cohorts

Revision ID: b49e61a49fd2
Revises: ce0c6432f746
Create Date: 2026-12-22 18:58:40.837048
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b49e61a49fd2"
down_revision: str | Sequence[str] | None = "ce0c6432f746"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "historical_import",
        sa.Column("name", sa.String(length=32), nullable=False),
        sa.Column("author_id", sa.Integer(), nullable=False),
        sa.Column("digest", sa.String(length=64), nullable=False),
        sa.Column("summary", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("baselines", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["author_id"], ["app_user.id"], name=op.f("fk_historical_import_author_id_app_user")
        ),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_historical_import")),
        sa.UniqueConstraint("digest", name=op.f("uq_historical_import_digest")),
    )
    op.create_table(
        "historical_annotation",
        sa.Column("archive_id", sa.String(length=64), nullable=False),
        sa.Column("batch", sa.String(length=32), nullable=False),
        sa.Column("annotation_id", sa.BigInteger(), nullable=True),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=True),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("sources", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("holdout_row", sa.Integer(), nullable=True),
        sa.Column("has_customer_text", sa.Boolean(), nullable=False),
        sa.CheckConstraint(
            "holdout_row IS NULL OR holdout_row >= 2",
            name=op.f("ck_historical_annotation_holdout_row"),
        ),
        sa.ForeignKeyConstraint(
            ["annotation_id"],
            ["annotation.id"],
            name=op.f("fk_historical_annotation_annotation_id_annotation"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["batch"],
            ["historical_import.name"],
            name=op.f("fk_historical_annotation_batch_historical_import"),
        ),
        sa.ForeignKeyConstraint(
            ["confirmation_id"],
            ["annotation_confirmation.id"],
            name=op.f("fk_historical_annotation_confirmation_id_annotation_confirmation"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["dataset_group.id"],
            name=op.f("fk_historical_annotation_group_id_dataset_group"),
        ),
        sa.PrimaryKeyConstraint("archive_id", name=op.f("pk_historical_annotation")),
        sa.UniqueConstraint("annotation_id", name=op.f("uq_historical_annotation_annotation_id")),
        sa.UniqueConstraint(
            "confirmation_id", name=op.f("uq_historical_annotation_confirmation_id")
        ),
        sa.UniqueConstraint("holdout_row", name=op.f("uq_historical_annotation_holdout_row")),
    )
    op.create_index(
        op.f("ix_historical_annotation_group_id"),
        "historical_annotation",
        ["group_id"],
        unique=False,
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_historical_annotation_group_id"), table_name="historical_annotation")
    op.drop_table("historical_annotation")
    op.drop_table("historical_import")
