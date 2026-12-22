"""append model prediction history

Revision ID: 5e343d6a7f18
Revises: ae39d85f0c17
Create Date: 2026-12-22 13:18:48.720926
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "5e343d6a7f18"
down_revision: str | Sequence[str] | None = "ae39d85f0c17"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_prediction",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=True),
        sa.Column("batch_job_id", sa.BigInteger(), nullable=True),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=True),
        sa.Column("source", sa.String(length=16), nullable=False),
        sa.Column("workflow", sa.String(length=16), nullable=False),
        sa.Column("provider", sa.Text(), nullable=False),
        sa.Column("model_version", sa.Text(), nullable=False),
        sa.Column("predicted_category", sa.String(length=64), nullable=False),
        sa.Column("scores", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confidence", sa.Double(), nullable=True),
        sa.Column("automatic", sa.Boolean(), nullable=False),
        sa.Column("needs_review", sa.Boolean(), nullable=False),
        sa.Column("review_reasons", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("created_at", sa.DateTime(timezone=True), nullable=False),
        sa.CheckConstraint(
            "(source = 'eval' AND confirmation_id IS NOT NULL AND message_id IS NULL) OR "
            "(source <> 'eval' AND message_id IS NOT NULL AND confirmation_id IS NULL)",
            name=op.f("ck_model_prediction_input"),
        ),
        sa.CheckConstraint(
            "source IN ('live', 'reprocess', 'eval')", name=op.f("ck_model_prediction_source")
        ),
        sa.CheckConstraint(
            "workflow IN ('platform', 'license')", name=op.f("ck_model_prediction_workflow")
        ),
        sa.CheckConstraint(
            "NOT (automatic AND needs_review)", name=op.f("ck_model_prediction_decision")
        ),
        sa.CheckConstraint(
            "confidence BETWEEN 0 AND 1", name=op.f("ck_model_prediction_confidence")
        ),
        sa.ForeignKeyConstraint(
            ["batch_job_id"],
            ["batch_job.id"],
            name=op.f("fk_model_prediction_batch_job_id_batch_job"),
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_model_prediction_effective_config_id_effective_config"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_prediction")),
    )
    op.create_index(
        op.f("ix_model_prediction_batch_job_id"), "model_prediction", ["batch_job_id"], unique=False
    )
    op.create_index(
        op.f("ix_model_prediction_confirmation_id"),
        "model_prediction",
        ["confirmation_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_model_prediction_message_id"), "model_prediction", ["message_id"], unique=False
    )
    op.create_index(
        "ix_model_prediction_thread_history",
        "model_prediction",
        ["thread_id", "workflow", "id"],
        unique=False,
    )
    op.execute("""
        CREATE FUNCTION model_prediction_frozen() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'model prediction is immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    op.execute("""
        CREATE TRIGGER freeze_model_prediction
        BEFORE UPDATE OR DELETE OR TRUNCATE ON model_prediction
        FOR EACH STATEMENT EXECUTE FUNCTION model_prediction_frozen()
    """)


def downgrade() -> None:
    op.drop_table("model_prediction")
    op.execute("DROP FUNCTION model_prediction_frozen()")
