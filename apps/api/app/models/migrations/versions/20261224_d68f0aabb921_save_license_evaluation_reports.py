"""Store a separate License report without updating historical platform scores."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "d68f0aabb921"
down_revision: str | Sequence[str] | None = "480cba143eee"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.create_table(
        "eval_license_report",
        sa.Column("eval_run_id", sa.BigInteger(), primary_key=True, autoincrement=False),
        sa.Column("dataset_version", sa.String(length=64), nullable=False),
        sa.Column("shared_count", sa.Integer(), nullable=False),
        sa.Column("confusion", postgresql.JSONB(), nullable=False),
        sa.Column("supplemented", sa.Boolean(), nullable=False),
        sa.Column(
            "created_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.CheckConstraint("shared_count >= 0", name="shared_count"),
        sa.ForeignKeyConstraint(["eval_run_id"], ["eval_run.id"], ondelete="CASCADE"),
    )


def downgrade() -> None:
    op.drop_table("eval_license_report")
