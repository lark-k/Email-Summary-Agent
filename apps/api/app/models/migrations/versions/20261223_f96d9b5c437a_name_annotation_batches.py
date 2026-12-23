"""Give annotation batches stable names and remove routing from individual tasks."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f96d9b5c437a"
down_revision: str | Sequence[str] | None = "c29d4f1ab6e8"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

TASK = "annotation_assignment"
BATCH = "annotation_batch"
ACTIVE = "uq_annotation_assignment_active"


def upgrade() -> None:
    batches = op.create_table(
        BATCH,
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("name", sa.String(100), nullable=False, unique=True),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("btrim(name) <> ''", name="name"),
    )
    op.add_column(TASK, sa.Column("batch_id", sa.BigInteger()))
    connection = op.get_bind()
    # An old batch was identified by both its name and its route. Preserve both
    # passes when different routes used the same name, including released tasks.
    groups = connection.execute(
        sa.text(
            "SELECT batch, business_line, min(assigned_at) FROM annotation_assignment "
            "GROUP BY batch, business_line ORDER BY min(id)"
        )
    ).all()
    reserved = {name for name, _, _ in groups}
    used = set()
    for original, route, created_at in groups:
        name = original
        number = 1
        while name in used or (name != original and name in reserved):
            number += 1
            suffix = f" ({number})"
            name = original[: 100 - len(suffix)] + suffix
        used.add(name)
        batch_id = connection.execute(
            batches.insert().values(name=name, created_at=created_at).returning(batches.c.id)
        ).scalar_one()
        connection.execute(
            sa.text(
                "UPDATE annotation_assignment SET batch_id=:id "
                "WHERE batch=:name AND business_line=:line"
            ),
            {"id": batch_id, "name": original, "line": route},
        )

    op.alter_column(TASK, "batch_id", nullable=False)
    op.create_foreign_key(None, TASK, BATCH, ["batch_id"], ["id"])
    op.create_index("ix_annotation_assignment_batch_id", TASK, ["batch_id"])
    op.drop_index(ACTIVE, table_name=TASK)
    op.drop_column(TASK, "business_line")
    op.drop_column(TASK, "batch")
    op.create_index(
        ACTIVE,
        TASK,
        ["assignee_id", "batch_id", "thread_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def downgrade() -> None:
    op.add_column(TASK, sa.Column("batch", sa.String(100)))
    op.add_column(TASK, sa.Column("business_line", sa.String(16)))
    # The earlier schema requires a route even for unresolved work. Restore
    # the old default for those rows without creating or changing any votes.
    op.execute("""
        UPDATE annotation_assignment AS task
        SET batch = b.name, business_line = CASE WHEN EXISTS (
            SELECT 1 FROM annotation_decision d JOIN annotation a ON a.id = d.annotation_id
            WHERE d.thread_id = task.thread_id AND d.field = 'business_label'
            AND d.message_id IS NULL AND a.is_license
        ) THEN 'license' ELSE 'platform' END
        FROM annotation_batch b WHERE b.id = task.batch_id
    """)
    op.alter_column(TASK, "batch", nullable=False)
    op.alter_column(TASK, "business_line", nullable=False)
    op.create_check_constraint("business_line", TASK, "business_line IN ('platform','license')")
    op.create_check_constraint("batch", TASK, "btrim(batch) <> ''")
    op.drop_index(ACTIVE, table_name=TASK)
    op.drop_column(TASK, "batch_id")
    op.drop_table(BATCH)
    op.create_index(
        ACTIVE,
        TASK,
        ["assignee_id", "business_line", "batch", "thread_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )
