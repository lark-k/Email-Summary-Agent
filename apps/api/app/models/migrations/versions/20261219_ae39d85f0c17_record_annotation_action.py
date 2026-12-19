"""Distinguish category approvals from corrections in annotation history."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "ae39d85f0c17"
down_revision: str | None = "8a1f572c930b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # Existing annotations were submitted through the correction workflow.
    op.add_column(
        "annotation", sa.Column("action", sa.String(16), nullable=False, server_default="correct")
    )
    op.create_check_constraint(
        op.f("ck_annotation_action"),
        "annotation",
        "action = 'correct' OR (action = 'accept' AND field = 'category' "
        "AND old_value = new_value)",
    )


def downgrade() -> None:
    op.drop_constraint(op.f("ck_annotation_action"), "annotation", type_="check")
    op.drop_column("annotation", "action")
