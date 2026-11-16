"""add configuration audit

Revision ID: a56d0e4f2c37
Revises: f54c9d3e1b26
Create Date: 2026-11-16 16:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a56d0e4f2c37"
down_revision: str | Sequence[str] | None = "f54c9d3e1b26"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "config_audit",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("action", sa.String(length=32), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("from_config_id", sa.BigInteger(), nullable=True),
        sa.Column("to_config_id", sa.BigInteger(), nullable=True),
        sa.Column("gate_status", sa.String(length=32), nullable=True),
        sa.Column("reasons", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("signature", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"], ["app_user.id"], name=op.f("fk_config_audit_actor_id_app_user")
        ),
        sa.ForeignKeyConstraint(
            ["from_config_id"],
            ["effective_config.id"],
            name=op.f("fk_config_audit_from_config_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["to_config_id"],
            ["effective_config.id"],
            name=op.f("fk_config_audit_to_config_id_effective_config"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_config_audit")),
    )


def downgrade() -> None:
    op.drop_table("config_audit")
