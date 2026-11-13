"""add versioned redacted examples and candidate sets

Revision ID: 4945cbb86b73
Revises: 7d5e4ea9f869
Create Date: 2026-11-13 09:24:50.513977
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "4945cbb86b73"
down_revision: str | Sequence[str] | None = "7d5e4ea9f869"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "example_set_version",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_example_set_version_created_by_id_app_user"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_example_set_version")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_example_set_version_content_hash")),
    )
    op.create_table(
        "example",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("subject", sa.Text(), nullable=True),
        sa.Column("text", sa.Text(), nullable=False),
        sa.Column("reason", postgresql.JSONB(astext_type=sa.Text()), nullable=True),
        sa.Column("redaction_policy", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.ForeignKeyConstraint(
            ["category"], ["category.code"], name=op.f("fk_example_category_category")
        ),
        sa.ForeignKeyConstraint(
            ["confirmation_id"],
            ["annotation_confirmation.id"],
            name=op.f("fk_example_confirmation_id_annotation_confirmation"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["app_user.id"], name=op.f("fk_example_created_by_id_app_user")
        ),
        sa.ForeignKeyConstraint(
            ["thread_id"],
            ["thread.id"],
            name=op.f("fk_example_thread_id_thread"),
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_example")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_example_content_hash")),
    )
    op.create_index(
        op.f("ix_example_confirmation_id"), "example", ["confirmation_id"], unique=False
    )
    op.create_index(op.f("ix_example_thread_id"), "example", ["thread_id"], unique=False)
    op.create_table(
        "example_set_member",
        sa.Column("example_set_version_id", sa.BigInteger(), nullable=False),
        sa.Column("example_id", sa.BigInteger(), nullable=False),
        sa.Column("position", sa.Integer(), nullable=False),
        sa.CheckConstraint(
            "position >= 0", name=op.f("ck_example_set_member_position_non_negative")
        ),
        sa.ForeignKeyConstraint(
            ["example_id"],
            ["example.id"],
            name=op.f("fk_example_set_member_example_id_example"),
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["example_set_version_id"],
            ["example_set_version.id"],
            name=op.f("fk_example_set_member_example_set_version_id_example_set_version"),
        ),
        sa.PrimaryKeyConstraint(
            "example_set_version_id", "example_id", name=op.f("pk_example_set_member")
        ),
        sa.UniqueConstraint(
            "example_set_version_id",
            "position",
            name=op.f("uq_example_set_member_example_set_version_id_position"),
        ),
    )
    op.create_foreign_key(
        op.f("fk_effective_config_example_set_version_id_example_set_version"),
        "effective_config",
        "example_set_version",
        ["example_set_version_id"],
        ["id"],
    )
    op.execute("""
        CREATE FUNCTION example_text_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'example text is immutable; create a new revision'
                USING ERRCODE = '23514';
        END $$;
        CREATE TRIGGER example_text_freeze BEFORE UPDATE ON example
            FOR EACH ROW EXECUTE FUNCTION example_text_freeze();
        CREATE TRIGGER example_set_freeze BEFORE UPDATE OR DELETE ON example_set_version
            FOR EACH ROW EXECUTE FUNCTION config_snapshot_freeze();
        CREATE FUNCTION example_member_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE expected jsonb; actual_hash text;
        BEGIN
            IF TG_OP = 'DELETE' AND pg_trigger_depth() > 1 THEN
                RETURN OLD;
            END IF;
            IF TG_OP <> 'INSERT' THEN
                RAISE EXCEPTION 'example set membership is immutable' USING ERRCODE = '23514';
            END IF;
            SELECT snapshot->'members'->NEW.position INTO expected
                FROM example_set_version WHERE id = NEW.example_set_version_id;
            SELECT content_hash INTO actual_hash FROM example WHERE id = NEW.example_id;
            IF expected IS NULL OR actual_hash IS NULL
               OR expected->>'example_id' IS DISTINCT FROM NEW.example_id::text
               OR expected->>'content_hash' IS DISTINCT FROM actual_hash THEN
                RAISE EXCEPTION 'example member does not match version snapshot'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        CREATE TRIGGER example_member_guard BEFORE INSERT OR UPDATE OR DELETE ON example_set_member
            FOR EACH ROW EXECUTE FUNCTION example_member_guard();
    """)


def downgrade() -> None:
    # Only unused candidate configurations can be discarded. Never rewrite a snapshot
    # that was active or used by a result/annotation to make a downgrade appear valid.
    op.execute("""
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM effective_config c WHERE c.example_set_version_id IS NOT NULL
                AND (EXISTS (SELECT 1 FROM config_state s WHERE s.active_id = c.id)
                  OR EXISTS (SELECT 1 FROM classification r WHERE r.effective_config_id = c.id)
                  OR EXISTS (SELECT 1 FROM digest r WHERE r.effective_config_id = c.id)
                  OR EXISTS (SELECT 1 FROM annotation r WHERE r.effective_config_id = c.id))
            ) THEN
                RAISE EXCEPTION 'cannot downgrade: example configuration is active or referenced'
                    USING ERRCODE = '23514';
            END IF;
            UPDATE config_state SET candidate_id = NULL WHERE candidate_id IN (
                SELECT id FROM effective_config WHERE example_set_version_id IS NOT NULL
            );
            ALTER TABLE effective_config DISABLE TRIGGER effective_config_freeze;
            DELETE FROM effective_config WHERE example_set_version_id IS NOT NULL;
            ALTER TABLE effective_config ENABLE TRIGGER effective_config_freeze;
        END $$;
    """)
    op.drop_constraint(
        op.f("fk_effective_config_example_set_version_id_example_set_version"),
        "effective_config",
        type_="foreignkey",
    )
    op.drop_table("example_set_member")
    op.drop_index(op.f("ix_example_thread_id"), table_name="example")
    op.drop_index(op.f("ix_example_confirmation_id"), table_name="example")
    op.drop_table("example")
    op.drop_table("example_set_version")
    op.execute("DROP FUNCTION example_member_guard()")
    op.execute("DROP FUNCTION example_text_freeze()")
