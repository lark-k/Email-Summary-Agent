"""Persistence guarantees shared by legacy snapshots and both classification workflows."""

import pytest
from sqlalchemy import select, text
from sqlalchemy.exc import IntegrityError

from app.learning.batch import BatchLimits
from app.learning.reprocess import run_reprocess
from app.llm import FakeLLM, TokenLimitExceeded
from app.models import ModelPrediction, ReprocessProposal
from app.pipeline.classify import ClassificationPolicy
from app.pipeline.predictions import prediction_history
from tests.test_classify import VALID, Recorder, classify_local, prepare, quote
from tests.test_reprocess import END, START
from tests.test_threads import at, msg, reply


def test_predictions_are_insert_only_even_outside_the_orm(db_session):
    (tid,) = prepare(db_session, quote())
    classify_local(db_session, [tid], client=Recorder(VALID), policy=ClassificationPolicy())
    for statement in (
        "UPDATE model_prediction SET predicted_category = 'demo'",
        "DELETE FROM model_prediction",
        # Include the referencing table so PostgreSQL reaches the immutability trigger.
        "TRUNCATE model_prediction, model_evaluation_item",
    ):
        with (
            pytest.raises(IntegrityError, match="model prediction is immutable"),
            db_session.begin_nested(),
        ):
            db_session.execute(text(statement))
    row, license_row = prediction_history(db_session, tid)
    assert row.provider == license_row.provider == "fake"
    assert row.model_version == "fake-keywords" and row.predicted_category == "quote_new"
    assert row.confidence == row.scores["quote_new"] == 0.9
    assert license_row.workflow == "license" and license_row.predicted_category == "unclassified"


def test_late_thread_merge_keeps_both_original_predictions(db_session):
    ids = prepare(db_session, quote(), msg("<d@x>", at(2, 11), body_text="Book a demo."))
    classify_local(
        db_session,
        ids,
        client=FakeLLM(),
    )
    old = list(db_session.scalars(select(ModelPrediction).order_by(ModelPrediction.id)))
    assert len(old) == 4 and all(len(row.scores) > 1 for row in old)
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
        limits=BatchLimits(10, 2, 1024),
    )
    assert job.status == "budget_exhausted" and job.processed_count == 1
    for thread_id in (blocked, other):
        platform, license_row = prediction_history(db_session, thread_id)
        assert platform.batch_job_id == license_row.batch_job_id == job.id
        assert platform.predicted_category == ("demo" if thread_id == other else "quote_new")
        assert license_row.workflow == "license"
    assert db_session.scalars(select(ReprocessProposal)).one().thread_id == other
