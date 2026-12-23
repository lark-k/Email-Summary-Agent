"""Register classifier bundles and checkpoint model evaluations."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "a67d7ee3e3c4"
down_revision: str | Sequence[str] | None = "2f47a90f4bcc"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "model_bundle",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("business_line", sa.String(length=16), nullable=False),
        sa.Column("sha256", sa.String(length=64), nullable=False),
        sa.Column("size_bytes", sa.Integer(), nullable=False),
        sa.Column("schema_version", sa.Integer(), nullable=False),
        sa.Column("settings_hash", sa.String(length=64), nullable=False),
        sa.Column("training_export_id", sa.BigInteger(), nullable=False),
        sa.Column("training_verified", sa.Boolean(), nullable=False),
        sa.Column("trained_at", sa.DateTime(timezone=True), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "business_line IN ('platform', 'license')", name=op.f("ck_model_bundle_line")
        ),
        sa.CheckConstraint(
            "sha256 ~ '^[a-f0-9]{64}$' AND size_bytes > 0", name=op.f("ck_model_bundle_file")
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"], ["app_user.id"], name=op.f("fk_model_bundle_created_by_id_app_user")
        ),
        sa.ForeignKeyConstraint(
            ["training_export_id"],
            ["training_export.id"],
            name=op.f("fk_model_bundle_training_export_id_training_export"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_bundle")),
        sa.UniqueConstraint("sha256", name=op.f("uq_model_bundle_sha256")),
    )
    op.create_index(
        "ix_model_bundle_line_id", "model_bundle", ["business_line", "id"], unique=False
    )
    op.create_table(
        "model_evaluation",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("bundle_id", sa.BigInteger(), nullable=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("scoring_config", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("batch_size", sa.Integer(), nullable=False),
        sa.Column("concurrency", sa.Integer(), nullable=False),
        sa.Column("total", sa.Integer(), nullable=False),
        sa.Column("eligible", sa.Integer(), nullable=False),
        sa.Column("exclusions", postgresql.JSONB(astext_type=sa.Text()), nullable=False),
        sa.Column("completed", sa.Integer(), nullable=False),
        sa.Column("current_batch", sa.Integer(), nullable=False),
        sa.Column("status", sa.String(length=16), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("reason", sa.String(length=64), nullable=True),
        sa.Column(
            "report", postgresql.JSONB(none_as_null=True, astext_type=sa.Text()), nullable=True
        ),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.Column("finished_at", sa.DateTime(timezone=True), nullable=True),
        sa.CheckConstraint(
            "(status = 'completed' AND completed = eligible AND report IS NOT NULL) OR "
            "(status <> 'completed' AND report IS NULL)",
            name=op.f("ck_model_evaluation_publication"),
        ),
        sa.CheckConstraint(
            "status IN ('running', 'failed', 'interrupted', 'cancelled', 'completed')",
            name=op.f("ck_model_evaluation_status"),
        ),
        sa.CheckConstraint(
            "batch_size BETWEEN 1 AND 1000 AND concurrency BETWEEN 1 AND 32 AND attempt > 0",
            name=op.f("ck_model_evaluation_limits"),
        ),
        sa.CheckConstraint(
            "total >= eligible AND eligible > 0 AND completed BETWEEN 0 AND eligible",
            name=op.f("ck_model_evaluation_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["bundle_id"],
            ["model_bundle.id"],
            name=op.f("fk_model_evaluation_bundle_id_model_bundle"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_model_evaluation_created_by_id_app_user"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_model_evaluation")),
    )
    op.create_index(
        op.f("ix_model_evaluation_bundle_id"), "model_evaluation", ["bundle_id"], unique=False
    )
    op.create_index(
        "uq_model_evaluation_running",
        "model_evaluation",
        ["bundle_id", "dataset_version"],
        unique=True,
        postgresql_where=sa.text("status = 'running'"),
    )
    op.create_table(
        "model_evaluation_item",
        sa.Column("evaluation_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=False),
        sa.Column("eval_case_id", sa.BigInteger(), nullable=True),
        sa.Column("input_hash", sa.String(length=64), nullable=True),
        sa.Column("expected", sa.String(length=64), nullable=False),
        sa.Column("exclusion", sa.String(length=32), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("batch_number", sa.Integer(), nullable=True),
        sa.Column("prediction_id", sa.BigInteger(), nullable=True),
        sa.Column("first_category", sa.String(length=64), nullable=True),
        sa.Column("first_automatic", sa.Boolean(), nullable=True),
        sa.Column("updates", sa.Integer(), nullable=True),
        sa.Column("failure", sa.String(length=64), nullable=True),
        sa.CheckConstraint(
            "(position IS NULL AND exclusion IS NOT NULL AND batch_number IS NULL "
            "AND prediction_id IS NULL) OR (position IS NOT NULL AND position > 0 "
            "AND batch_number IS NOT NULL AND batch_number > 0 AND exclusion IS NULL "
            "AND eval_case_id IS NOT NULL AND input_hash IS NOT NULL)",
            name=op.f("ck_model_evaluation_item_selection"),
        ),
        sa.ForeignKeyConstraint(
            ["evaluation_id"],
            ["model_evaluation.id"],
            name=op.f("fk_model_evaluation_item_evaluation_id_model_evaluation"),
        ),
        sa.ForeignKeyConstraint(
            ["prediction_id"],
            ["model_prediction.id"],
            name=op.f("fk_model_evaluation_item_prediction_id_model_prediction"),
        ),
        sa.PrimaryKeyConstraint(
            "evaluation_id", "thread_id", name=op.f("pk_model_evaluation_item")
        ),
        sa.UniqueConstraint(
            "evaluation_id",
            "position",
            name=op.f("uq_model_evaluation_item_evaluation_id_position"),
        ),
        sa.UniqueConstraint("prediction_id", name=op.f("uq_model_evaluation_item_prediction_id")),
    )
    op.create_index(
        "ix_model_evaluation_item_pending",
        "model_evaluation_item",
        ["evaluation_id", "position"],
        unique=False,
        postgresql_where=sa.text("prediction_id IS NULL AND position IS NOT NULL"),
    )
    op.execute("""
        CREATE FUNCTION model_evaluation_frozen() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'immutable model evaluation data' USING ERRCODE = '23514';
        END;
        $$
    """)
    # A retry can only update progress. It cannot substitute a model, a target,
    # a batch boundary or a previously successful prediction.
    for table, fields in (
        ("model_bundle", ""),
        (
            "model_evaluation",
            " OF bundle_id, dataset_version, scoring_config, batch_size, "
            "concurrency, total, eligible, exclusions, created_by_id, created_at",
        ),
        (
            "model_evaluation_item",
            " OF evaluation_id, thread_id, confirmation_id, eval_case_id, "
            "input_hash, expected, exclusion, position, batch_number",
        ),
    ):
        op.execute(f"""
            CREATE TRIGGER freeze_{table}
            BEFORE UPDATE{fields} OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION model_evaluation_frozen()
        """)
    for table, condition in (
        ("model_evaluation", "OLD.status = 'completed'"),
        ("model_evaluation_item", "OLD.prediction_id IS NOT NULL"),
    ):
        op.execute(f"""
            CREATE TRIGGER freeze_completed_{table}
            BEFORE UPDATE ON {table}
            FOR EACH ROW WHEN ({condition}) EXECUTE FUNCTION model_evaluation_frozen()
        """)


def downgrade() -> None:
    op.drop_index(
        "ix_model_evaluation_item_pending",
        table_name="model_evaluation_item",
        postgresql_where=sa.text("prediction_id IS NULL AND position IS NOT NULL"),
    )
    op.drop_table("model_evaluation_item")
    op.drop_index(
        "uq_model_evaluation_running",
        table_name="model_evaluation",
        postgresql_where=sa.text("status = 'running'"),
    )
    op.drop_index(op.f("ix_model_evaluation_bundle_id"), table_name="model_evaluation")
    op.drop_table("model_evaluation")
    op.drop_index("ix_model_bundle_line_id", table_name="model_bundle")
    op.drop_table("model_bundle")
    op.execute("DROP FUNCTION model_evaluation_frozen()")
