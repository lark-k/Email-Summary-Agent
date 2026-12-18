"""Track independent requests, delivery retries and Agent receipts."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "8a1f572c930b"
down_revision: str | None = "b46a474d7678"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "license_task",
        sa.Column("request_key", sa.String(64), nullable=False, server_default="initial"),
    )
    op.add_column("license_task", sa.Column("agent_result", postgresql.JSONB(), nullable=True))
    op.add_column(
        "license_task", sa.Column("attempts", sa.Integer(), nullable=False, server_default="0")
    )
    op.add_column("license_task", sa.Column("retry_at", sa.DateTime(timezone=True)))
    op.drop_constraint("uq_license_task_thread_id_intent", "license_task", type_="unique")
    op.create_unique_constraint(
        "uq_license_task_thread_id_intent_request_key",
        "license_task",
        ["thread_id", "intent", "request_key"],
    )
    op.create_index("ix_license_task_due", "license_task", ["status", "retry_at"])


def downgrade() -> None:
    # Let PostgreSQL reject an incompatible downgrade instead of deleting task history.
    op.create_unique_constraint(
        "uq_license_task_thread_id_intent", "license_task", ["thread_id", "intent"]
    )
    op.drop_index("ix_license_task_due", table_name="license_task")
    op.drop_constraint(
        "uq_license_task_thread_id_intent_request_key", "license_task", type_="unique"
    )
    for field in ("retry_at", "attempts", "agent_result", "request_key"):
        op.drop_column("license_task", field)
