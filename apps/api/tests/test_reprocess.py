from datetime import datetime
from zoneinfo import ZoneInfo

from sqlalchemy.orm import Session

from app.learning.reprocess import apply_proposal, reprocess_range
from app.models import Category, Classification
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
