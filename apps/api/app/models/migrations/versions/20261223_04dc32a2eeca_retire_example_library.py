"""Retire the derived example library without updating immutable snapshots.

Revision ID: 04dc32a2eeca
Revises: b49e61a49fd2

Only the library's derived text, vectors and membership are discarded. The original
mail, confirmations, evaluation cases, predictions and configuration JSON remain.
Downgrading restores the empty schema, not the discarded text.
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "04dc32a2eeca"
down_revision: str | Sequence[str] | None = "b49e61a49fd2"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

_REFERENCES = ("batch_job", "eval_run", "effective_config")


def _retention(*, include_library: bool) -> None:
    kinds = ["body", "eval", "log", "audit"]
    if include_library:
        kinds.insert(1, "example")
    op.create_check_constraint(
        op.f("ck_app_setting_retention_positive"),
        "app_setting",
        " AND ".join(
            f"({kind}_retention_days IS NULL OR {kind}_retention_days > 0)" for kind in kinds
        ),
    )


def upgrade() -> None:
    # The retention contract covers derived text too. Never silently destroy a held copy.
    op.execute("""
        LOCK TABLE legal_hold, example IN SHARE ROW EXCLUSIVE MODE;
        DO $$ BEGIN
            IF EXISTS (
                SELECT 1 FROM example e JOIN legal_hold h ON h.thread_id = e.thread_id
                WHERE e.expired_at IS NULL AND h.expires_on >= CURRENT_DATE
            ) THEN
                RAISE EXCEPTION 'Cannot retire example text under active legal hold';
            END IF;
        END $$;
    """)
    for table in _REFERENCES:
        op.drop_column(table, "example_set_version_id")
    op.drop_column("classification", "examples_used")
    op.drop_constraint(op.f("ck_app_setting_retention_positive"), "app_setting", type_="check")
    op.drop_column("app_setting", "example_retention_days")
    _retention(include_library=False)
    op.drop_table("example_set_member")
    op.drop_table("example_set_version")
    op.drop_table("example")
    op.execute("DROP FUNCTION example_member_guard()")
    op.execute("DROP FUNCTION example_text_freeze()")
    op.execute("DROP FUNCTION example_search_text(text)")


def downgrade() -> None:
    op.drop_constraint(op.f("ck_app_setting_retention_positive"), "app_setting", type_="check")
    op.add_column("app_setting", sa.Column("example_retention_days", sa.Integer()))
    _retention(include_library=True)
    op.add_column(
        "classification",
        sa.Column(
            "examples_used",
            postgresql.JSONB(),
            server_default=sa.text("'[]'::jsonb"),
            nullable=False,
        ),
    )
    for table in _REFERENCES:
        op.add_column(table, sa.Column("example_set_version_id", sa.BigInteger()))

    # These standalone revisions define the original tables, immutable membership
    # triggers, tokenizer and vector indexes. Reuse their exact PostgreSQL definitions.
    for rev in ("4945cbb86b73", "c52a7e1b9d04", "e53b8f2c0a15"):
        op.get_context().script.get_revision(rev).module.upgrade()
    for table in ("batch_job", "eval_run"):
        op.create_foreign_key(
            op.f(f"fk_{table}_example_set_version_id_example_set_version"),
            table,
            "example_set_version",
            ["example_set_version_id"],
            ["id"],
        )
    op.add_column("example", sa.Column("disabled_at", sa.DateTime(timezone=True)))
    op.add_column("example", sa.Column("disabled_by_id", sa.Integer()))
    op.add_column("example", sa.Column("expired_at", sa.DateTime(timezone=True)))
    op.create_foreign_key(
        op.f("fk_example_disabled_by_id_app_user"),
        "example",
        "app_user",
        ["disabled_by_id"],
        ["id"],
    )
    op.create_check_constraint(
        op.f("ck_example_disabled_by"),
        "example",
        "(disabled_at IS NULL) = (disabled_by_id IS NULL)",
    )
    op.execute("""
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
    """)
