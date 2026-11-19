"""store the raw message and attachment bytes needed to forward it

Revision ID: c84a7d2e5b18
Revises: b82e6c4a1f90
Create Date: 2026-11-19 10:20:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c84a7d2e5b18"
down_revision: str | Sequence[str] | None = "b82e6c4a1f90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("message", sa.Column("raw_source", sa.LargeBinary(), nullable=True))
    op.add_column("message", sa.Column("original_block", sa.String(length=32), nullable=True))
    op.create_check_constraint(
        op.f("ck_message_original_block_known"),
        "message",
        "original_block IS NULL OR original_block = 'too_large'",
    )
    op.create_table(
        "message_attachment",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.Column("filename", sa.Text(), nullable=False),
        sa.Column("content_type", sa.String(length=255), nullable=True),
        sa.Column("content", sa.LargeBinary(), nullable=True),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_message_attachment_position_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["message.id"],
            name=op.f("fk_message_attachment_message_id_message"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_message_attachment")),
        sa.UniqueConstraint(
            "message_id", "position", name=op.f("uq_message_attachment_message_id_position")
        ),
    )
    op.create_index(
        op.f("ix_message_attachment_message_id"), "message_attachment", ["message_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_message_attachment_message_id"), table_name="message_attachment")
    op.drop_table("message_attachment")
    op.drop_constraint(op.f("ck_message_original_block_known"), "message", type_="check")
    op.drop_column("message", "original_block")
    op.drop_column("message", "raw_source")
