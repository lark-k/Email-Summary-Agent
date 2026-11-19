"""let recipient rules select many groups, categories and customers

Revision ID: b82e6c4a1f90
Revises: 306a68450ae0
Create Date: 2026-11-19 09:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "b82e6c4a1f90"
down_revision: str | Sequence[str] | None = "306a68450ae0"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "recipient_rule",
        sa.Column(
            "include_unassigned",
            sa.Boolean(),
            server_default=sa.text("false"),
            nullable=False,
        ),
    )
    op.create_table(
        "recipient_rule_group",
        sa.Column("recipient_rule_id", sa.Integer(), nullable=False),
        sa.Column("mail_group_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["mail_group_id"],
            ["mail_group.id"],
            name=op.f("fk_recipient_rule_group_mail_group_id_mail_group"),
        ),
        sa.ForeignKeyConstraint(
            ["recipient_rule_id"],
            ["recipient_rule.id"],
            name=op.f("fk_recipient_rule_group_recipient_rule_id_recipient_rule"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "recipient_rule_id", "mail_group_id", name=op.f("pk_recipient_rule_group")
        ),
    )
    op.create_table(
        "recipient_rule_category",
        sa.Column("recipient_rule_id", sa.Integer(), nullable=False),
        sa.Column("category_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["category_id"],
            ["category.id"],
            name=op.f("fk_recipient_rule_category_category_id_category"),
        ),
        sa.ForeignKeyConstraint(
            ["recipient_rule_id"],
            ["recipient_rule.id"],
            name=op.f("fk_recipient_rule_category_recipient_rule_id_recipient_rule"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "recipient_rule_id", "category_id", name=op.f("pk_recipient_rule_category")
        ),
    )
    op.create_table(
        "recipient_rule_customer",
        sa.Column("recipient_rule_id", sa.Integer(), nullable=False),
        sa.Column("customer_id", sa.Integer(), nullable=False),
        sa.ForeignKeyConstraint(
            ["customer_id"],
            ["customer.id"],
            name=op.f("fk_recipient_rule_customer_customer_id_customer"),
        ),
        sa.ForeignKeyConstraint(
            ["recipient_rule_id"],
            ["recipient_rule.id"],
            name=op.f("fk_recipient_rule_customer_recipient_rule_id_recipient_rule"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint(
            "recipient_rule_id", "customer_id", name=op.f("pk_recipient_rule_customer")
        ),
    )
    op.execute(
        "INSERT INTO recipient_rule_group (recipient_rule_id, mail_group_id) "
        "SELECT id, mail_group_id FROM recipient_rule WHERE mail_group_id IS NOT NULL"
    )
    op.execute(
        "INSERT INTO recipient_rule_category (recipient_rule_id, category_id) "
        "SELECT id, category_id FROM recipient_rule WHERE category_id IS NOT NULL"
    )
    op.drop_index(op.f("ix_recipient_rule_mail_group_id"), table_name="recipient_rule")
    op.drop_index(op.f("ix_recipient_rule_category_id"), table_name="recipient_rule")
    op.drop_constraint(
        op.f("fk_recipient_rule_mail_group_id_mail_group"), "recipient_rule", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_recipient_rule_category_id_category"), "recipient_rule", type_="foreignkey"
    )
    op.drop_column("recipient_rule", "mail_group_id")
    op.drop_column("recipient_rule", "category_id")


def downgrade() -> None:
    # One value of each side is kept. Extra choices and include_unassigned are dropped.
    op.add_column("recipient_rule", sa.Column("mail_group_id", sa.Integer(), nullable=True))
    op.add_column("recipient_rule", sa.Column("category_id", sa.Integer(), nullable=True))
    op.execute(
        "UPDATE recipient_rule AS rule SET mail_group_id = ("
        "SELECT mail_group_id FROM recipient_rule_group "
        "WHERE recipient_rule_id = rule.id ORDER BY mail_group_id LIMIT 1)"
    )
    op.execute(
        "UPDATE recipient_rule AS rule SET category_id = ("
        "SELECT category_id FROM recipient_rule_category "
        "WHERE recipient_rule_id = rule.id ORDER BY category_id LIMIT 1)"
    )
    op.create_foreign_key(
        op.f("fk_recipient_rule_mail_group_id_mail_group"),
        "recipient_rule",
        "mail_group",
        ["mail_group_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_recipient_rule_category_id_category"),
        "recipient_rule",
        "category",
        ["category_id"],
        ["id"],
    )
    op.create_index(
        op.f("ix_recipient_rule_mail_group_id"), "recipient_rule", ["mail_group_id"], unique=False
    )
    op.create_index(
        op.f("ix_recipient_rule_category_id"), "recipient_rule", ["category_id"], unique=False
    )
    op.drop_table("recipient_rule_customer")
    op.drop_table("recipient_rule_category")
    op.drop_table("recipient_rule_group")
    op.drop_column("recipient_rule", "include_unassigned")
