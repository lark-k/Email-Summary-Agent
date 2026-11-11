"""freeze finalized digests

Revision ID: 926aed8af87d
Revises: 771823e0fd0e
Create Date: 2026-11-11 17:17:34.710621
"""

from collections.abc import Sequence

from alembic import op

revision: str = "926aed8af87d"
down_revision: str | Sequence[str] | None = "771823e0fd0e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

# Only the status, send time and error may change once a digest left the draft state.
FREEZE_FUNCTION = """
CREATE FUNCTION digest_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'draft' AND (
        NEW.status = 'draft'
        OR NEW.recipient_rule_id IS DISTINCT FROM OLD.recipient_rule_id
        OR NEW.period IS DISTINCT FROM OLD.period
        OR NEW.period_start IS DISTINCT FROM OLD.period_start
        OR NEW.period_end IS DISTINCT FROM OLD.period_end
        OR NEW.revision IS DISTINCT FROM OLD.revision
        OR NEW.language IS DISTINCT FROM OLD.language
        OR NEW.rule_snapshot IS DISTINCT FROM OLD.rule_snapshot
        OR NEW.content IS DISTINCT FROM OLD.content
        OR NEW.subject IS DISTINCT FROM OLD.subject
        OR NEW.body_html IS DISTINCT FROM OLD.body_html
        OR NEW.body_text IS DISTINCT FROM OLD.body_text
        OR NEW.effective_config_id IS DISTINCT FROM OLD.effective_config_id
        OR NEW.finalized_at IS DISTINCT FROM OLD.finalized_at
    ) THEN
        RAISE EXCEPTION 'digest % is finalized and cannot change', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.create_check_constraint(
        op.f("ck_digest_finalized_is_complete"),
        "digest",
        "status = 'draft' OR (finalized_at IS NOT NULL AND rule_snapshot IS NOT NULL"
        " AND content IS NOT NULL AND subject IS NOT NULL AND body_html IS NOT NULL"
        " AND body_text IS NOT NULL)",
    )
    op.create_check_constraint(
        op.f("ck_digest_sent_has_time"), "digest", "status <> 'sent' OR sent_at IS NOT NULL"
    )
    op.create_check_constraint(
        op.f("ck_delivery_sent_has_time"), "delivery", "status <> 'sent' OR sent_at IS NOT NULL"
    )
    op.execute(FREEZE_FUNCTION)
    op.execute(
        "CREATE TRIGGER digest_freeze BEFORE UPDATE ON digest"
        " FOR EACH ROW EXECUTE FUNCTION digest_freeze()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER digest_freeze ON digest")
    op.execute("DROP FUNCTION digest_freeze()")
    op.drop_constraint(op.f("ck_delivery_sent_has_time"), "delivery", type_="check")
    op.drop_constraint(op.f("ck_digest_sent_has_time"), "digest", type_="check")
    op.drop_constraint(op.f("ck_digest_finalized_is_complete"), "digest", type_="check")
