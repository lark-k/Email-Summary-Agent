"""add improvement center controls

Revision ID: d61a4c8e2f70
Revises: c59b7e2a4f16
Create Date: 2026-11-17 02:30:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d61a4c8e2f70"
down_revision: str | Sequence[str] | None = "c59b7e2a4f16"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

OLD_DECISION = (
    "(status IN ('pending', 'stale') AND decided_by_id IS NULL AND decided_at IS NULL "
    "AND accepted_payload IS NULL AND effective_config_id IS NULL "
    "AND decision_note IS NULL) "
    "OR (status = 'accepted' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
    "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL) "
    "OR (status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
    "AND accepted_payload IS NULL AND effective_config_id IS NULL)"
)
NEW_DECISION = (
    "(status IN ('pending', 'stale') AND decided_by_id IS NULL AND decided_at IS NULL "
    "AND accepted_payload IS NULL AND effective_config_id IS NULL "
    "AND decision_note IS NULL) "
    "OR (status = 'accepted' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
    "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL) "
    "OR (status = 'rejected' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
    "AND accepted_payload IS NULL AND effective_config_id IS NULL) "
    "OR (status = 'revoked' AND decided_by_id IS NOT NULL AND decided_at IS NOT NULL "
    "AND accepted_payload IS NOT NULL AND effective_config_id IS NOT NULL)"
)
OLD_STATUS = "status IN ('pending', 'accepted', 'rejected', 'stale')"
NEW_STATUS = "status IN ('pending', 'accepted', 'rejected', 'stale', 'revoked')"
REVOKED = "(status = 'revoked') = (revoked_by_id IS NOT NULL AND revoked_at IS NOT NULL)"

# A decision stays fixed, except that an accepted rule can be revoked once and the list
# entry it added can go away (deleted in the settings or by the revocation).
NEW_GUARD = """
CREATE OR REPLACE FUNCTION suggestion_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF TG_OP = 'DELETE' THEN
        RAISE EXCEPTION 'suggestion history cannot be deleted' USING ERRCODE = '23514';
    END IF;
    IF OLD.status IN ('accepted', 'rejected', 'revoked')
       AND NOT (
           NEW.filter_entry_id IS NULL
           AND to_jsonb(NEW) - 'filter_entry_id' = to_jsonb(OLD) - 'filter_entry_id'
       )
       AND NOT (
           OLD.status = 'accepted' AND NEW.status = 'revoked'
           AND to_jsonb(NEW) - ARRAY['status', 'revoked_by_id', 'revoked_at',
                                     'revocation_note', 'filter_entry_id']
             = to_jsonb(OLD) - ARRAY['status', 'revoked_by_id', 'revoked_at',
                                     'revocation_note', 'filter_entry_id']
       ) THEN
        RAISE EXCEPTION 'suggestion decision is immutable' USING ERRCODE = '23514';
    END IF;
    IF NEW.kind IS DISTINCT FROM OLD.kind
       OR NEW.payload IS DISTINCT FROM OLD.payload
       OR NEW.proposal_hash IS DISTINCT FROM OLD.proposal_hash THEN
        RAISE EXCEPTION 'suggestion proposal is immutable' USING ERRCODE = '23514';
    END IF;
    RETURN NEW;
END $$;
"""
OLD_GUARD = """
CREATE OR REPLACE FUNCTION suggestion_decision_guard() RETURNS trigger LANGUAGE plpgsql AS $$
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
"""


def upgrade() -> None:
    op.add_column("example", sa.Column("disabled_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("example", sa.Column("disabled_by_id", sa.Integer(), nullable=True))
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

    op.add_column("suggestion", sa.Column("revoked_by_id", sa.Integer(), nullable=True))
    op.add_column("suggestion", sa.Column("revoked_at", sa.DateTime(timezone=True), nullable=True))
    op.add_column("suggestion", sa.Column("revocation_note", sa.Text(), nullable=True))
    op.add_column("suggestion", sa.Column("filter_entry_id", sa.Integer(), nullable=True))
    op.create_foreign_key(
        op.f("fk_suggestion_revoked_by_id_app_user"),
        "suggestion",
        "app_user",
        ["revoked_by_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_suggestion_filter_entry_id_filter_entry"),
        "suggestion",
        "filter_entry",
        ["filter_entry_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.drop_constraint(op.f("ck_suggestion_status"), "suggestion", type_="check")
    op.create_check_constraint(op.f("ck_suggestion_status"), "suggestion", NEW_STATUS)
    op.drop_constraint(op.f("ck_suggestion_decision"), "suggestion", type_="check")
    op.create_check_constraint(op.f("ck_suggestion_decision"), "suggestion", NEW_DECISION)
    op.create_check_constraint(op.f("ck_suggestion_revoked"), "suggestion", REVOKED)
    op.create_check_constraint(
        op.f("ck_suggestion_revocation_note_length"),
        "suggestion",
        "char_length(revocation_note) <= 1000",
    )
    op.execute(NEW_GUARD)

    op.add_column("batch_job", sa.Column("effective_config_id", sa.BigInteger(), nullable=True))
    op.add_column("batch_job", sa.Column("example_set_version_id", sa.BigInteger(), nullable=True))
    op.add_column("batch_job", sa.Column("eval_run_id", sa.BigInteger(), nullable=True))
    op.add_column("batch_job", sa.Column("created_by_id", sa.Integer(), nullable=True))
    op.add_column(
        "batch_job",
        sa.Column(
            "params",
            postgresql.JSONB(astext_type=sa.Text()),
            server_default=sa.text("'{}'::jsonb"),
            nullable=False,
        ),
    )
    op.create_foreign_key(
        op.f("fk_batch_job_effective_config_id_effective_config"),
        "batch_job",
        "effective_config",
        ["effective_config_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_batch_job_example_set_version_id_example_set_version"),
        "batch_job",
        "example_set_version",
        ["example_set_version_id"],
        ["id"],
    )
    op.create_foreign_key(
        op.f("fk_batch_job_eval_run_id_eval_run"),
        "batch_job",
        "eval_run",
        ["eval_run_id"],
        ["id"],
        ondelete="SET NULL",
    )
    op.create_foreign_key(
        op.f("fk_batch_job_created_by_id_app_user"),
        "batch_job",
        "app_user",
        ["created_by_id"],
        ["id"],
    )


def downgrade() -> None:
    op.drop_constraint(op.f("fk_batch_job_created_by_id_app_user"), "batch_job", type_="foreignkey")
    op.drop_constraint(op.f("fk_batch_job_eval_run_id_eval_run"), "batch_job", type_="foreignkey")
    op.drop_constraint(
        op.f("fk_batch_job_example_set_version_id_example_set_version"),
        "batch_job",
        type_="foreignkey",
    )
    op.drop_constraint(
        op.f("fk_batch_job_effective_config_id_effective_config"), "batch_job", type_="foreignkey"
    )
    for column in ("params", "created_by_id", "eval_run_id", "example_set_version_id"):
        op.drop_column("batch_job", column)
    op.drop_column("batch_job", "effective_config_id")

    # History cannot be deleted; a revoked rule no longer applies, as a rejected one.
    op.execute(OLD_GUARD)
    op.drop_constraint(op.f("ck_suggestion_revocation_note_length"), "suggestion", type_="check")
    op.drop_constraint(op.f("ck_suggestion_revoked"), "suggestion", type_="check")
    op.execute(
        "UPDATE suggestion SET status = 'rejected', accepted_payload = NULL, "
        "effective_config_id = NULL WHERE status = 'revoked'"
    )
    op.drop_constraint(op.f("ck_suggestion_decision"), "suggestion", type_="check")
    op.create_check_constraint(op.f("ck_suggestion_decision"), "suggestion", OLD_DECISION)
    op.drop_constraint(op.f("ck_suggestion_status"), "suggestion", type_="check")
    op.create_check_constraint(op.f("ck_suggestion_status"), "suggestion", OLD_STATUS)
    op.drop_constraint(
        op.f("fk_suggestion_filter_entry_id_filter_entry"), "suggestion", type_="foreignkey"
    )
    op.drop_constraint(
        op.f("fk_suggestion_revoked_by_id_app_user"), "suggestion", type_="foreignkey"
    )
    for column in ("filter_entry_id", "revocation_note", "revoked_at", "revoked_by_id"):
        op.drop_column("suggestion", column)

    op.drop_constraint(op.f("ck_example_disabled_by"), "example", type_="check")
    op.drop_constraint(op.f("fk_example_disabled_by_id_app_user"), "example", type_="foreignkey")
    op.drop_column("example", "disabled_by_id")
    op.drop_column("example", "disabled_at")
