"""Record training export batches and decisions without mail text."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "2f47a90f4bcc"
down_revision: str | Sequence[str] | None = "f96d9b5c437a"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "training_export",
        sa.Column("id", sa.BigInteger(), nullable=False),
        sa.Column("business_line", sa.String(length=16), nullable=False),
        sa.Column("data_version", sa.String(length=64), nullable=False),
        sa.Column("included", sa.Integer(), nullable=False),
        sa.Column("excluded", sa.Integer(), nullable=False),
        sa.Column("priority", sa.Integer(), nullable=False),
        sa.Column("created_by_id", sa.Integer(), nullable=False),
        sa.Column(
            "created_at",
            sa.DateTime(timezone=True),
            server_default=sa.text("now()"),
            nullable=False,
        ),
        sa.CheckConstraint(
            "business_line IN ('platform', 'license')", name=op.f("ck_training_export_line")
        ),
        sa.CheckConstraint(
            "included > 0 AND excluded >= 0 AND priority BETWEEN 0 AND included",
            name=op.f("ck_training_export_counts"),
        ),
        sa.ForeignKeyConstraint(
            ["created_by_id"],
            ["app_user.id"],
            name=op.f("fk_training_export_created_by_id_app_user"),
        ),
        sa.PrimaryKeyConstraint("id", name=op.f("pk_training_export")),
    )
    op.create_index(
        "ix_training_export_line_id", "training_export", ["business_line", "id"], unique=False
    )
    op.create_table(
        "training_export_item",
        sa.Column("batch_id", sa.BigInteger(), nullable=False),
        sa.Column("thread_id", sa.BigInteger(), nullable=False),
        sa.Column("annotation_id", sa.BigInteger(), nullable=False),
        sa.Column("confirmation_id", sa.BigInteger(), nullable=True),
        sa.Column("group_id", sa.BigInteger(), nullable=True),
        sa.Column("fold", sa.Integer(), nullable=True),
        sa.Column("dataset", sa.String(length=16), nullable=False),
        sa.Column("category", sa.String(length=64), nullable=False),
        sa.Column("subtype", sa.String(length=100), nullable=True),
        sa.Column("prediction_id", sa.BigInteger(), nullable=True),
        sa.Column("position", sa.Integer(), nullable=True),
        sa.Column("reason", sa.String(length=32), nullable=True),
        sa.CheckConstraint(
            "(position IS NULL AND reason IS NOT NULL) OR "
            "(position IS NOT NULL AND position > 0 AND reason IS NULL AND dataset = 'train' "
            "AND group_id IS NOT NULL AND confirmation_id IS NOT NULL)",
            name=op.f("ck_training_export_item_selection"),
        ),
        sa.ForeignKeyConstraint(
            ["batch_id"],
            ["training_export.id"],
            name=op.f("fk_training_export_item_batch_id_training_export"),
        ),
        sa.PrimaryKeyConstraint("batch_id", "thread_id", name=op.f("pk_training_export_item")),
        sa.UniqueConstraint(
            "batch_id", "position", name=op.f("uq_training_export_item_batch_id_position")
        ),
    )
    op.execute("""
        CREATE FUNCTION training_export_frozen() RETURNS trigger
        LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'training export is immutable' USING ERRCODE = '23514';
        END;
        $$
    """)
    for table in ("training_export", "training_export_item"):
        op.execute(f"""
            CREATE TRIGGER freeze_{table}
            BEFORE UPDATE OR DELETE OR TRUNCATE ON {table}
            FOR EACH STATEMENT EXECUTE FUNCTION training_export_frozen()
        """)


def downgrade() -> None:
    op.drop_table("training_export_item")
    op.drop_table("training_export")
    op.execute("DROP FUNCTION training_export_frozen()")
