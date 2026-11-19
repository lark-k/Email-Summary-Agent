"""keep the messages shown in a forward preview and apply it once per requester

Revision ID: e87f6d2b4c09
Revises: d85c3f1a7e40
Create Date: 2026-11-19
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects.postgresql import ARRAY

revision: str = "e87f6d2b4c09"
down_revision: str | Sequence[str] | None = "d85c3f1a7e40"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("forward_request", sa.Column("preview_id", sa.Uuid(), nullable=True))
    op.add_column(
        "forward_request", sa.Column("message_ids", ARRAY(sa.BigInteger()), nullable=True)
    )
    op.create_unique_constraint(
        op.f("uq_forward_request_requester_id_preview_id"),
        "forward_request",
        ["requester_id", "preview_id"],
    )


def downgrade() -> None:
    op.drop_constraint(
        op.f("uq_forward_request_requester_id_preview_id"), "forward_request", type_="unique"
    )
    op.drop_column("forward_request", "message_ids")
    op.drop_column("forward_request", "preview_id")
