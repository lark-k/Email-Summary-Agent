"""Fill missing or stale example vectors. Retrieval ignores a vector until this matches.

The active snapshot decides the model. A candidate model is not embedded, and an old
vector is left in place until this job replaces it, so nothing reads it in between.
"""

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.configs import active_config
from app.llm.embedding import (
    EmbeddingClient,
    create_embedding_client,
    embedding_document,
    embedding_text_hash,
)
from app.models import Example

logger = structlog.get_logger(__name__)


def embed_configured_examples(session: Session, settings: Settings, *, limit: int = 32) -> int:
    """Embed examples whose vector is missing or was built for another model or text."""
    current = active_config(session)
    if current is None:
        return 0
    client = create_embedding_client(current.snapshot, settings)
    if client is None:
        return 0
    try:
        count = embed_pending(session, client, limit=limit)
    finally:
        client.close()
    return count


def embed_pending(session: Session, client: EmbeddingClient, *, limit: int = 32) -> int:
    pending = _pending(session, client.identity, limit)
    if not pending:
        return 0
    vectors = client.embed([embedding_document(row.subject, row.text) for row in pending])
    for row, vector in zip(pending, vectors, strict=True):
        row.embedding = vector
        row.embedding_model = client.identity
        row.embedding_hash = embedding_text_hash(row.subject, row.text)
    session.flush()
    logger.info("examples_embedded", model=client.identity, count=len(pending))
    return len(pending)


def _pending(session: Session, identity: str, limit: int) -> list[Example]:
    rows = session.scalars(select(Example).order_by(Example.id))
    pending: list[Example] = []
    for row in rows:
        digest = embedding_text_hash(row.subject, row.text)
        stale = (
            row.embedding is None or row.embedding_model != identity or row.embedding_hash != digest
        )
        if not stale:
            continue
        pending.append(row)
        if len(pending) >= limit:
            break
    return pending
