from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.batch import classify_one
from app.learning.reprocess import apply_proposal, reprocess_range
from app.llm import (
    CategoryInput,
    CategoryProbabilities,
    ClassificationRequest,
    FakeClassifier,
    MessageInput,
)
from app.llm.classifier import Classifier
from app.models import Category, Classification, Message
from app.pipeline.classify import ClassificationPolicy, classify_threads
from tests.test_classify import VALID, Recorder, classification, prepare, quote

START = datetime(2026, 11, 1, tzinfo=ZoneInfo("Asia/Shanghai"))
END = datetime(2026, 11, 30, tzinfo=ZoneInfo("Asia/Shanghai"))
POLICY = ClassificationPolicy()


def test_reprocess_bypasses_the_cache_and_waits_for_confirmation(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, quote())
    client = Recorder(VALID, {**VALID, "summary_en": "A different summary."})

    classify_threads(db_session, [thread_id], client=client, policy=POLICY)
    assert len(client.requests) == 1
    classify_threads(db_session, [thread_id], client=client, policy=POLICY)
    assert len(client.requests) == 1

    (proposal,) = reprocess_range(
        db_session, start=START, end=END, client=client, effective=None, policy=POLICY
    )

    assert len(client.requests) == 2
    current = classification(db_session, thread_id)
    assert current.summary_en != "A different summary."
    assert proposal.diff == [
        {
            "field": "summary_en",
            "before": current.summary_en,
            "after": "A different summary.",
            "locked": False,
        }
    ]
    apply_proposal(db_session, proposal.id)
    assert classification(db_session, thread_id).summary_en == "A different summary."


def test_a_locked_category_is_shown_and_kept(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, quote())
    classify_threads(db_session, [thread_id], client=Recorder(VALID), policy=POLICY)
    row = classification(db_session, thread_id)
    row.locked_fields = ["category"]
    kept = row.category_id
    client = Recorder({**VALID, "category": "demo", "summary_en": "Now a demo."})

    (proposal,) = reprocess_range(
        db_session, start=START, end=END, client=client, effective=None, policy=POLICY
    )

    by_field = {item["field"]: item for item in proposal.diff}
    assert by_field["category"]["locked"] is True
    assert by_field["category"]["after"] == "demo"
    assert by_field["summary_en"]["locked"] is False
    apply_proposal(db_session, proposal.id)
    updated = classification(db_session, thread_id)
    assert updated.category_id == kept
    assert updated.summary_en == "Now a demo."
    assert db_session.get_one(Category, kept).code == "quote_new"
    assert updated is db_session.get_one(Classification, updated.id)


def test_live_reprocess_and_eval_share_the_fake_probabilities(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, quote())
    classifier = FakeClassifier()
    classify_threads(
        db_session, [thread_id], client=Recorder(VALID), policy=POLICY, classifier=classifier
    )
    live = classification(db_session, thread_id)
    message = db_session.scalar(select(Message).where(Message.thread_id == thread_id))
    assert message is not None

    (proposal,) = reprocess_range(
        db_session,
        start=START,
        end=END,
        client=Recorder(VALID),
        effective=None,
        policy=POLICY,
        classifier=classifier,
    )
    evaluated = classify_one(
        Recorder(VALID),
        ClassificationRequest(
            subject=message.subject,
            messages=(
                MessageInput(
                    sender_address="held-out@evaluation.invalid",
                    sent_at=message.internal_date,
                    text=message.cleaned_body or "",
                ),
            ),
            categories=tuple(
                CategoryInput(code=row.code, name=row.name, description=row.description_en)
                for row in db_session.scalars(select(Category).order_by(Category.sort_order))
            ),
        ),
        classifier=classifier,
        policy=POLICY,
    )

    assert proposal.proposed["category_scores"] == live.category_scores
    assert list(evaluated.category_scores) == live.category_scores
    assert proposal.proposed["category"] == "quote_new"
    assert evaluated.output is not None and evaluated.output.category == "quote_new"


class Different(Classifier):
    provider = "fixed"

    def distribute(self, request: ClassificationRequest) -> CategoryProbabilities:
        return CategoryProbabilities(
            probabilities={"demo": 0.8, "quote_new": 0.2},
            fits=0.9,
            is_marketing=False,
            model="fixed",
        )


def test_a_locked_category_keeps_its_scores(db_session: Session) -> None:
    (thread_id,) = prepare(db_session, quote())
    classify_threads(
        db_session,
        [thread_id],
        client=Recorder(VALID),
        policy=POLICY,
        classifier=FakeClassifier(),
    )
    row = classification(db_session, thread_id)
    kept_scores = list(row.category_scores)
    kept_id = row.category_id
    row.locked_fields = ["category"]
    row.confidence = None
    db_session.flush()

    (proposal,) = reprocess_range(
        db_session,
        start=START,
        end=END,
        client=Recorder(VALID | {"summary_en": "Now a demo."}),
        effective=None,
        policy=POLICY,
        classifier=Different(),
    )
    by_field = {item["field"]: item for item in proposal.diff}
    assert by_field["category"]["locked"] is True
    assert by_field["category_scores"]["locked"] is True

    apply_proposal(db_session, proposal.id)
    updated = classification(db_session, thread_id)
    assert updated.category_id == kept_id
    assert updated.confidence is None
    assert updated.category_scores == kept_scores
    assert updated.summary_en == "Now a demo."
