"""add immutable effective configuration snapshots

Revision ID: 7d5e4ea9f869
Revises: a0d0b7b5dad3
Create Date: 2026-11-13 08:46:13.382872
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "7d5e4ea9f869"
down_revision: str | Sequence[str] | None = "a0d0b7b5dad3"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


SNAPSHOT_FREEZE = """
CREATE FUNCTION config_snapshot_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    RAISE EXCEPTION '% snapshots cannot be changed', TG_TABLE_NAME
        USING ERRCODE = 'check_violation';
END
$$
"""

RESULT_HASH = """
CREATE FUNCTION processing_config_hash() RETURNS trigger LANGUAGE plpgsql AS $$
DECLARE expected text;
BEGIN
    IF NEW.effective_config_id IS NULL THEN
        IF NEW.effective_config_hash IS NOT NULL THEN
            RAISE EXCEPTION 'configuration hash requires a configuration id'
                USING ERRCODE = 'check_violation';
        END IF;
    ELSE
        SELECT content_hash INTO expected FROM effective_config
            WHERE id = NEW.effective_config_id;
        IF NEW.effective_config_hash IS DISTINCT FROM expected THEN
            RAISE EXCEPTION 'configuration id and hash do not match'
                USING ERRCODE = 'check_violation';
        END IF;
    END IF;
    RETURN NEW;
END
$$
"""

DIGEST_HASH_FREEZE = """
CREATE FUNCTION digest_config_hash_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
BEGIN
    IF OLD.status <> 'draft'
       AND NEW.effective_config_hash IS DISTINCT FROM OLD.effective_config_hash THEN
        RAISE EXCEPTION 'digest % is finalized and cannot change', OLD.id
            USING ERRCODE = 'check_violation';
    END IF;
    RETURN NEW;
END
$$
"""


def upgrade() -> None:
    op.create_table(
        "pipeline_version",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("content_hash", sa.String(length=64), nullable=False),
        sa.Column("snapshot", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_pipeline_version")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_pipeline_version_content_hash")),
    )
    op.create_table(
        "effective_config",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("pipeline_version_id", sa.BigInteger(), nullable=False),
        sa.Column("example_set_version_id", sa.BigInteger(), nullable=True),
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
            name=op.f("fk_effective_config_created_by_id_app_user"),
        ),
        sa.ForeignKeyConstraint(
            ["pipeline_version_id"],
            ["pipeline_version.id"],
            name=op.f("fk_effective_config_pipeline_version_id_pipeline_version"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_effective_config")),
        sa.UniqueConstraint("content_hash", name=op.f("uq_effective_config_content_hash")),
    )
    op.create_table(
        "config_state",
        sa.Column("id", sa.Integer(), nullable=False),
        sa.Column("active_id", sa.BigInteger(), nullable=False),
        sa.Column("candidate_id", sa.BigInteger(), nullable=True),
        sa.CheckConstraint("id = 1", name=op.f("ck_config_state_singleton")),
        sa.ForeignKeyConstraint(
            ["active_id"],
            ["effective_config.id"],
            name=op.f("fk_config_state_active_id_effective_config"),
        ),
        sa.ForeignKeyConstraint(
            ["candidate_id"],
            ["effective_config.id"],
            name=op.f("fk_config_state_candidate_id_effective_config"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_config_state")),
    )
    op.add_column(
        "classification", sa.Column("effective_config_hash", sa.String(length=64), nullable=True)
    )
    op.create_foreign_key(
        op.f("fk_classification_effective_config_id_effective_config"),
        "classification",
        "effective_config",
        ["effective_config_id"],
        ["id"],
    )
    op.add_column("digest", sa.Column("effective_config_hash", sa.String(length=64), nullable=True))
    op.create_foreign_key(
        op.f("fk_digest_effective_config_id_effective_config"),
        "digest",
        "effective_config",
        ["effective_config_id"],
        ["id"],
    )

    op.execute(SNAPSHOT_FREEZE)
    for table in ("pipeline_version", "effective_config"):
        op.execute(
            f"CREATE TRIGGER {table}_freeze BEFORE UPDATE OR DELETE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION config_snapshot_freeze()"
        )
    op.execute(RESULT_HASH)
    for table in ("classification", "digest"):
        op.execute(
            f"CREATE TRIGGER zz_{table}_config_hash BEFORE INSERT OR UPDATE ON {table}"
            " FOR EACH ROW EXECUTE FUNCTION processing_config_hash()"
        )
    op.execute(DIGEST_HASH_FREEZE)
    op.execute(
        "CREATE TRIGGER digest_config_hash_freeze BEFORE UPDATE ON digest"
        " FOR EACH ROW EXECUTE FUNCTION digest_config_hash_freeze()"
    )


def downgrade() -> None:
    op.execute("DROP TRIGGER digest_config_hash_freeze ON digest")
    op.execute("DROP FUNCTION digest_config_hash_freeze()")
    for table in ("classification", "digest"):
        op.execute(f"DROP TRIGGER zz_{table}_config_hash ON {table}")
    op.execute("DROP FUNCTION processing_config_hash()")
    for table in ("pipeline_version", "effective_config"):
        op.execute(f"DROP TRIGGER {table}_freeze ON {table}")
    op.execute("DROP FUNCTION config_snapshot_freeze()")
    # The old schema has no configuration table; keep results, not dangling ids.
    op.execute("UPDATE classification SET effective_config_id = NULL")
    op.execute("ALTER TABLE digest DISABLE TRIGGER digest_freeze")
    op.execute("UPDATE digest SET effective_config_id = NULL")
    op.execute("ALTER TABLE digest ENABLE TRIGGER digest_freeze")
    op.execute("UPDATE annotation SET effective_config_id = NULL")

    op.drop_constraint(
        op.f("fk_digest_effective_config_id_effective_config"), "digest", type_="foreignkey"
    )
    op.drop_column("digest", "effective_config_hash")
    op.drop_constraint(
        op.f("fk_classification_effective_config_id_effective_config"),
        "classification",
        type_="foreignkey",
    )
    op.drop_column("classification", "effective_config_hash")
    op.drop_table("config_state")
    op.drop_table("effective_config")
    op.drop_table("pipeline_version")
