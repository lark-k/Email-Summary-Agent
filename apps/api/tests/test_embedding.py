import pytest
from fastapi.testclient import TestClient
from httpx2 import MockTransport, Response
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.embeddings import embed_configured_examples, embed_pending
from app.learning.retrieval import _query_text, retrieve_examples
from app.llm.embedding import (
    EMBEDDING_DIMENSIONS,
    EmbeddingError,
    FakeEmbedding,
    OpenAIEmbedding,
    create_embedding_client,
    embedding_settings,
    embedding_text_hash,
)
from app.models import Example, Message, Thread
from app.models.enums import UserRole
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import prepare
from tests.test_retrieval import QUERY, RENEWAL, RESET, candidate_config
from tests.test_threads import at, msg


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def test_fake_vectors_are_deterministic_and_fixed_width() -> None:
    client = FakeEmbedding("fake-v1")
    first, second = client.embed(["renew the quote", "renew the quote"])
    other = client.embed(["reset the password"])[0]

    assert len(first) == EMBEDDING_DIMENSIONS
    assert first == second
    assert first != other
    assert embedding_settings(Settings(_env_file=None)) is None
    assert create_embedding_client({"embedding": None}, Settings(_env_file=None)) is None


def test_openai_embedding_reads_vectors_and_rejects_the_wrong_width() -> None:
    def ok(request):  # noqa: ARG001
        return Response(
            200, json={"data": [{"index": 0, "embedding": [0.0] * EMBEDDING_DIMENSIONS}]}
        )

    client = OpenAIEmbedding(
        base_url="https://embed.example/v1",
        api_key="secret",
        model="text-embedding-3-small",
        transport=MockTransport(ok),
    )
    assert client.embed(["hello"])[0] == [0.0] * EMBEDDING_DIMENSIONS
    client.close()

    def short(request):  # noqa: ARG001
        return Response(200, json={"data": [{"index": 0, "embedding": [0.1]}]})

    bad = OpenAIEmbedding(
        base_url="https://embed.example/v1",
        api_key="secret",
        model="text-embedding-3-small",
        transport=MockTransport(short),
    )
    with pytest.raises(EmbeddingError):
        bad.embed(["hello"])
    bad.close()


def test_retrieval_switches_to_vectors_and_ignores_a_stale_model(
    admin: TestClient, db_session: Session
) -> None:
    renewal = new_annotation(admin, db_session, "renew-v", RENEWAL, value="quote_extend")
    confirm(admin, renewal, "example")
    reset = new_annotation(admin, db_session, "reset-v", RESET, value="tech_support_reset")
    confirm(admin, reset, "example")
    (query_id,) = prepare(
        db_session, msg("<query-v@x>", at(4, 9), subject="Renewal quote", body_text=QUERY)
    )
    config = candidate_config(db_session)
    fulltext = _search(db_session, query_id, config.snapshot, None)
    assert [item.method for item in fulltext] == ["fulltext"]

    client = FakeEmbedding("fake-v1")
    thread, messages = _mail(db_session, query_id)
    query_vector = client.embed([_query_text(thread.subject, messages)])[0]
    _store(db_session, renewal["thread_id"], query_vector, client.identity)
    _store(db_session, reset["thread_id"], [-value for value in query_vector], client.identity)
    snapshot = {**config.snapshot, "embedding": _spec()}

    vector = _search(db_session, query_id, snapshot, client)
    assert [(item.category, item.method) for item in vector] == [("quote_extend", "vector")]

    for thread_id in (renewal["thread_id"], reset["thread_id"]):
        stored = db_session.scalar(select(Example).where(Example.thread_id == thread_id))
        assert stored is not None
        stored.embedding_model = "fake:old"
    db_session.flush()
    again = _search(db_session, query_id, snapshot, client)
    assert [item.method for item in again] == ["fulltext"]

    assert embed_pending(db_session, client) == 2
    db_session.expire_all()
    refreshed = db_session.scalars(
        select(Example).where(Example.thread_id.in_([renewal["thread_id"], reset["thread_id"]]))
    ).all()
    assert {row.embedding_model for row in refreshed} == {client.identity}
    assert embed_configured_examples(db_session, Settings(_env_file=None)) == 0


def _spec() -> dict[str, object]:
    return {
        "provider": "fake",
        "model": "fake-v1",
        "dimensions": EMBEDDING_DIMENSIONS,
        "base_url": "https://embed.example/v1",
    }


def _store(session: Session, thread_id: int, vector: list[float], identity: str) -> None:
    example = session.scalar(select(Example).where(Example.thread_id == thread_id))
    assert example is not None
    example.embedding = vector
    example.embedding_model = identity
    example.embedding_hash = embedding_text_hash(example.subject, example.text)
    session.flush()


def _mail(session: Session, thread_id: int) -> tuple[Thread, list[Message]]:
    session.expire_all()
    thread = session.get_one(Thread, thread_id)
    messages = list(session.scalars(select(Message).where(Message.thread_id == thread_id)))
    return thread, messages


def _search(session: Session, thread_id: int, snapshot: dict, embedder: FakeEmbedding | None):
    thread, messages = _mail(session, thread_id)
    config = candidate_config(session)
    return retrieve_examples(
        session,
        thread=thread,
        messages=messages,
        version_id=config.example_set_version_id,  # type: ignore[arg-type]
        snapshot=snapshot,
        embedder=embedder,
    )
