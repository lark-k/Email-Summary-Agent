"""Add the annotator role and resumable per-person labeling assignments."""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "c29d4f1ab6e8"
down_revision: str | Sequence[str] | None = "04dc32a2eeca"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def _roles(condition: str) -> None:
    name = op.f("ck_app_user_user_role")
    op.drop_constraint(name, "app_user", type_="check")
    op.create_check_constraint(name, "app_user", condition)


def upgrade() -> None:
    _roles("role IN ('admin', 'viewer', 'annotator')")
    op.create_table(
        "annotation_assignment",
        sa.Column("id", sa.BigInteger(), primary_key=True),
        sa.Column("business_line", sa.String(16), nullable=False),
        sa.Column("batch", sa.String(100), nullable=False),
        sa.Column(
            "thread_id",
            sa.BigInteger(),
            sa.ForeignKey("thread.id", ondelete="CASCADE"),
            nullable=False,
        ),
        sa.Column("assignee_id", sa.Integer(), sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column("assigned_by_id", sa.Integer(), sa.ForeignKey("app_user.id"), nullable=False),
        sa.Column(
            "assigned_at", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False
        ),
        sa.Column("released_at", sa.DateTime(timezone=True)),
        sa.Column(
            "annotation_id", sa.BigInteger(), sa.ForeignKey("annotation.id", ondelete="SET NULL")
        ),
        sa.CheckConstraint("business_line IN ('platform', 'license')", name="business_line"),
        sa.CheckConstraint("btrim(batch) <> ''", name="batch"),
    )
    op.create_index("ix_annotation_assignment_thread_id", "annotation_assignment", ["thread_id"])
    op.create_index(
        "uq_annotation_assignment_active",
        "annotation_assignment",
        ["assignee_id", "business_line", "batch", "thread_id"],
        unique=True,
        postgresql_where=sa.text("released_at IS NULL"),
    )


def downgrade() -> None:
    # Never turn a restricted account into a general console user implicitly.
    if op.get_bind().scalar(sa.text("SELECT 1 FROM app_user WHERE role='annotator' LIMIT 1")):
        raise RuntimeError("Reassign annotator roles explicitly before downgrading")
    op.drop_table("annotation_assignment")
    _roles("role IN ('admin', 'viewer')")
