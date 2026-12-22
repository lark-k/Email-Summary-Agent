"""freeze shared training and evaluation groups

Revision ID: ce0c6432f746
Revises: caf32346640e
Create Date: 2026-12-22 18:06:36.299702
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "ce0c6432f746"
down_revision: str | Sequence[str] | None = "caf32346640e"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _purposes(*, upgrade: bool) -> None:
    old, new = ("example", "eval_case"), ("train", "eval")
    if not upgrade:
        old, new = new, old
    op.drop_constraint(op.f("ck_annotation_confirmation_status"), "annotation", type_="check")
    op.drop_constraint(
        op.f("ck_annotation_confirmation_purpose"), "annotation_confirmation", type_="check"
    )
    for table in ("annotation", "annotation_confirmation"):
        op.execute(
            f"UPDATE {table} SET purpose = CASE purpose WHEN '{old[0]}' THEN '{new[0]}' "
            f"WHEN '{old[1]}' THEN '{new[1]}' END WHERE purpose IS NOT NULL"
        )
    valid = f"purpose IN ('{new[0]}', '{new[1]}')"
    op.create_check_constraint(
        op.f("ck_annotation_confirmation_purpose"), "annotation_confirmation", valid
    )
    op.create_check_constraint(
        op.f("ck_annotation_confirmation_status"),
        "annotation",
        "(confirmation_status = 'pending' AND purpose IS NULL) OR "
        f"(confirmation_status = 'confirmed' AND {valid} "
        "AND purpose IS NOT NULL AND status = 'active')",
    )


def _backfill() -> None:
    """Historical use on the evaluation side wins, even after withdrawal or expiry."""
    from app.learning.grouping_v1 import (
        body_fingerprint,
        clusters,
        lookup_keys,
        permanent_signature,
        signature_hash,
        template_signature,
    )

    db = op.get_bind()
    rows = {
        r.id: r
        for r in db.execute(
            sa.text("""
        SELECT c.id, c.annotation_id, a.thread_id, c.split_key, c.purpose, c.active, c.fingerprints
        FROM annotation_confirmation c JOIN annotation a ON a.id=c.annotation_id ORDER BY c.id
    """)
        )
    }
    if not rows:
        return
    # Attach context only when the original customer text still matches the saved hash.
    templates = {}
    for msg in db.execute(
        sa.text("""
        SELECT m.thread_id, m.from_address, coalesce(t.subject,m.subject) AS topic,
               coalesce(m.cleaned_body,m.body_text) AS body
        FROM message m JOIN thread t ON t.id = m.thread_id
        WHERE m.thread_id IN (SELECT a.thread_id FROM annotation a
            JOIN annotation_confirmation c ON c.annotation_id = a.id)
    """)
    ):
        token = template_signature(msg.from_address, msg.topic, msg.body or "")
        if token:
            templates[msg.thread_id, body_fingerprint(msg.body)["hash"]] = token
    samples = {}
    for row in rows.values():
        signature = permanent_signature(row.fingerprints)
        signature["templates"] = sorted(
            {
                token
                for b in signature["bodies"]
                if (token := templates.get((row.thread_id, b["hash"])))
            }
        )
        if "templates" not in row.fingerprints:
            db.execute(
                sa.text("""
                UPDATE annotation_confirmation SET fingerprints =
                    jsonb_set(fingerprints, '{templates}', to_jsonb(CAST(:templates AS text[])))
                WHERE id=:id"""),
                {"templates": signature["templates"], "id": row.id},
            )
        samples[row.id] = (row.thread_id, signature)
    index = sa.table(
        "dataset_fingerprint",
        sa.column("group_id"),
        sa.column("thread_id"),
        sa.column("input_hash"),
        sa.column("lookup_keys", postgresql.ARRAY(sa.Text())),
        sa.column("fingerprints", postgresql.JSONB()),
    )
    for members in clusters(samples):
        key = min(rows[i].split_key for i in members)
        purpose = "eval" if any(rows[i].purpose == "eval" for i in members) else "train"
        group_id = db.scalar(
            sa.text("""INSERT INTO dataset_group (split_key, purpose, fold)
                    VALUES (:key, :purpose, :fold) RETURNING id"""),
            {"key": key, "purpose": purpose, "fold": int(key, 16) % 5},
        )
        for i in members:
            row = rows[i]
            signature = samples[i][1]
            db.execute(
                postgresql.insert(index)
                .values(
                    group_id=group_id,
                    thread_id=row.thread_id,
                    input_hash=signature_hash(signature),
                    lookup_keys=lookup_keys(signature),
                    fingerprints=signature,
                )
                .on_conflict_do_nothing()
            )
            if row.purpose == purpose:
                db.execute(
                    sa.text("""UPDATE annotation_confirmation SET group_id=:gid,
                    split_key=:key WHERE id=:id"""),
                    {"gid": group_id, "key": key, "id": i},
                )
            elif row.active:
                # Retain the previous use in history. Never relabel training as evaluation.
                db.execute(
                    sa.text("""UPDATE annotation_confirmation SET active=false,
                    invalidated_at=now(), invalidated_reason='historical_eval_overlap'
                    WHERE id=:id"""),
                    {"id": i},
                )
                db.execute(
                    sa.text("""UPDATE annotation SET confirmation_status='pending',
                    purpose=NULL WHERE id=:id"""),
                    {"id": row.annotation_id},
                )


def _protect() -> None:
    op.execute("""
        CREATE FUNCTION protect_partition() RETURNS trigger LANGUAGE plpgsql AS $partition$
        BEGIN
            RAISE EXCEPTION 'dataset partition is permanent' USING ERRCODE='23514';
        END $partition$;
        CREATE TRIGGER dataset_group_frozen BEFORE UPDATE OR DELETE ON dataset_group
            FOR EACH ROW EXECUTE FUNCTION protect_partition();
        CREATE TRIGGER dataset_fingerprint_frozen BEFORE UPDATE OR DELETE ON dataset_fingerprint
            FOR EACH ROW EXECUTE FUNCTION protect_partition();
        CREATE TRIGGER confirmation_partition_frozen BEFORE UPDATE OF
            annotation_id, group_id, purpose, split_key, fingerprints ON annotation_confirmation
            FOR EACH ROW EXECUTE FUNCTION protect_partition();
        CREATE TRIGGER evaluation_labels_frozen BEFORE UPDATE OF
            business_line, license_label, subtype ON eval_case
            FOR EACH ROW EXECUTE FUNCTION protect_partition();
    """)
    op.execute("""
        CREATE FUNCTION check_partition() RETURNS trigger LANGUAGE plpgsql AS $partition$
        BEGIN
            IF TG_TABLE_NAME='dataset_fingerprint' THEN
                IF EXISTS (SELECT 1 FROM dataset_fingerprint f
                    WHERE f.thread_id=NEW.thread_id AND f.group_id<>NEW.group_id) THEN
                    RAISE EXCEPTION 'thread already assigned' USING ERRCODE='23514';
                END IF;
            ELSIF TG_TABLE_NAME='annotation' THEN
                IF NEW.purpose IS NOT NULL AND EXISTS (
                    SELECT 1 FROM dataset_fingerprint f JOIN dataset_group g ON g.id=f.group_id
                    WHERE f.thread_id=NEW.thread_id AND g.purpose<>NEW.purpose
                ) THEN
                    RAISE EXCEPTION 'thread purpose mismatch' USING ERRCODE='23514';
                END IF;
            ELSIF TG_TABLE_NAME='annotation_confirmation' THEN
                IF NOT EXISTS (SELECT 1 FROM annotation a JOIN dataset_fingerprint f
                    ON f.thread_id=a.thread_id WHERE a.id=NEW.annotation_id
                    AND f.group_id=NEW.group_id) THEN
                    RAISE EXCEPTION 'unassigned input' USING ERRCODE='23514';
                END IF;
            ELSIF NOT EXISTS (SELECT 1 FROM annotation_confirmation c
                WHERE c.id=NEW.confirmation_id AND c.purpose='eval') THEN
                RAISE EXCEPTION 'evaluation partition required' USING ERRCODE='23514';
            END IF;
            RETURN NEW;
        END $partition$;
        CREATE TRIGGER fingerprint_partition BEFORE INSERT ON dataset_fingerprint
            FOR EACH ROW EXECUTE FUNCTION check_partition();
        CREATE TRIGGER annotation_partition BEFORE INSERT OR UPDATE OF purpose ON annotation
            FOR EACH ROW EXECUTE FUNCTION check_partition();
        CREATE TRIGGER confirmation_partition BEFORE INSERT ON annotation_confirmation
            FOR EACH ROW EXECUTE FUNCTION check_partition();
        CREATE TRIGGER evaluation_partition BEFORE INSERT ON eval_case
            FOR EACH ROW EXECUTE FUNCTION check_partition();
    """)


def upgrade() -> None:
    op.create_table(
        "dataset_group",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("split_key", sa.String(length=64), nullable=False),
        sa.Column("purpose", sa.String(length=16), nullable=False),
        sa.Column("fold", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint("purpose IN ('train', 'eval')", name=op.f("ck_dataset_group_purpose")),
        sa.CheckConstraint("fold BETWEEN 0 AND 4", name=op.f("ck_dataset_group_fold")),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_group")),
        sa.UniqueConstraint(
            "id", "purpose", "split_key", name=op.f("uq_dataset_group_id_purpose_split_key")
        ),
        sa.UniqueConstraint("split_key", name=op.f("uq_dataset_group_split_key")),
    )
    op.create_table(
        "dataset_fingerprint",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("group_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("input_hash", sa.String(length=64), nullable=False),
        sa.Column("lookup_keys", postgresql.ARRAY(sa.Text()), nullable=False),
        sa.Column("fingerprints", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.ForeignKeyConstraint(
            ["group_id"],
            ["dataset_group.id"],
            name=op.f("fk_dataset_fingerprint_group_id_dataset_group"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_dataset_fingerprint")),
        sa.UniqueConstraint(
            "thread_id", "input_hash", name=op.f("uq_dataset_fingerprint_thread_id_input_hash")
        ),
    )
    op.create_index(
        op.f("ix_dataset_fingerprint_group_id"), "dataset_fingerprint", ["group_id"], unique=False
    )
    op.create_index(
        "ix_dataset_fingerprint_keys",
        "dataset_fingerprint",
        ["lookup_keys"],
        unique=False,
        postgresql_using="gin",
    )
    op.create_index(
        op.f("ix_dataset_fingerprint_thread_id"), "dataset_fingerprint", ["thread_id"], unique=False
    )
    op.add_column("annotation_confirmation", sa.Column("group_id", sa.BigInteger(), nullable=True))
    op.create_index(
        op.f("ix_annotation_confirmation_group_id"),
        "annotation_confirmation",
        ["group_id"],
        unique=False,
    )
    _purposes(upgrade=True)
    _backfill()
    op.create_check_constraint(
        op.f("ck_annotation_confirmation_assigned"),
        "annotation_confirmation",
        "NOT active OR group_id IS NOT NULL",
    )
    op.create_foreign_key(
        "fk_confirmation_dataset_partition",
        "annotation_confirmation",
        "dataset_group",
        ["group_id", "purpose", "split_key"],
        ["id", "purpose", "split_key"],
    )
    op.add_column(
        "eval_case",
        sa.Column("business_line", sa.String(length=16), server_default="platform", nullable=False),
    )
    op.add_column("eval_case", sa.Column("license_label", sa.String(length=32), nullable=True))
    op.add_column("eval_case", sa.Column("subtype", sa.String(length=100), nullable=True))
    op.alter_column("eval_case", "category", existing_type=sa.VARCHAR(length=64), nullable=True)
    op.create_check_constraint(
        op.f("ck_eval_case_labels"),
        "eval_case",
        "(business_line = 'platform' AND category IS NOT NULL AND "
        "(license_label IS NULL OR license_label = 'unclassified')) OR "
        "(business_line = 'license' AND category IS NULL AND license_label IS NOT NULL "
        "AND license_label IN ('activation','reset','trial','renew','unclassified'))",
    )
    _protect()


def downgrade() -> None:
    op.execute("DROP FUNCTION protect_partition() CASCADE")
    op.execute("DROP FUNCTION check_partition() CASCADE")
    op.drop_constraint(op.f("ck_eval_case_labels"), "eval_case", type_="check")
    op.drop_constraint(
        op.f("ck_annotation_confirmation_assigned"), "annotation_confirmation", type_="check"
    )
    # Older versions score platform categories only. Do not score a placeholder.
    op.execute("ALTER TABLE eval_case DISABLE TRIGGER eval_case_freeze")
    op.execute(
        "UPDATE eval_case SET category='unclassified', disabled_at=coalesce(disabled_at,now()) "
        "WHERE category IS NULL"
    )
    op.execute("ALTER TABLE eval_case ENABLE TRIGGER eval_case_freeze")
    op.execute("""UPDATE annotation_confirmation c SET active=false,invalidated_at=now(),
        invalidated_reason='schema_downgrade' FROM annotation a
        WHERE a.id=c.annotation_id AND a.field='business_label' AND c.active""")
    op.execute("""UPDATE annotation SET purpose=NULL, confirmation_status='pending'
        WHERE field='business_label' AND purpose IS NOT NULL""")
    op.alter_column("eval_case", "category", existing_type=sa.VARCHAR(length=64), nullable=False)
    op.drop_column("eval_case", "subtype")
    op.drop_column("eval_case", "license_label")
    op.drop_column("eval_case", "business_line")
    op.drop_constraint(
        "fk_confirmation_dataset_partition", "annotation_confirmation", type_="foreignkey"
    )
    op.drop_index(op.f("ix_annotation_confirmation_group_id"), table_name="annotation_confirmation")
    op.drop_column("annotation_confirmation", "group_id")
    _purposes(upgrade=False)
    op.drop_index(op.f("ix_dataset_fingerprint_thread_id"), table_name="dataset_fingerprint")
    op.drop_index(
        "ix_dataset_fingerprint_keys", table_name="dataset_fingerprint", postgresql_using="gin"
    )
    op.drop_index(op.f("ix_dataset_fingerprint_group_id"), table_name="dataset_fingerprint")
    op.drop_table("dataset_fingerprint")
    op.drop_table("dataset_group")
