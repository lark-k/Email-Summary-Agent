"""add gmail_oauth_token

Revision ID: b2d76f31c058
Revises: a1c65e20b947
Create Date: 2026-11-20
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b2d76f31c058"
down_revision: str | Sequence[str] | None = "a1c65e20b947"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "gmail_oauth_token",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("ciphertext", sa.LargeBinary(), nullable=False),
        sa.Column("scope", sa.String(length=200), nullable=False),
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
            "purpose IN ('collector', 'sender')", name=op.f("ck_gmail_oauth_token_purpose")
        ),
        sa.CheckConstraint("length(scope) > 0", name=op.f("ck_gmail_oauth_token_scope_present")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_gmail_oauth_token")),
        sa.UniqueConstraint("purpose", name=op.f("uq_gmail_oauth_token_purpose")),
    )


def downgrade() -> None:
    op.drop_table("gmail_oauth_token")
