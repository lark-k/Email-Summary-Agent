"""add example full-text search

Revision ID: c52a7e1b9d04
Revises: 150714e9141b
Create Date: 2026-11-16 14:30:00.000000
"""

from collections.abc import Sequence

from alembic import op

revision: str = "c52a7e1b9d04"
down_revision: str | Sequence[str] | None = "150714e9141b"
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None


def upgrade() -> None:
    # One tokenizer for documents and queries. Latin words stay whole; each pair of
    # consecutive CJK characters becomes a token, so Chinese matches without a parser.
    op.execute(
        """
        CREATE FUNCTION example_search_text(src text) RETURNS text
        LANGUAGE plpgsql IMMUTABLE STRICT PARALLEL SAFE AS $$
        DECLARE
            lowered text := lower(normalize(src, NFKC));
            n int := char_length(lowered);
            i int := 1;
            ch text;
            cjk text := '';
            lat text := '';
            tokens text[] := ARRAY[]::text[];
            j int;
            run_len int;
        BEGIN
            WHILE i <= n LOOP
                ch := substr(lowered, i, 1);
                IF ch ~ '[一-鿿]' THEN
                    IF char_length(lat) >= 2 THEN
                        tokens := tokens || lat;
                    END IF;
                    lat := '';
                    cjk := cjk || ch;
                ELSIF ch ~ '[0-9a-z]' THEN
                    run_len := char_length(cjk);
                    IF run_len = 1 THEN
                        tokens := tokens || cjk;
                    ELSIF run_len > 1 THEN
                        FOR j IN 1..run_len - 1 LOOP
                            tokens := tokens || substr(cjk, j, 2);
                        END LOOP;
                    END IF;
                    cjk := '';
                    lat := lat || ch;
                ELSE
                    IF char_length(lat) >= 2 THEN
                        tokens := tokens || lat;
                    END IF;
                    lat := '';
                    run_len := char_length(cjk);
                    IF run_len = 1 THEN
                        tokens := tokens || cjk;
                    ELSIF run_len > 1 THEN
                        FOR j IN 1..run_len - 1 LOOP
                            tokens := tokens || substr(cjk, j, 2);
                        END LOOP;
                    END IF;
                    cjk := '';
                END IF;
                i := i + 1;
            END LOOP;
            IF char_length(lat) >= 2 THEN
                tokens := tokens || lat;
            END IF;
            run_len := char_length(cjk);
            IF run_len = 1 THEN
                tokens := tokens || cjk;
            ELSIF run_len > 1 THEN
                FOR j IN 1..run_len - 1 LOOP
                    tokens := tokens || substr(cjk, j, 2);
                END LOOP;
            END IF;
            RETURN array_to_string(tokens, ' ');
        END;
        $$
        """
    )
    op.execute(
        """
        CREATE INDEX ix_example_fulltext ON example USING gin (
            to_tsvector(
                'simple',
                example_search_text(coalesce(subject, '') || ' ' || text)
            )
        )
        """
    )


def downgrade() -> None:
    op.execute("DROP INDEX ix_example_fulltext")
    op.execute("DROP FUNCTION example_search_text(text)")
