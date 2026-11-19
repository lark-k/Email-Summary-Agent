"""add forward requests and one delivery row per recipient

Revision ID: d85c3f1a7e40
Revises: c84a7d2e5b18
Create Date: 2026-11-19 14:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "d85c3f1a7e40"
down_revision: str | Sequence[str] | None = "c84a7d2e5b18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "forward_request",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("requester_id", sa.Integer(), nullable=False),
        sa.Column("reviewer_id", sa.Integer(), nullable=True),
        sa.Column(
            "target",
            sa.Enum(
                "message",
                "thread",
                name="forward_target",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            nullable=False,
        ),
        sa.Column("review_required", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending_review",
                "rejected",
                "sent",
                "failed",
                name="forward_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="pending_review",
            nullable=False,
        ),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.ForeignKeyConstraint(
            ["message_id"], ["message.id"], name=op.f("fk_forward_request_message_id_message")
        ),
        sa.ForeignKeyConstraint(
            ["requester_id"],
            ["app_user.id"],
            name=op.f("fk_forward_request_requester_id_app_user"),
        ),
        sa.ForeignKeyConstraint(
            ["reviewer_id"],
            ["app_user.id"],
            name=op.f("fk_forward_request_reviewer_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"], ["thread.id"], name=op.f("fk_forward_request_thread_id_thread")
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forward_request")),
    )
    op.create_index(
        op.f("ix_forward_request_requester_id"), "forward_request", ["requester_id"], unique=False
    )
    op.create_index(
        op.f("ix_forward_request_thread_id"), "forward_request", ["thread_id"], unique=False
    )
    op.create_table(
        "forward_delivery",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("forward_id", sa.Integer(), nullable=False),
        sa.Column("recipient", sa.String(length=320), nullable=False),
        sa.Column(
            "status",
            sa.Enum(
                "pending",
                "sent",
                "failed",
                name="forward_delivery_status",
                native_enum=False,
                create_constraint=True,
                length=32,
            ),
            server_default="pending",
            nullable=False,
        ),
        sa.Column("attempts", sa.Integer(), server_default=sa.text("0"), nullable=False),
        sa.Column("provider_message_id", sa.Text(), nullable=True),
        sa.Column("error_code", sa.String(length=64), nullable=True),
        sa.Column("error_detail", sa.Text(), nullable=True),
        sa.Column("sent_at", sa.DateTime(timezone=True), nullable=True),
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
        sa.CheckConstraint("attempts >= 0", name=op.f("ck_forward_delivery_attempts_non_negative")),
        sa.CheckConstraint(
            "recipient = lower(recipient)", name=op.f("ck_forward_delivery_recipient_lowercase")
        ),
        sa.ForeignKeyConstraint(
            ["forward_id"],
            ["forward_request.id"],
            name=op.f("fk_forward_delivery_forward_id_forward_request"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_forward_delivery")),
        sa.UniqueConstraint(
            "forward_id", "recipient", name=op.f("uq_forward_delivery_forward_id_recipient")
        ),
    )
    op.create_index(
        op.f("ix_forward_delivery_forward_id"), "forward_delivery", ["forward_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_forward_delivery_forward_id"), table_name="forward_delivery")
    op.drop_table("forward_delivery")
    op.drop_index(op.f("ix_forward_request_thread_id"), table_name="forward_request")
    op.drop_index(op.f("ix_forward_request_requester_id"), table_name="forward_request")
    op.drop_table("forward_request")
