"""add held-out evaluation

Revision ID: f54c9d3e1b26
Revises: e53b8f2c0a15
Create Date: 2026-11-16 16:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "f54c9d3e1b26"
down_revision: str | Sequence[str] | None = "e53b8f2c0a15"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "eval_case",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("is_marketing", sa.Boolean(), nullable=False),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["confirmation_id"],
            ["annotation_confirmation.id"],
            name=op.f("fk_eval_case_confirmation_id_annotation_confirmation"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_eval_case_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_case")),
        sa.UniqueConstraint("confirmation_id", name=op.f("uq_eval_case_confirmation_id")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_eval_case_content_hash")),
    )
    op.create_index(op.f("ix_eval_case_thread_id"), "eval_case", ["thread_id"])
    op.create_table(
        "eval_run",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=True),
        sa.Column("example_set_version_id", sa.BigInteger(), nullable=True),
        sa.Column("macro_f1", sa.Float(), nullable=True),
        sa.Column("ad_false_kill_rate", sa.Float(), nullable=True),
        sa.Column("parsing_pass_rate", sa.Float(), nullable=True),
        sa.Column("recall", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("confusion", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("case_count", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_eval_run_effective_config_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["example_set_version_id"],
            ["example_set_version.id"],
            name=op.f("fk_eval_run_example_set_version_id_example_set_version"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_run")),
    )
    op.create_table(
        "eval_result",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("eval_run_id", sa.BigInteger(), nullable=False),
        sa.Column("eval_case_id", sa.BigInteger(), nullable=False),
        sa.Column("expected_category", sa.String(length=64), nullable=False),
        sa.Column("predicted_category", sa.String(length=64), nullable=False),
        sa.Column("expected_marketing", sa.Boolean(), nullable=False),
        sa.Column("predicted_marketing", sa.Boolean(), nullable=False),
        sa.Column("correct", sa.Boolean(), nullable=False),
        sa.ForeignKeyConstraint(
            ["eval_case_id"],
            ["eval_case.id"],
            name=op.f("fk_eval_result_eval_case_id_eval_case"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["eval_run_id"],
            ["eval_run.id"],
            name=op.f("fk_eval_result_eval_run_id_eval_run"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_eval_result")),
        sa.UniqueConstraint(
            "eval_run_id", "eval_case_id", name=op.f("uq_eval_result_eval_run_id_eval_case_id")
        ),
    )
    op.create_index(op.f("ix_eval_result_eval_run_id"), "eval_result", ["eval_run_id"])
    op.execute(
        """
        CREATE FUNCTION eval_case_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;
            END IF;
            RAISE EXCEPTION 'held-out case is immutable'
                USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER eval_case_freeze BEFORE UPDATE OR DELETE ON eval_case
            FOR EACH ROW EXECUTE FUNCTION eval_case_freeze();
        """
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER eval_case_freeze ON eval_case")
    op.execute("DROP FUNCTION eval_case_freeze()")
    op.drop_index(op.f("ix_eval_result_eval_run_id"), table_name="eval_result")
    op.drop_table("eval_result")
    op.drop_table("eval_run")
    op.drop_index(op.f("ix_eval_case_thread_id"), table_name="eval_case")
    op.drop_table("eval_case")
