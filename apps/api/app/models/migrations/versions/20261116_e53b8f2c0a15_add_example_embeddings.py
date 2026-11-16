"""add example embeddings

Revision ID: e53b8f2c0a15
Revises: c52a7e1b9d04
Create Date: 2026-11-16 15:10:00.000000
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op
from pgvector.sqlalchemy import Vector

revision: str = "e53b8f2c0a15"
down_revision: str | Sequence[str] | None = "c52a7e1b9d04"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    op.add_column("example", sa.Column("embedding", Vector(1536), nullable=True))
    op.add_column("example", sa.Column("embedding_model", sa.String(length=200), nullable=True))
    op.add_column("example", sa.Column("embedding_hash", sa.String(length=64), nullable=True))
    op.create_index(
        "ix_example_embedding",
        "example",
        ["embedding"],
        postgresql_using="hnsw",
        postgresql_ops={"embedding": "vector_cosine_ops"},
    )
    # Text stays immutable. The vector columns are filled later by the embedding job.
    op.execute(
        """
        CREATE OR REPLACE FUNCTION example_text_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.confirmation_id IS DISTINCT FROM OLD.confirmation_id
                OR NEW.thread_id IS DISTINCT FROM OLD.thread_id
                OR NEW.category IS DISTINCT FROM OLD.category
                OR NEW.subject IS DISTINCT FROM OLD.subject
                OR NEW.text IS DISTINCT FROM OLD.text
                OR NEW.reason IS DISTINCT FROM OLD.reason
                OR NEW.redaction_policy IS DISTINCT FROM OLD.redaction_policy
                OR NEW.content_hash IS DISTINCT FROM OLD.content_hash
                OR NEW.created_by_id IS DISTINCT FROM OLD.created_by_id
                OR NEW.created_at IS DISTINCT FROM OLD.created_at
            THEN
                RAISE EXCEPTION 'example text is immutable; create a new revision'
                    USING ERRCODE = '23514';
            END IF;
            RETURN NEW;
        END $$;
        """
    )


def downgrade() -> None:
    op.execute(
        """
        CREATE OR REPLACE FUNCTION example_text_freeze() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'example text is immutable; create a new revision'
                USING ERRCODE = '23514';
        END $$;
        """
    )
    op.drop_index("ix_example_embedding", table_name="example")
    op.drop_column("example", "embedding_hash")
    op.drop_column("example", "embedding_model")
    op.drop_column("example", "embedding")
