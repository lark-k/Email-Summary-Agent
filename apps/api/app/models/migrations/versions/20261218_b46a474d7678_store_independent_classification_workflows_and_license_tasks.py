"""store independent classification workflows and license tasks

Revision ID: b46a474d7678
Revises: c4f1a82e6b19
Create Date: 2026-12-18 13:59:00.299295
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "b46a474d7678"
down_revision: str | Sequence[str] | None = "c4f1a82e6b19"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "license_decision",
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=False),
        sa.Column("intent", sa.String(length=32), nullable=True),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("details", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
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
        sa.CheckConstraint(
            "status IN ('not_dispatched','review','pending','failed','dispatched')",
            name=op.f("ck_license_decision_license_status"),
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_license_decision_effective_config_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["message.id"],
            name=op.f("fk_license_decision_message_id_message"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_license_decision_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("thread_id", name=op.f("pk_license_decision")),
    )
    op.create_index(
        op.f("ix_license_decision_status"), "license_decision", ["status"], unique=False
    )
    op.create_table(
        "license_task",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("intent", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=32), nullable=False),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=False),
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
        sa.CheckConstraint(
            "intent IN ('activation','reset','trial','renew')",
            name=op.f("ck_license_task_dispatch_intent"),
        ),
        sa.CheckConstraint(
            "status IN ('pending','held','dispatched')", name=op.f("ck_license_task_task_status")
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_license_task_effective_config_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["message.id"],
            name=op.f("fk_license_task_message_id_message"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_license_task_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_license_task")),
        sa.UniqueConstraint("thread_id", "intent", name=op.f("uq_license_task_thread_id_intent")),
    )
    op.add_column(
        "app_setting",
        sa.Column("workflows", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "classification",
        sa.Column("platform_result", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )
    op.add_column(
        "eval_case",
        sa.Column("post_starts", postgresql.ARRAY(sa.Integer()), nullable=True),
    )
    op.add_column(
        "eval_result",
        sa.Column("predictions", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("eval_case", "post_starts")
    op.drop_column("eval_result", "predictions")
    op.drop_column("classification", "platform_result")
    op.drop_column("app_setting", "workflows")
    op.drop_table("license_task")
    op.drop_index(op.f("ix_license_decision_status"), table_name="license_decision")
    op.drop_table("license_decision")
