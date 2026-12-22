import pytest
from fastapi.testclient import TestClient
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.learning.grouping_v1 import lookup_keys, permanent_signature, signature_hash
from app.learning.isolation import body_fingerprint
from app.learning.retrieval import (
    METHOD,
    RetrievalPolicy,
    ScoredExample,
    choose_examples,
    retrieve_examples,
)
from app.llm import ClassificationRequest, FakeLLM, build_messages, load_prompt_rules
from app.models import (
    AnnotationConfirmation,
    ConfigState,
    DatasetFingerprint,
    EffectiveConfig,
    Example,
    Message,
    Thread,
)
from app.models.enums import UserRole
from app.pipeline.classify import ClassificationPolicy, classify_threads
from tests.api_utils import sign_in
from tests.test_annotation_confirmations import confirm, new_annotation
from tests.test_classify import classification, prepare
from tests.test_threads import at, msg

EMPTY = {"message_ids": [], "gmail_threads": [], "message_keys": [], "bodies": []}
RENEWAL = (
    "Please renew our existing subscription and send a renewal quote for fifty seats "
    "before the current license expires next month. seatmarker"
)
RESET = (
    "The password reset link expired and the account is locked on the new laptop. "
    "Please reset the password so the user can sign in."
)
QUERY = (
    "Could you renew the existing subscription? We need a renewal quote for fifty seats "
    "before the license expires."
)


def hit(**overrides: object) -> ScoredExample:
    values: dict[str, object] = {
        "example_id": 1,
        "thread_id": 10,
        "category": "quote_extend",
        "category_name": "Quote( Extend)",
        "subject": "Renewal",
        "text": "Please renew the existing subscription and send a renewal quote.",
        "note": None,
        "score": 0.5,
        "fingerprints": dict(EMPTY),
        "domains": frozenset(),
    }
    values.update(overrides)
    return ScoredExample(**values)  # type: ignore[arg-type]


def chosen(hits: list[ScoredExample], **overrides: object) -> list[ScoredExample]:
    policy = overrides.pop("policy", RetrievalPolicy())
    return choose_examples(
        hits,
        query_fingerprints=overrides.pop("query", dict(EMPTY)),  # type: ignore[arg-type]
        held_out=overrides.pop("held_out", ()),  # type: ignore[arg-type]
        distinctions=overrides.pop("distinctions", ()),  # type: ignore[arg-type]
        query_domains=overrides.pop("query_domains", frozenset()),  # type: ignore[arg-type]
        policy=policy,  # type: ignore[arg-type]
    )


@pytest.fixture
def admin(api: TestClient, db_session: Session) -> TestClient:
    sign_in(api, db_session, UserRole.ADMIN)
    return api


def candidate_config(session: Session) -> EffectiveConfig:
    session.expire_all()
    state = session.get_one(ConfigState, 1)
    assert state.candidate_id is not None
    return session.get_one(EffectiveConfig, state.candidate_id)


class RecordingFake(FakeLLM):
    def __init__(self) -> None:
        self.requests: list[ClassificationRequest] = []

    def classify(self, request: ClassificationRequest, *, errors: tuple[str, ...] = ()) -> object:
        self.requests.append(request)
        return super().classify(request, errors=errors)


class TestSelection:
    def test_missing_snapshot_uses_the_default_limits(self) -> None:
        assert RetrievalPolicy.from_snapshot(None) == RetrievalPolicy()
        assert RetrievalPolicy.from_snapshot({"retrieval": {"limit": 4, "pool": 1}}).pool == 4

    def test_score_floor_and_domain_bonus(self) -> None:
        same_domain = frozenset({"buyer.example"})
        weak = hit(example_id=1, score=0.04, domains=same_domain)
        strong = hit(example_id=2, score=0.8, category="inquiry", domains=frozenset())
        close = hit(
            example_id=3,
            score=0.49,
            category="inquiry",
            text="A general question about the security policy.",
            domains=same_domain,
        )
        other = hit(
            example_id=4,
            score=0.50,
            text="A first quote for twenty new desktop licenses.",
            domains=frozenset(),
        )

        assert [item.example_id for item in chosen([weak, strong], query_domains=same_domain)] == [
            2
        ]
        assert [item.example_id for item in chosen([other, close], query_domains=same_domain)] == [
            3,
            4,
        ]

    def test_prefers_confused_categories_and_caps_each_one(self) -> None:
        extend = hit(example_id=1, score=0.90, category="quote_extend")
        inquiry = hit(example_id=2, score=0.70, category="inquiry", text="general question")
        new = hit(example_id=3, score=0.60, category="quote_new", text="first purchase quote")
        extra = [
            hit(example_id=10 + i, score=0.9 - i / 100, text=f"distinct renewal note {i}")
            for i in range(3)
        ]

        preferred = chosen(
            [inquiry, new, extend],
            distinctions=(("quote_new", "quote_extend"),),
            policy=RetrievalPolicy(limit=2),
        )
        assert [item.category for item in preferred] == ["quote_extend", "quote_new"]

        capped = chosen(extra, policy=RetrievalPolicy(limit=5, per_category=2))
        assert [item.example_id for item in capped] == [10, 11]

    def test_near_duplicates_identity_and_held_out_cases_are_dropped(self) -> None:
        shared = "Please renew the existing license for fifty seats. " * 3
        higher = hit(example_id=1, score=0.9, text=shared)
        copy = hit(example_id=2, score=0.8, text=shared, category="quote_new")
        assert [item.example_id for item in chosen([copy, higher])] == [1]

        same_message = hit(fingerprints={**EMPTY, "message_ids": ["<same@x>"]})
        assert chosen([same_message], query={**EMPTY, "message_ids": ["<same@x>"]}) == []

        fingerprint = body_fingerprint(shared)
        assert fingerprint is not None
        held = hit(example_id=5, score=0.95, fingerprints={**EMPTY, "bodies": [fingerprint]})
        assert chosen([held], held_out=[{**EMPTY, "bodies": [fingerprint]}]) == []


def test_search_text_splits_words_and_cjk_pairs(db_session: Session) -> None:
    words = db_session.scalar(select(func.example_search_text("Please renew the quote!")))
    pairs = db_session.scalar(select(func.example_search_text("请续费报价")))

    assert words == "please renew the quote"
    assert pairs == "请续 续费 费报 报价"


def test_similar_mail_outranks_an_unrelated_example(admin: TestClient, db_session: Session) -> None:
    renewal = new_annotation(admin, db_session, "renew", RENEWAL, value="quote_extend")
    confirm(admin, renewal, "train")
    reset = new_annotation(admin, db_session, "reset", RESET, value="tech_support_reset")
    confirm(admin, reset, "train")
    (query_id,) = prepare(
        db_session, msg("<query@x>", at(4, 9), subject="Renewal quote", body_text=QUERY)
    )

    found = _retrieve(db_session, query_id)

    assert [item.category for item in found] == ["quote_extend"]
    assert found[0].category_name == "Quote( Extend)"
    assert found[0].score >= RetrievalPolicy().min_score


def test_current_thread_and_held_out_inputs_are_not_retrieved(
    admin: TestClient, db_session: Session
) -> None:
    renewal = new_annotation(admin, db_session, "renew2", RENEWAL, value="quote_extend")
    confirm(admin, renewal, "train")
    example = db_session.scalar(select(Example).where(Example.thread_id == renewal["thread_id"]))
    assert example is not None
    assert _retrieve(db_session, renewal["thread_id"]) == []

    held = new_annotation(
        admin, db_session, "held", "Where is the parking office?", value="inquiry"
    )
    confirm(admin, held, "eval")
    row = db_session.scalar(
        select(AnnotationConfirmation).where(
            AnnotationConfirmation.annotation_id == held["id"], AnnotationConfirmation.active
        )
    )
    source = db_session.get_one(AnnotationConfirmation, example.confirmation_id)
    assert row is not None
    # A prior evaluation input survives even after its original confirmation is withdrawn.
    signature = permanent_signature(source.fingerprints)
    db_session.add(
        DatasetFingerprint(
            group_id=row.group_id,
            thread_id=held["thread_id"],
            input_hash=signature_hash(signature),
            lookup_keys=lookup_keys(signature),
            fingerprints=signature,
        )
    )
    db_session.flush()
    assert admin.post(f"/api/annotations/{held['id']}/unconfirm").is_success

    (query_id,) = prepare(
        db_session, msg("<query2@x>", at(4, 10), subject="Renewal quote", body_text=QUERY)
    )
    assert _retrieve(db_session, query_id) == []


def test_classification_records_the_examples_and_keeps_them_out_of_the_instructions(
    admin: TestClient, db_session: Session
) -> None:
    renewal = new_annotation(admin, db_session, "renew3", RENEWAL, value="quote_extend")
    confirm(admin, renewal, "train")
    (query_id,) = prepare(
        db_session, msg("<query3@x>", at(4, 11), subject="Renewal quote", body_text=QUERY)
    )
    config = candidate_config(db_session)
    client = RecordingFake()

    classify_threads(
        db_session, [query_id], client=client, policy=ClassificationPolicy(), effective=config
    )

    row = classification(db_session, query_id)
    assert row.examples_used == [
        {
            "example_id": row.examples_used[0]["example_id"],
            "example_set_version_id": config.example_set_version_id,
            "method": METHOD,
            "score": row.examples_used[0]["score"],
            "category": "quote_extend",
            "category_name": "Quote( Extend)",
            "subject": "Quote request",
        }
    ]
    assert row.examples_used[0]["score"] >= RetrievalPolicy().min_score
    system, user = build_messages(client.requests[0], load_prompt_rules())
    assert "## Retrieved examples" in system["content"]
    assert "seatmarker" not in system["content"]
    assert "<retrieved_examples>" in user["content"]
    assert "seatmarker" in user["content"]

    active = db_session.get_one(EffectiveConfig, db_session.get_one(ConfigState, 1).active_id)
    assert active.example_set_version_id is None
    (plain_id,) = prepare(
        db_session, msg("<plain@x>", at(4, 12), subject="Renewal quote", body_text=QUERY)
    )
    classify_threads(
        db_session,
        [plain_id],
        client=RecordingFake(),
        policy=ClassificationPolicy(),
        effective=active,
    )
    assert classification(db_session, plain_id).examples_used == []


def _retrieve(session: Session, thread_id: int) -> list[ScoredExample]:
    session.expire_all()
    thread = session.get_one(Thread, thread_id)
    messages = list(session.scalars(select(Message).where(Message.thread_id == thread_id)))
    config = candidate_config(session)
    return retrieve_examples(
        session,
        thread=thread,
        messages=messages,
        version_id=config.example_set_version_id,  # type: ignore[arg-type]
        snapshot=config.snapshot,
    )
