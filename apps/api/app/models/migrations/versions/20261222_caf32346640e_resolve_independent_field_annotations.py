"""resolve independent field annotations

Revision ID: caf32346640e
Revises: 5e343d6a7f18
Create Date: 2026-12-22 16:16:36.670897
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "caf32346640e"
down_revision: str | Sequence[str] | None = "5e343d6a7f18"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "annotation_decision",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("message_id", sa.BigInteger(), nullable=True),
        sa.Column("field", sa.String(length=32), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("annotation_id", sa.BigInteger(), nullable=True),
        sa.Column("reviewed_by_id", sa.Integer(), nullable=True),
        sa.Column("reviewed_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("baseline", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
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
            "(status = 'reviewed' AND reviewed_by_id IS NOT NULL AND reviewed_at IS NOT NULL) OR "
            "(status <> 'reviewed' AND reviewed_by_id IS NULL AND reviewed_at IS NULL)",
            name=op.f("ck_annotation_decision_reviewer"),
        ),
        sa.CheckConstraint(
            "(status IN ('unlabeled', 'disputed') AND annotation_id IS NULL) OR "
            "(status IN ('labeled','reviewed') AND annotation_id IS NOT NULL)",
            name=op.f("ck_annotation_decision_status"),
        ),
        sa.ForeignKeyConstraint(
            ["annotation_id"],
            ["annotation.id"],
            name=op.f("fk_annotation_decision_annotation_id_annotation"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["message_id"],
            ["message.id"],
            name=op.f("fk_annotation_decision_message_id_message"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["reviewed_by_id"],
            ["app_user.id"],
            name=op.f("fk_annotation_decision_reviewed_by_id_app_user"),
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_annotation_decision_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_annotation_decision")),
        sa.UniqueConstraint("annotation_id", name=op.f("uq_annotation_decision_annotation_id")),
    )
    op.create_index(
        "uq_decision_message_field",
        "annotation_decision",
        ["message_id", "field"],
        unique=True,
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )
    op.create_index(
        "uq_decision_thread_field",
        "annotation_decision",
        ["thread_id", "field"],
        unique=True,
        postgresql_where=sa.text("message_id IS NULL"),
    )
    op.add_column("annotation", sa.Column("is_license", sa.Boolean(), nullable=True))
    op.add_column("annotation", sa.Column("license_label", sa.String(length=32), nullable=True))
    op.add_column("annotation", sa.Column("subtype", sa.String(length=100), nullable=True))
    op.create_check_constraint(
        op.f("ck_annotation_business_labels"),
        "annotation",
        "(field <> 'business_label' AND is_license IS NULL "
        "AND license_label IS NULL AND subtype IS NULL) OR "
        "(field = 'business_label' AND is_license IS NOT NULL "
        "AND license_label IS NOT NULL AND ("
        "(is_license AND license_label IN ('activation','reset','trial','renew','unclassified')"
        " AND subtype IS NULL) OR "
        "(NOT is_license AND license_label = 'unclassified' AND subtype IS NOT NULL)))",
    )
    op.execute("""
        INSERT INTO annotation_decision
            (thread_id, message_id, field, status, annotation_id, baseline, created_at, updated_at)
        SELECT thread_id, message_id, field, 'labeled', id, original_state, created_at, updated_at
        FROM annotation WHERE status = 'active'
    """)
    op.drop_index(
        op.f("uq_annotation_active_message_field"),
        table_name="annotation",
        postgresql_where="(((status)::text = 'active'::text) AND (message_id IS NOT NULL))",
    )
    op.drop_index(
        op.f("uq_annotation_active_thread_field"),
        table_name="annotation",
        postgresql_where="(((status)::text = 'active'::text) AND (message_id IS NULL))",
    )
    op.create_index(
        "uq_annotation_active_message_author",
        "annotation",
        ["message_id", "field", "created_by_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND message_id IS NOT NULL"),
    )
    op.create_index(
        "uq_annotation_active_thread_author",
        "annotation",
        ["thread_id", "field", "created_by_id"],
        unique=True,
        postgresql_where=sa.text("status = 'active' AND message_id IS NULL"),
    )


def downgrade() -> None:
    # The old schema can represent only the effective revision. Retain the rest in history.
    op.execute("""
        UPDATE annotation a SET status = 'superseded'
        WHERE a.status = 'active' AND NOT EXISTS (
            SELECT 1 FROM annotation_decision d
            WHERE d.annotation_id = a.id AND d.baseline IS NOT NULL
                AND d.baseline <> 'null'::jsonb
        )
    """)
    op.execute("""
        UPDATE annotation a SET original_state = d.baseline
        FROM annotation_decision d WHERE a.id = d.annotation_id AND a.status = 'active'
    """)
    op.drop_constraint(op.f("ck_annotation_business_labels"), "annotation", type_="check")
    op.drop_index(
        "uq_annotation_active_thread_author",
        table_name="annotation",
        postgresql_where=sa.text("status = 'active' AND message_id IS NULL"),
    )
    op.drop_index(
        "uq_annotation_active_message_author",
        table_name="annotation",
        postgresql_where=sa.text("status = 'active' AND message_id IS NOT NULL"),
    )
    op.create_index(
        op.f("uq_annotation_active_thread_field"),
        "annotation",
        ["thread_id", "field"],
        unique=True,
        postgresql_where="(((status)::text = 'active'::text) AND (message_id IS NULL))",
    )
    op.create_index(
        op.f("uq_annotation_active_message_field"),
        "annotation",
        ["message_id", "field"],
        unique=True,
        postgresql_where="(((status)::text = 'active'::text) AND (message_id IS NOT NULL))",
    )
    op.drop_column("annotation", "subtype")
    op.drop_column("annotation", "license_label")
    op.drop_column("annotation", "is_license")
    op.drop_index(
        "uq_decision_thread_field",
        table_name="annotation_decision",
        postgresql_where=sa.text("message_id IS NULL"),
    )
    op.drop_index(
        "uq_decision_message_field",
        table_name="annotation_decision",
        postgresql_where=sa.text("message_id IS NOT NULL"),
    )
    op.drop_table("annotation_decision")
