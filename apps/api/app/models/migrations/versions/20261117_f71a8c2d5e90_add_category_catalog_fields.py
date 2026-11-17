"""add bilingual category names and archive state

Revision ID: f71a8c2d5e90
Revises: e63c1a9b4d82
Create Date: 2026-11-17 16:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "f71a8c2d5e90"
down_revision: str | Sequence[str] | None = "e63c1a9b4d82"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

NAMES_ZH = {
    "tech_support_others_desktop": "技术支持（其他-桌面）",
    "tech_support_others_enterprise": "技术支持（其他-企业）",
    "tech_support_reset": "技术支持（重置）",
    "tech_support_activation": "技术支持（激活）",
    "tech_support_others_app": "技术支持（其他-应用）",
    "invoice_extend": "发票（续费）",
    "invoice_new": "发票（新购）",
    "inquiry": "咨询",
    "free_trial_new": "免费试用（新）",
    "quote_extend": "报价（续费）",
    "quote_new": "报价（新）",
    "demo": "演示",
    "unclassified": "未归类",
}


def upgrade() -> None:
    op.add_column(
        "category",
        sa.Column("name_zh", sa.Text(), server_default="", nullable=False),
    )
    op.add_column("category", sa.Column("archived_at", sa.DateTime(timezone=True), nullable=True))
    op.create_check_constraint(
        op.f("ck_category_unclassified_open"),
        "category",
        "code <> 'unclassified' OR archived_at IS NULL",
    )
    category = sa.table("category", sa.column("code", sa.String()), sa.column("name_zh", sa.Text()))
    for code, name_zh in NAMES_ZH.items():
        op.execute(category.update().where(category.c.code == code).values(name_zh=name_zh))


def downgrade() -> None:
    op.drop_constraint(op.f("ck_category_unclassified_open"), "category", type_="check")
    op.drop_column("category", "archived_at")
    op.drop_column("category", "name_zh")
