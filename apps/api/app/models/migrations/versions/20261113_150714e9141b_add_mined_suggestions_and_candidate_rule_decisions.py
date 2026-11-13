"""add mined suggestions and candidate rule decisions

Revision ID: 150714e9141b
Revises: 4945cbb86b73
Create Date: 2026-11-13 17:53:34.106164
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "150714e9141b"
down_revision: str | Sequence[str] | None = "4945cbb86b73"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "suggestion",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("kind", sa.String(length=32), nullable=False),
        sa.Column("proposal_hash", sa.String(length=64), nullable=False),
        sa.Column("payload", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("evidence", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("support_count", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), server_default="pending", nullable=False),
        sa.Column("window_start", sa.DateTime(timezone=True), nullable=False),
        sa.Column("window_end", sa.DateTime(timezone=True), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column(
            "refreshed_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("decided_by_id", sa.Integer(), nullable=True),
        sa.Column("decided_at", sa.DateTime(timezone=True), nullable=True),
        sa.Column("decision_note", sa.Text(), nullable=True),
        sa.Column("accepted_payload", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("effective_config_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint(
            "(status IN ('pending', 'stale') AND decided_by_id IS NULL AND decided_at IS NULL "
            "AND accepted_payload IS NULL AND effective_config_id IS NULL "
            "AND decision_note IS NULL) "
            "OR (status = 'accepted' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
            "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL) "
            "OR (status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
            "AND accepted_payload IS NULL AND effective_config_id IS NULL)",
            name=op.f("ck_suggestion_decision"),
        ),
        sa.CheckConstraint(
            "kind IN ('domain_filter', 'category_hint', 'cleaning_rule', 'distinction')",
            name=op.f("ck_suggestion_kind"),
        ),
        sa.CheckConstraint(
            "status IN ('pending', 'accepted', 'rejected', 'stale')",
            name=op.f("ck_suggestion_status"),
        ),
        sa.CheckConstraint(
            "char_length(decision_note) <= 1000", name=op.f("ck_suggestion_decision_note_length")
        ),
        sa.CheckConstraint("support_count > 0", name=op.f("ck_suggestion_support_count")),
        sa.CheckConstraint("window_start < window_end", name=op.f("ck_suggestion_window")),
        sa.ForeignKeyConstraint(
            ["decided_by_id"], ["app_user.id"], name=op.f("fk_suggestion_decided_by_id_app_user")
        ),
        sa.ForeignKeyConstraint(
            ["effective_config_id"],
            ["effective_config.id"],
            name=op.f("fk_suggestion_effective_config_id_effective_config"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_suggestion")),
        sa.UniqueConstraint("proposal_hash", name=op.f("uq_suggestion_proposal_hash")),
    )
    op.execute("""
        CREATE FUNCTION suggestion_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' THEN
                RAISE EXCEPTION 'suggestion history cannot be deleted' USING ERRCODE = '23514';
            END IF;
            IF OLD.status IN ('accepted', 'rejected') THEN
                RAISE EXCEPTION 'suggestion decision is immutable' USING ERRCODE = '23514';
            END IF;
            IF NEW.kind IS DISTINCT FROM OLD.kind
               OR NEW.payload IS DISTINCT FROM OLD.payload
               OR NEW.proposal_hash IS DISTINCT FROM OLD.proposal_hash THEN
                RAISE EXCEPTION 'suggestion proposal is immutable' USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER suggestion_decision_guard BEFORE UPDATE OR DELETE ON suggestion
            FOR EACH ROW EXECUTE FUNCTION suggestion_decision_guard();
    """)


def downgrade() -> None:
    op.drop_table("suggestion")
    op.execute("DROP FUNCTION suggestion_decision_guard()")
