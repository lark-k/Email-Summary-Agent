"""add customer master data

Revision ID: a74b0c1d8e21
Revises: f71a8c2d5e90
Create Date: 2026-11-17 22:40:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "a74b0c1d8e21"
down_revision: str | Sequence[str] | None = "f71a8c2d5e90"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "customer",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("name", sa.String(length=200), nullable=False),
        sa.Column("name_key", sa.String(length=200), nullable=False),
        sa.Column("key_customer", sa.Boolean(), server_default=sa.text("false"), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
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
        sa.CheckConstraint("length(btrim(name)) > 0", name=op.f("ck_customer_name_not_empty")),
        sa.CheckConstraint(
            "name_key = lower(name_key)", name=op.f("ck_customer_name_key_lowercase")
        ),
        sa.CheckConstraint("length(name_key) > 0", name=op.f("ck_customer_name_key_not_empty")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_customer_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer")),
        sa.UniqueConstraint("name_key", name=op.f("uq_customer_name_key")),
    )
    op.create_table(
        "customer_domain",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("domain", sa.String(length=253), nullable=False),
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
            "domain = lower(domain)", name=op.f("ck_customer_domain_domain_lowercase")
        ),
        sa.CheckConstraint("length(domain) > 0", name=op.f("ck_customer_domain_domain_not_empty")),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_customer_domain_customer_id_customer"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_domain")),
        sa.UniqueConstraint("domain", name=op.f("uq_customer_domain_domain")),
    )
    op.create_index(
        op.f("ix_customer_domain_customer_id"), "customer_domain", ["customer_id"], unique=False
    )
    op.create_table(
        "customer_email",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.Column("email", sa.String(length=320), nullable=False),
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
        sa.CheckConstraint("email = lower(email)", name=op.f("ck_customer_email_email_lowercase")),
        sa.CheckConstraint("length(email) > 0", name=op.f("ck_customer_email_email_not_empty")),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_customer_email_customer_id_customer"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_customer_email")),
        sa.UniqueConstraint("email", name=op.f("uq_customer_email_email")),
    )
    op.create_index(
        op.f("ix_customer_email_customer_id"), "customer_email", ["customer_id"], unique=False
    )


def downgrade() -> None:
    op.drop_index(op.f("ix_customer_email_customer_id"), table_name="customer_email")
    op.drop_table("customer_email")
    op.drop_index(op.f("ix_customer_domain_customer_id"), table_name="customer_domain")
    op.drop_table("customer_domain")
    op.drop_table("customer")
