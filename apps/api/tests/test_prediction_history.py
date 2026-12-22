"""Persistence guarantees shared by legacy snapshots and both classification workflows."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.learning.batch import BatchLimits
from app.learning.reprocess import run_reprocess
from app.llm import FakeClassifier, FakeLLM, TokenLimitExceeded
from app.models import ModelPrediction, ReprocessProposal
from app.pipeline.classify import ClassificationPolicy, classify_threads
from app.pipeline.predictions import prediction_history
from tests.test_classify import VALID, Recorder, prepare, quote
from tests.test_reprocess import END, START
from tests.test_threads import at, msg, reply


def test_predictions_are_insert_only_even_outside_the_orm(db_session):
    (tid,) = prepare(db_session, quote())
    classify_threads(db_session, [tid], client=Recorder(VALID), policy=ClassificationPolicy())
    for statement in (
        "UPDATE model_prediction SET predicted_category = 'demo'",
        "DELETE FROM model_prediction",
        "TRUNCATE model_prediction",
    ):
        with (
            pytest.raises(IntegrityError, match="model prediction is immutable"),
            db_session.begin_nested(),
        ):
            db_session.execute(text(statement))
    (row,) = prediction_history(db_session, tid)
    assert row.model_version == "recorder-1" and row.predicted_category == "quote_new"
    assert row.confidence == 0.9 and row.scores == {"quote_new": 0.9}


def test_late_thread_merge_keeps_both_original_predictions(db_session):
    ids = prepare(db_session, quote(), msg("<d@x>", at(2, 11), body_text="Book a demo."))
    classify_threads(
        db_session,
        ids,
        client=FakeLLM(),
        classifier=FakeClassifier(),
        policy=ClassificationPolicy(),
    )
    old = list(db_session.scalars(select(ModelPrediction).order_by(ModelPrediction.id)))
    assert len(old) == 2 and all(len(row.scores) > 1 for row in old)
    (merged,) = prepare(
        db_session, reply("<bridge@x>", at(4, 9), "<q@x>", "<d@x>", body_text="Joining threads")
    )
    db_session.expire_all()
    rows = prediction_history(db_session, merged)
    assert rows == old and {row.thread_id for row in rows} == set(ids)


def test_concurrent_budget_refusal_does_not_move_a_prediction_to_another_thread(db_session):
    class Limited(FakeLLM):
        def classify(self, request, **kwargs):
            if request.subject == "Limit":
                raise TokenLimitExceeded("stop")
            return super().classify(request, **kwargs)

    (blocked,) = prepare(db_session, quote(subject="Limit"))
    (other,) = prepare(
        db_session, msg("<d@x>", at(2, 11), subject="Demo", body_text="Book a demo.")
    )
    job = run_reprocess(
        db_session,
        start=START,
        end=END,
        client=Limited(),
        effective=None,
        policy=ClassificationPolicy(),
        limits=BatchLimits(10, 2, 1024),
    )
    assert job.status == "budget_exhausted" and job.processed_count == 1
    assert not prediction_history(db_session, blocked)
    (prediction,) = prediction_history(db_session, other)
    assert prediction.batch_job_id == job.id and prediction.predicted_category == "demo"
    assert db_session.scalars(select(ReprocessProposal)).one().thread_id == other
