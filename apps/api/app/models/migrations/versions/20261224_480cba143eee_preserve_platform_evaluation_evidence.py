"""Keep the first score distribution and routing inputs for offline comparison."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from sqlalchemy.dialects import postgresql

revision: str = "480cba143eee"
down_revision: str | Sequence[str] | None = "a67d7ee3e3c4"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column(
        "model_evaluation_item",
        sa.Column("platform_evidence", postgresql.JSONB(), nullable=True),
    )


def downgrade() -> None:
    op.drop_column("model_evaluation_item", "platform_evidence")
