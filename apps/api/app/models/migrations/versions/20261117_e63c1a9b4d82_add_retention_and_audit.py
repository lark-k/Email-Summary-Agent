"""add retention, legal hold and audit

Revision ID: e63c1a9b4d82
Revises: d61a4c8e2f70
Create Date: 2026-11-17 14:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "e63c1a9b4d82"
down_revision: str | Sequence[str] | None = "d61a4c8e2f70"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_FREEZE = """
CREATE FUNCTION audit_event_frozen() RETURNS trigger
LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'UPDATE'
       OR current_setting('email_digest.audit_purge', true) IS DISTINCT FROM 'on' THEN
        RAISE EXCEPTION 'audit_event_immutable';
    END IF;
    RETURN OLD;
END;
$$
"""


def upgrade() -> None:
    op.add_column("message", sa.Column("message_id_hash", sa.String(length=64), nullable=True))
    op.add_column(
        "message", sa.Column("bodies_expired_at", sa.DateTime(timezone=True), nullable=True)
    )
    op.add_column("example", sa.Column("expired_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("eval_case", sa.Column("retention_until", sa.Date(), nullable=True))
    op.add_column("eval_case", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.create_table(
        "audit_event",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("actor_id", sa.Integer(), nullable=True),
        sa.Column("action", sa.String(length=64), nullable=False),
        sa.Column("subject_type", sa.String(length=32), nullable=True),
        sa.Column("subject_id", sa.String(length=64), nullable=True),
        sa.Column("before", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("after", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["actor_id"],
            ["app_user.id"],
            name=op.f("fk_audit_event_actor_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_audit_event")),
    )
    op.create_index(op.f("ix_audit_event_created_at"), "audit_event", ["created_at"])
    op.execute(_FREEZE)
    op.execute(
        """
        CREATE OR REPLACE FUNCTION example_text_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF current_setting('email_digest.retention', true) = 'on' THEN
                RETURN NEW;
            END IF;
            IF NEW.confirmation_id IS DISTINCT FROM OLD.confirmation_id
                OR NEW.thread_id IS DISTINCT FROM OLD.thread_id
                OR NEW.category IS DISTINCT FROM OLD.category
                OR NEW.subject IS DISTINCT FROM OLD.subject
                OR NEW.text IS DISTINCT FROM OLD.text
                OR NEW.reason IS DISTINCT FROM OLD.reason
                OR NEW.redaction_policy IS DISTINCT FROM OLD.redaction_policy
                OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
                OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
                OR NEW.created_at IS DISTINCT FROM OLD.created_at
            THEN
                RAISE EXCEPTION 'example text is immutable; create a new revision'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        """
    )
    op.execute(
        """
        CREATE OR REPLACE FUNCTION eval_case_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;
            END IF;
            IF TG_OP = 'UPDATE'
               AND NEW.confirmation_id IS NOT DISTINCT FROM OLD.confirmation_id
               AND NEW.thread_id IS NOT DISTINCT FROM OLD.thread_id
               AND NEW.category IS NOT DISTINCT FROM OLD.category
               AND NEW.is_marketing IS NOT DISTINCT FROM OLD.is_marketing
               AND NEW.content_hash IS NOT DISTINCT FROM OLD.content_hash
               AND NEW.created_at IS NOT DISTINCT FROM OLD.created_at THEN
                RETURN NEW;
            END IF;
            RAISE EXCEPTION 'held-out case is immutable' USING ERRCODE = '23514';
        END $$;
        """
    )
    op.execute(
        "CREATE TRIGGER audit_event_frozen BEFORE UPDATE OR DELETE ON audit_event "
        "FOR EACH ROW EXECUTE FUNCTION audit_event_frozen()"
    )
    op.create_table(
        "legal_hold",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("expires_on", sa.Date(), nullable=False),
        sa.Column("reason", sa.Text(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("char_length(reason) > 0", name=op.f("ck_legal_hold_reason_present")),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_legal_hold_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_legal_hold_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_legal_hold")),
        sa.UniqueConstraint("thread_id", name=op.f("uq_legal_hold_thread_id")),
    )
    op.create_table(
        "content_restriction",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("target", sa.String(length=16), nullable=False),
        sa.Column("value", sa.String(length=320), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "target IN ('group', 'domain', 'sender', 'thread')",
            name=op.f("ck_content_restriction_target"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_content_restriction_created_by_id_app_user"),
            ondelete="SET NULL",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_content_restriction")),
        sa.UniqueConstraint("target", "value", name=op.f("uq_content_restriction_target_value")),
    )


def downgrade() -> None:
    op.drop_table("content_restriction")
    op.drop_table("legal_hold")
    op.execute("DROP TRIGGER IF EXISTS audit_event_frozen ON audit_event")
    op.execute("DROP FUNCTION IF EXISTS audit_event_frozen()")
    op.drop_index(op.f("ix_audit_event_created_at"), table_name="audit_event")
    op.drop_table("audit_event")
    op.drop_column("eval_case", "disabled_at")
    op.drop_column("eval_case", "retention_until")
    op.drop_column("example", "expired_at")
    op.drop_column("message", "bodies_expired_at")
    op.drop_column("message", "message_id_hash")
