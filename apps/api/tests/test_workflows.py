"""Exercise both workflows through the existing ingestion, API and snapshot boundaries."""

from collections import Counter
from importlib import import_module
from pathlib import Path

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.admin.review import queued_thread_ids
from app.admin.review_rules import QueueView
from app.admin.threads import thread_detail
from app.core.config import Settings
from app.learning.configs import active_config, ensure_active, save_snapshot, working_snapshot
from app.learning.reprocess import apply_proposal, reprocess_range
from app.llm import ClassifierError, FakeLLM, LLMError
from app.models import (
    Annotation,
    ConfigAudit,
    ConfigState,
    EffectiveConfig,
    LicenseDecision,
    LicenseTask,
    MailGroup,
    Message,
    Thread,
)
from app.models.enums import CategoryCode, UserRole
from app.pipeline import inference
from app.pipeline.classify import ClassificationPolicy, classify_threads, threads_to_classify
from app.pipeline.predictions import prediction_history
from app.pipeline.workflow_config import LICENSE_LABELS, License, Model, Platform, Workflows
from tests.api_utils import sign_in
from tests.test_classify import category_code, classification, prepare, quote
from tests.test_reprocess import END, START
from tests.test_threads import at, internal, reply

SETTINGS = Settings(_env_file=None)


@pytest.fixture
def active(db_session):
    db_session.add(MailGroup(address="sales@example.com", name="Sales"))
    db_session.flush()
    snapshot = working_snapshot(db_session, SETTINGS)
    snapshot["workflows"] = Workflows().model_dump(mode="json")
    current = save_snapshot(db_session, snapshot)
    db_session.add(ConfigState(id=1, active_id=current.id))
    db_session.flush()
    return current


class Models:
    def __init__(self):
        self.platform = "demo"
        self.license = "trial"
        self.fail = set()
        self.calls = Counter()
        self.inputs = {}
        self.low = False
        self.automatic = True
        self.sample = 0.9
        self.score = 1.4

    def __call__(self, task, version, **payload):
        self.calls[task] += 1
        self.inputs[task] = payload
        if task in self.fail:
            raise ClassifierError("unavailable")
        if task == "license":
            return dict(
                code=self.license,
                initial=self.license,
                scores={k: self.score if k == self.license else -1.1 for k in LICENSE_LABELS},
                pairs={"renew": -0.5, "trial": 0.75},
                specialists={"invoices": 0.0, "bill_topic": -2.0, "technical": 1.0, "trial": 1.2},
            )
        scores = {c.value: 0.0 for c in CategoryCode if c.value != "unclassified"}
        top = self.platform if self.platform != "unclassified" else "inquiry"
        alternatives = [c for c in ("quote_extend", "quote_new", "inquiry") if c != top]
        scores.update({top: 0.8, alternatives[0]: 0.1, alternatives[1]: 0.1})
        return dict(
            code=self.platform,
            first="inquiry",
            automatic=self.automatic and self.platform != "unclassified",
            scores=scores,
            fit=0.001 if self.low else 0.85,
            sample=self.sample,
            low_match=self.low,
            updates=[4] * (len(payload["input"]["messages"]) - 1),
        )


@pytest.fixture
def models(monkeypatch):
    models = Models()
    monkeypatch.setattr(inference, "_local", models)
    return models


def run(session, active, **kwargs):
    return classify_threads(
        session,
        session.scalars(select(Thread.id)),
        effective=active,
        policy=ClassificationPolicy(max_messages=1),
        client=kwargs.get("client", FakeLLM()),
    )


def tasks(session):
    return list(session.scalars(select(LicenseTask)))


def test_live_model_results_do_not_label_an_incoming_thread_or_change_a_human_vote(
    api, db_session, active, models
):
    sign_in(api, db_session)
    models.platform, models.automatic = "inquiry", False
    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    queue = "/api/annotations/threads"
    detail = f"{queue}/{tid}"
    current = api.get(queue).json()
    assert current["result_counts"] == {"unlabeled": 1, "platform": 0, "license": 0, "disputed": 0}
    assert current["items"][0]["business_line"] is None
    assert current["items"][0]["review_status"] == "unlabeled"
    predictions = api.get(detail).json()["predictions"]
    assert predictions["platform"]["code"] == "inquiry"
    assert predictions["platform"]["unit"] == "probability"
    assert predictions["platform"]["scores"]["inquiry"] == 0.8
    assert predictions["license"] == {
        "code": "trial",
        "unit": "decision",
        "scores": {k: 1.4 if k == "trial" else -1.1 for k in LICENSE_LABELS},
    }
    assert thread_detail(db_session, tid).category == "free_trial_new"
    path = f"/api/threads/{tid}/annotations"
    label = {
        "stage": "classification",
        "field": "business_label",
        "value": "reset",
        "is_license": True,
        "reason": "Human decision",
    }
    api.post(path, json=label).raise_for_status()
    models.platform, models.automatic, models.license = "demo", True, "unclassified"
    prepare(db_session, reply("<later@x>", at(3, 10), "<q@x>", body_text="Book a demo."))
    assert api.get(detail).json()["predictions"] == {"platform": None, "license": None}
    run(db_session, active)
    assert api.get(detail).json()["predictions"]["platform"]["code"] == "demo"
    assert api.get(queue).json()["result_counts"]["license"] == 1
    (vote,) = api.get(path, params={"view": "labels"}).json()["items"]
    assert vote["new_value"] == "reset" and vote["reason"] == "Human decision"


def test_legacy_license_review_exposes_only_original_suggestion(api, db_session, active):
    sign_in(api, db_session)
    (tid,) = prepare(db_session, quote())
    details = {
        "provider": "f94",
        "code": "reset",
        "reviewed": True,
        "suggested": "trial",
        "agent": {"private": "internal"},
        "scores": {"trial": -2.4, "unknown": 0},
    }
    db_session.add(
        LicenseDecision(
            thread_id=tid,
            message_id=db_session.scalar(select(Message.id).where(Message.thread_id == tid)),
            effective_config_id=active.id,
            status="pending",
            intent="reset",
            details=details,
        )
    )
    db_session.flush()
    response = api.get(f"/api/annotations/threads/{tid}")
    assert response.json()["predictions"]["license"] == {
        "code": "trial",
        "scores": {"trial": -2.4},
        "unit": "decision",
    }
    assert "private" not in response.text


def test_prediction_history_survives_coordination_followup_and_correction(
    api, db_session, active, models
):
    from tests.test_annotations_api import annotate

    sign_in(api, db_session)
    models.platform, models.automatic = "inquiry", False
    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    assert thread_detail(db_session, tid).category == "free_trial_new"
    assert run(db_session, active).cached == 1
    models.platform, models.automatic, models.license = "demo", True, "unclassified"
    prepare(db_session, reply("<followup@x>", at(3, 10), "<q@x>", body_text="Book a demo."))
    run(db_session, active)
    assert thread_detail(db_session, tid).category == "demo"
    annotate(api, {"thread": tid}, "category", "quote_new")
    db_session.expire_all()
    current = thread_detail(db_session, tid)
    assert current.category == "quote_new" and current.confidence is None

    rows = prediction_history(db_session, tid)
    assert [(p.workflow, p.predicted_category) for p in rows] == [
        ("platform", "inquiry"),
        ("license", "trial"),
        ("platform", "demo"),
        ("license", "unclassified"),
    ]
    first, license_result, second, last = rows
    assert all(p.source == "live" and p.effective_config_id == active.id for p in rows)
    assert all(p.provider == "f94" and p.created_at.tzinfo for p in rows)
    assert first.message_id == license_result.message_id != second.message_id == last.message_id
    assert first.model_version == Platform().models[0].version
    assert first.confidence == first.scores["inquiry"] == 0.8 and len(first.scores) == 12
    assert not first.automatic and first.needs_review
    assert first.review_reasons == ["insufficient_evidence"]
    assert second.automatic and not second.needs_review and second.confidence == 0.8
    assert license_result.model_version == License().models[0].version
    assert license_result.scores == {k: 1.4 if k == "trial" else -1.1 for k in LICENSE_LABELS}
    assert license_result.confidence is None and license_result.automatic


def test_batch_rerun_keeps_each_attempt_and_partial_results(db_session, active, models):
    from app.learning.batch import BatchLimits
    from app.learning.reprocess import run_reprocess
    from app.models import ReprocessProposal

    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    models.platform = "inquiry"
    models.fail = {"license"}
    options = dict(
        start=START,
        end=END,
        client=FakeLLM(),
        effective=active,
        limits=BatchLimits(10, 2, 1024),
    )
    failed = run_reprocess(db_session, **options)
    assert db_session.scalar(select(ReprocessProposal)) is None
    models.fail.clear()
    first = run_reprocess(db_session, **options)
    models.platform = "quote_new"
    second = run_reprocess(db_session, **options)
    assert db_session.scalars(select(ReprocessProposal)).one().status == "pending"
    assert thread_detail(db_session, tid).category == "demo" and len(tasks(db_session)) == 1
    assert [
        (p.batch_job_id, p.predicted_category)
        for p in prediction_history(db_session, tid)
        if p.source == "reprocess"
    ] == [
        (failed.id, "inquiry"),
        (first.id, "inquiry"),
        (first.id, "trial"),
        (second.id, "quote_new"),
        (second.id, "trial"),
    ]


@pytest.mark.parametrize(
    ("platform", "intent", "category", "expected"),
    [
        ("unclassified", "trial", "free_trial_new", 1),
        ("free_trial_new", "unclassified", "free_trial_new", 0),
        ("free_trial_new", "trial", "free_trial_new", 1),
        ("unclassified", "unclassified", "unclassified", 0),
        ("demo", "activation", "demo", 1),
        ("inquiry", "renew", "inquiry", 1),
        ("demo", "reset", "demo", 1),
        ("inquiry", "reset", "tech_support_reset", 1),
        ("tech_support_others_desktop", "activation", "tech_support_activation", 1),
        ("inquiry", "trial", "free_trial_new", 1),
        ("invoice_new", "reset", "invoice_new", 1),
    ],
)
def test_independent_results(db_session, active, models, platform, intent, category, expected):
    models.platform, models.license = platform, intent
    (tid,) = prepare(db_session, quote(body_text="Please transfer my existing license."))
    report = run(db_session, active)
    assert report.classified == report.license_classified == 1
    detail = thread_detail(db_session, tid)
    assert detail.category == category and detail.license.intent == intent
    assert classification(db_session, tid).platform_result["code"] == platform
    assert detail.platform.coordinated == (category != platform)
    assert detail.platform.original_code == (platform if category != platform else None)
    if category != platform:
        assert detail.confidence is None
        assert detail.summary_en.startswith(detail.category_name)
    else:
        assert detail.confidence == 0.8
    assert detail.license.status == ("pending" if expected else "not_dispatched")
    assert detail.license.scores[intent] == 1.4
    assert detail.platform.fit == 0.85
    assert [c.probability for c in detail.category_scores[:3]] == [0.8, 0.1, 0.1]
    assert [c.code for c in detail.category_scores[1:3]] == ["quote_extend", "quote_new"]
    assert detail.needs_review == (category == "unclassified")
    assert run(db_session, active).cached == 1
    assert len(tasks(db_session)) == expected


@pytest.mark.parametrize(
    ("platform", "extra", "expected"),
    [
        ("invoice_new", "", "tech_support_reset"),
        ("invoice_new", "Please also send an invoice.", "invoice_new"),
        ("invoice_extend", "请同时补开发票。", "invoice_extend"),
        ("quote_new", "请提供报价。", "quote_new"),
        ("demo", "Can we arrange a demonstration?", "demo"),
        ("inquiry", "", "tech_support_reset"),
    ],
)
def test_tentative_category_checks_separate_requests(
    db_session, active, models, platform, extra, expected
):
    models.platform, models.license, models.automatic = platform, "reset", False
    (tid,) = prepare(
        db_session,
        quote(subject="Transfer of License", body_text=f"Please transfer my license. {extra}"),
    )
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.category == expected
    assert detail.platform.reasons == ["insufficient_evidence"]
    assert detail.needs_review == (expected == platform)
    assert (tid in queued_thread_ids(db_session)) == detail.needs_review
    assert detail.category_scores[0].code == platform
    assert detail.license.intent == "reset" and len(tasks(db_session)) == 1


@pytest.mark.parametrize(
    ("intent", "category"),
    [
        ("activation", "tech_support_activation"),
        ("reset", "tech_support_reset"),
        ("trial", "free_trial_new"),
    ],
)
def test_coordination_settles_only_the_platform_category(
    api, db_session, active, models, intent, category
):
    sign_in(api, db_session)
    models.platform, models.license, models.automatic = "inquiry", intent, False
    (tid,) = prepare(
        db_session, quote(subject="License request", body_text="Please help with my license.")
    )
    report = run(db_session, active)
    assert report.needs_review == 0 and not report.by_review_reason
    assert db_session.scalar(select(Annotation)) is None
    detail = api.get(f"/api/threads/{tid}").json()
    assert detail["category"] == category
    assert detail["platform"]["original_code"] == "inquiry"
    assert detail["platform"]["reasons"] == ["insufficient_evidence"]
    assert not detail["platform"]["automatic"] and detail["platform"]["coordinated"]
    assert detail["confidence"] is None
    assert detail["category_scores"][0] == {"code": "inquiry", "probability": 0.8}
    assert detail["classification"]["locked_fields"] == []
    assert detail["classification"]["review_reasons"] == []
    assert not detail["needs_review"]
    assert api.get("/api/threads?needs_review=true").json()["total"] == 0
    assert api.get("/api/threads").json()["items"][0]["id"] == tid
    queue = api.get("/api/review").json()
    assert queue["total"] == queue["counts"]["low_confidence"] == 0
    assert detail["license"]["status"] == "pending" and len(tasks(db_session)) == 1


def test_new_request_after_coordination_can_need_review_again(db_session, active, models):
    models.platform, models.license, models.automatic = "inquiry", "reset", False
    (tid,) = prepare(db_session, quote(body_text="Please reset my license."))
    run(db_session, active)
    assert tid not in queued_thread_ids(db_session)
    models.platform, models.license = "quote_extend", "renew"
    prepare(db_session, reply("<new@x>", at(3, 12), "<q@x>", body_text="Please quote renewal."))
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.license.status == "pending" and not detail.platform.coordinated
    assert detail.needs_review and tid in queued_thread_ids(db_session)


def test_coordinated_sample_still_needs_audit(api, db_session, active, models):
    sign_in(api, db_session)
    models.platform, models.license = "unclassified", "trial"
    models.low, models.sample = True, 0.01
    (tid,) = prepare(db_session, quote(body_text="Trial license"))
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.platform.coordinated and detail.platform.reasons == ["low_match_sample"]
    assert not detail.needs_review and tid not in queued_thread_ids(db_session)
    assert tid in queued_thread_ids(db_session, QueueView.QUALITY)
    (item,) = api.get("/api/review?view=quality").json()["items"]
    assert item["reasons"] == ["low_match_sample"]
    assert item["confidence"] is None and item["risk"] is None
    assert item["category_scores"] and item["license"]["scores"]
    assert len(tasks(db_session)) == 1


@pytest.fixture
def lab_reconcile(monkeypatch):
    monkeypatch.syspath_prepend(
        str(Path(__file__).resolve().parents[3] / "integrations/license-lab")
    )
    return import_module("reconcile").reconcile


@pytest.mark.parametrize("remaining", [[], ["restricted"], ["invalid_output", "restricted"]])
def test_refresh_existing_coordination_only_changes_flags(
    api, db_session, active, models, lab_reconcile, remaining
):
    sign_in(api, db_session)
    models.platform, models.automatic = "inquiry", False
    (tid,) = prepare(db_session, quote(source_ref="/fixtures/trial.eml"))
    run(db_session, active)
    row = classification(db_session, tid)
    row.review_reasons, row.needs_review = ["low_confidence", *remaining], True
    db_session.flush()
    before = thread_detail(db_session, tid)
    evidence = row.platform_result.copy()
    assert lab_reconcile(db_session, review_only=True)["fixture"]["review_changes"] == 1
    assert row.review_reasons == ["low_confidence", *remaining]
    refresh = lab_reconcile(db_session, apply=True, review_only=True)
    assert refresh["fixture"]["review_changes"] == 1
    db_session.flush()
    db_session.expire_all()
    after = thread_detail(db_session, tid)
    assert after.classification.review_reasons == remaining
    assert after.needs_review == bool(remaining) == (tid in queued_thread_ids(db_session))
    if remaining:
        (item,) = api.get("/api/review").json()["items"]
        assert item["confidence"] is None and item["reasons"] == remaining
        assert item["risk"] == (1.0 if "invalid_output" in remaining else 0.85)
    assert row.platform_result == evidence
    assert after.category == before.category and after.summary_zh == before.summary_zh
    assert after.license == before.license and len(tasks(db_session)) == 1
    assert db_session.scalar(select(Annotation)) is None
    assert lab_reconcile(db_session, apply=True, review_only=True)["fixture"]["changes"] == 0
    assert models.calls == {"license": 1, "platform": 1}


@pytest.mark.parametrize("change", ["category", "lock", "config", "message", "license"])
def test_refresh_skips_stale_or_locked_coordination(
    db_session, active, models, lab_reconcile, change
):
    models.platform, models.automatic = "inquiry", False
    (tid,) = prepare(db_session, quote(source_ref="/fixtures/trial.eml"))
    run(db_session, active)
    row = classification(db_session, tid)
    row.review_reasons, row.needs_review = ["low_confidence"], True
    if change == "category":
        row.category_id = None
    elif change == "lock":
        row.locked_fields = ["category"]
    elif change == "config":
        other = save_snapshot(db_session, working_snapshot(db_session, SETTINGS))
        assert other.id != active.id
        db_session.get_one(LicenseDecision, tid).effective_config_id = other.id
    elif change == "message":
        prepare(db_session, reply("<new@x>", at(3, 12), "<q@x>", source_ref="/fixtures/new.eml"))
    else:
        decision = db_session.get_one(LicenseDecision, tid)
        decision.details = {**decision.details, "reviewed": True}
    db_session.flush()
    refresh = lab_reconcile(db_session, apply=True, review_only=True)
    assert refresh["fixture"]["changes"] == 0
    assert row.needs_review and row.review_reasons == ["low_confidence"]


@pytest.mark.parametrize("score", [-1.1, -1.4])
def test_specialist_dispatch_does_not_displace_stronger_business_evidence(
    db_session, active, models, score
):
    # "unclassified" has score -1.1 in the License model. A specialist can
    # still select trial, but the platform already has a business category.
    models.platform, models.license, models.score = "inquiry", "trial", score
    (tid,) = prepare(db_session, quote(body_text="Does the evaluation run on Windows?"))
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.category == "inquiry" and not detail.platform.coordinated
    assert detail.license.intent == "trial" and detail.license.status == "pending"
    assert len(tasks(db_session)) == 1


@pytest.mark.parametrize(
    ("followup", "expected"),
    [
        ("I get an error. How do I open the file?", "tech_support_others_desktop"),
        ("升级后无法打开文档。", "tech_support_others_desktop"),
        ("I cannot open the activation window.", "tech_support_activation"),
        ("安装后无法激活。", "tech_support_activation"),
        ("Still getting the same error.", "tech_support_activation"),
    ],
)
def test_new_support_topic_after_license_request(db_session, active, models, followup, expected):
    models.platform, models.license = "inquiry", "activation"
    (tid,) = prepare(db_session, quote(subject="Activation", body_text="Cannot activate my key."))
    run(db_session, active)
    assert thread_detail(db_session, tid).category == "tech_support_activation"
    (task,) = tasks(db_session)
    models.platform = "tech_support_others_desktop"
    prepare(db_session, reply("<follow@x>", at(2, 11), "<q@x>", body_text=followup))
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.category == expected
    assert detail.platform.coordinated == (expected != models.platform)
    assert detail.license.intent == "activation" and tasks(db_session) == [task]


@pytest.mark.parametrize(
    "policy",
    [
        Platform(thresholds={"free_trial_new": 0.6}),
        Platform(review=("free_trial_new",)),
        Platform(review=("inquiry",)),
    ],
)
def test_coordination_respects_platform_category_policy(db_session, models, policy):
    snapshot = working_snapshot(db_session, SETTINGS)
    snapshot["workflows"] = Workflows(platform=policy).model_dump(mode="json")
    models.platform, models.license = "inquiry", "trial"
    (tid,) = prepare(db_session, quote(body_text="Please send me a trial."))
    run(db_session, save_snapshot(db_session, snapshot))
    assert category_code(db_session, classification(db_session, tid)) == "inquiry"
    assert len(tasks(db_session)) == 1


@pytest.mark.parametrize("failed", ["platform", "license"])
def test_transient_failure_coordinates_same_message_on_retry(db_session, active, models, failed):
    models.platform, models.license, models.automatic = "inquiry", "reset", False
    models.fail = {failed}
    (tid,) = prepare(db_session, quote(body_text="Transfer my license to this device."))
    run(db_session, active)
    assert (tid in queued_thread_ids(db_session)) == (failed == "license")
    models.fail.clear()
    run(db_session, active)
    detail = thread_detail(db_session, tid)
    assert detail.category == "tech_support_reset"
    assert not detail.needs_review and tid not in queued_thread_ids(db_session)
    assert detail.summary_zh.startswith("技术支持（重置）")
    assert detail.platform.original_code == "inquiry"
    assert models.calls == {
        "platform": 1 + (failed == "platform"),
        "license": 1 + (failed == "license"),
    }
    assert len(tasks(db_session)) == 1
    assert run(db_session, active).cached == 1


def test_coordination_never_bypasses_review_lock_or_new_message(db_session, active, models):
    models.platform, models.license = "inquiry", "reset"
    (tid,) = prepare(db_session, quote(body_text="Can you reset my password?"))
    run(db_session, active)
    assert thread_detail(db_session, tid).category == "inquiry"
    assert not tasks(db_session)
    models.license = "trial"
    row = classification(db_session, tid)
    row.locked_fields = ["category"]
    prepare(db_session, reply("<trial@x>", at(2, 11), "<q@x>", body_text="Trial license"))
    run(db_session, active)
    assert category_code(db_session, row) == "inquiry"
    assert not thread_detail(db_session, tid).platform.coordinated
    assert tasks(db_session)[0].intent == "trial"
    row.locked_fields = []
    models.license = "unclassified"
    prepare(db_session, reply("<next@x>", at(2, 13), "<q@x>", body_text="Other question"))
    run(db_session, active)
    assert category_code(db_session, row) == "inquiry"
    assert "coordinated_code" not in row.platform_result


@pytest.mark.parametrize("failed", [{"license"}, {"platform"}, {"license", "platform"}])
def test_failure_isolated_and_only_failed_work_retries(db_session, active, models, failed):
    (tid,) = prepare(db_session, quote())
    models.fail = failed
    report = run(db_session, active)
    assert report.failed == int("platform" in failed)
    assert report.license_failed == int("license" in failed)
    detail = thread_detail(db_session, tid)
    assert detail.pending == ("platform" in failed)
    assert detail.license.status == ("failed" if "license" in failed else "pending")
    assert len(tasks(db_session)) == int("license" not in failed)
    assert threads_to_classify(db_session, retry_license=True) == [tid]
    assert bool(threads_to_classify(db_session)) == ("platform" in failed)
    assert {p.workflow for p in prediction_history(db_session, tid)} == {
        "platform",
        "license",
    } - failed
    models.fail = set()
    run(db_session, active)
    assert models.calls == {k: 1 + (k in failed) for k in ("platform", "license")}
    assert sorted(p.workflow for p in prediction_history(db_session, tid)) == [
        "license",
        "platform",
    ]
    assert threads_to_classify(db_session, retry_license=True) == []
    assert len(tasks(db_session)) == 1


def test_summary_outage_reuses_both_successful_predictions(db_session, active, models):
    class OfflineSummary(FakeLLM):
        def classify(self, *args, **kwargs):
            raise LLMError("unavailable")

    (tid,) = prepare(db_session, quote())
    report = run(db_session, active, client=OfflineSummary())
    assert report.failed == 1 and report.license_classified == 1
    row = classification(db_session, tid)
    assert category_code(db_session, row) == "demo"
    assert row.category_scores[0]["code"] == "demo"
    assert row.summary_en is None and row.classified_message_id is None
    before = [p.id for p in prediction_history(db_session, tid)]
    assert len(before) == 2
    assert threads_to_classify(db_session, retry_license=True) == [tid]
    assert run(db_session, active).classified == 1
    assert row.summary_zh.startswith("演示") and row.summary_en.startswith("Demo")
    assert models.calls == {"platform": 1, "license": 1} and len(tasks(db_session)) == 1
    assert "summary_pending_for" not in row.platform_result
    assert [p.id for p in prediction_history(db_session, tid)] == before
    assert not threads_to_classify(db_session, retry_license=True)


def test_cached_legacy_mail_never_backfills_a_task(db_session, active, models):
    (tid,) = prepare(db_session, quote())
    from app.models import Classification

    message = db_session.scalars(select(Message).where(Message.thread_id == tid)).one()
    db_session.add(Classification(thread_id=tid, classified_message_id=message.id))
    db_session.flush()
    assert not threads_to_classify(db_session, retry_license=True)
    assert run(db_session, active).cached == 1
    assert not models.calls and not tasks(db_session)
    assert db_session.get(LicenseDecision, tid) is None


def test_followup_after_retention_requires_review(db_session, active, models):
    (tid,) = prepare(db_session, quote(body_text="Expired opening"))
    run(db_session, active)
    (task,) = tasks(db_session)
    first = db_session.get_one(Message, task.message_id)
    prepare(db_session, reply("<latest@x>", at(2, 12), "<q@x>", body_text="Please renew"))
    first.bodies_expired_at = at(2, 11)
    first.cleaned_body = first.body_text = None
    assert run(db_session, active).classified == 1
    detail = thread_detail(db_session, tid)
    assert detail.license.status == "review" and task.status == "held"
    assert "incomplete_history" in detail.license.reasons
    assert "incomplete_history" in detail.platform.reasons
    assert models.inputs["license"]["input"]["opening"] == "Please renew"
    assert len(models.inputs["platform"]["input"]["messages"]) == 1


def test_ambiguous_reset_can_be_rejected_without_changing_platform(api, db_session, active, models):
    sign_in(api, db_session)
    models.license = "reset"
    (tid,) = prepare(db_session, quote(body_text="Can you reset my password?"))
    run(db_session, active)
    info = thread_detail(db_session, tid).license
    assert info.status == "review" and "reset_target" in info.reasons
    response = api.put(
        f"/api/threads/{tid}/license",
        json={"message_id": info.message_id, "intent": "unclassified"},
    )
    assert response.status_code == 200
    assert response.json()["license"]["status"] == "not_dispatched"
    assert response.json()["category"] == "demo"
    assert run(db_session, active).cached == 1
    assert not tasks(db_session)


def test_followup_and_manual_lock_do_not_duplicate_dispatch(db_session, active, models):
    (tid,) = prepare(db_session, quote(body_text="First request"))
    run(db_session, active)
    (task,) = tasks(db_session)
    models.platform = "free_trial_new"
    prepare(
        db_session,
        internal("<staff@x>", at(2, 11), "<q@x>", body_text="Private"),
        reply("<second@x>", at(2, 12), "<q@x>", body_text="New request"),
    )
    run(db_session, active)
    row = classification(db_session, tid)
    assert category_code(db_session, row) == "free_trial_new"
    assert models.inputs["license"]["input"]["replies"] == ["New request"]
    assert [m["opening"] for m in models.inputs["platform"]["input"]["messages"]] == [
        "First request",
        "New request",
    ]
    assert tasks(db_session) == [task]
    row.locked_fields = ["category"]
    models.platform = "demo"
    models.fail = {"license"}
    prepare(db_session, reply("<third@x>", at(2, 13), "<q@x>", body_text="Checking"))
    run(db_session, active)
    assert task.status == "held"
    assert category_code(db_session, row) == "free_trial_new"
    assert models.calls == {"license": 3, "platform": 2}
    models.fail.clear()
    run(db_session, active)
    assert tasks(db_session) == [task] and task.status == "pending"


def test_fit_gate_keeps_raw_model_label_in_history(db_session, active, models):
    models.low = True
    models.license = "unclassified"
    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    assert thread_detail(db_session, tid).category == "unclassified"
    first, _ = prediction_history(db_session, tid)
    assert first.predicted_category == "demo" and first.confidence == 0.8
    assert not first.automatic and not first.needs_review


@pytest.mark.parametrize(("sample", "queued"), [(0.049, True), (0.05, False), (0.75, False)])
def test_low_match_sampling(db_session, active, models, sample, queued):
    models.low = True
    models.sample = sample
    models.platform = models.license = "unclassified"
    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    assert classification(db_session, tid).needs_review is queued
    platform, license_result = prediction_history(db_session, tid)
    assert not platform.automatic and platform.needs_review is queued
    assert not license_result.automatic and not license_result.needs_review
    assert tid not in queued_thread_ids(db_session)
    assert (tid in queued_thread_ids(db_session, QueueView.QUALITY)) is queued


def test_unscored_category_does_not_outrank_license_verification(api, db_session, active, models):
    sign_in(api, db_session)
    models.license, models.automatic = "renew", False
    (tid,) = prepare(db_session, quote(body_text="Please send my renewal invoice."))
    run(db_session, active)
    classification(db_session, tid).confidence = None
    db_session.flush()
    for view in ("pending", "license"):
        body = api.get(f"/api/review?view={view}&reason=low_confidence").json()
        assert body["view_counts"] == {"pending": 1, "license": 1, "quality": 0}
        assert body["counts"]["license_review"] == body["counts"]["low_confidence"] == 1
        (item,) = body["items"]
        assert item["reasons"] == ["license_review", "low_confidence"]
        assert item["risk"] == 0.95 and item["confidence"] is None
    assert not tasks(db_session)


@pytest.mark.parametrize("other", ["sample", "low_confidence", None])
def test_license_review_leaves_other_work_intact(api, db_session, active, models, other):
    sign_in(api, db_session)
    models.license = "renew"
    if other == "sample":
        models.platform, models.low, models.sample = "unclassified", True, 0.01
    elif other == "low_confidence":
        models.automatic = False
    (tid,) = prepare(db_session, quote(body_text="Please send my renewal invoice."))
    run(db_session, active)
    views = {"pending": 1, "license": 1, "quality": 0}
    before = api.get("/api/review?view=license").json()
    assert before["view_counts"] == views
    assert before["license_with_other_review"] == int(other == "low_confidence")
    assert before["counts"]["license_review"] == 1
    assert before["counts"]["low_confidence"] == int(other == "low_confidence")
    assert before["counts"]["unclassified"] == 0
    (item,) = before["items"]
    assert item["needs_review"] and item["reasons"][0] == "license_review"
    if other == "sample":
        assert item["reasons"] == ["license_review", "low_match_sample"]
    assert api.get("/api/review?reason=license_review").json()["items"] == [item]
    assert api.get("/api/review?view=quality").json()["total"] == 0
    assert api.get("/api/threads?needs_review=true").json()["total"] == 1
    assert not tasks(db_session) and not db_session.scalar(select(Annotation.id))

    result = api.put(
        f"/api/threads/{tid}/license",
        json={"message_id": item["license"]["message_id"], "intent": "unclassified"},
    )
    assert result.status_code == 200, result.text
    assert result.json()["needs_review"] == (other == "low_confidence")
    assert result.json()["quality_sample"] == (other == "sample")
    after = api.get("/api/review?view=license").json()
    assert after["total"] == after["license_with_other_review"] == 0
    assert api.get("/api/review").json()["view_counts"] == {
        "pending": int(other == "low_confidence"),
        "license": 0,
        "quality": int(other == "sample"),
    }
    assert not tasks(db_session)


def test_license_overlap_is_distinct_and_scoped_before_filters(api, db_session, active, models):
    sign_in(api, db_session)
    unrelated = MailGroup(address="support@example.com", name="Support")
    db_session.add(unrelated)
    db_session.flush()
    models.platform, models.license = "unclassified", "renew"
    prepare(db_session, quote(body_text="Please send my renewal invoice."))
    run(db_session, active)

    # Two category reasons on one License request count as a single overlap,
    # even when looking at a different view or an empty filtered page.
    body = api.get("/api/review").json()
    assert set(body["items"][0]["reasons"]) == {"low_confidence", "unclassified", "license_review"}
    assert body["license_with_other_review"] == 1
    for query in ("view=quality", "reason=invalid_output", "page=2&page_size=1"):
        result = api.get(f"/api/review?{query}").json()
        assert result["items"] == []
        assert result["license_with_other_review"] == 1
    scoped = api.get(f"/api/review?group_id={unrelated.id}").json()
    assert scoped["license_with_other_review"] == 0


def test_downstream_review_is_not_platform_verification(api, db_session, active, models):
    sign_in(api, db_session)
    (tid,) = prepare(db_session, quote(body_text="Please send my trial license."))
    run(db_session, active)
    row = db_session.get_one(LicenseDecision, tid)
    row.status = "dispatched"
    row.details = {**row.details, "agent": {"ticket": "LA-123456ABCDEF", "state": "review"}}
    db_session.flush()
    assert not api.get(f"/api/threads/{tid}").json()["needs_review"]
    assert api.get("/api/review").json()["view_counts"] == {
        "pending": 0,
        "license": 0,
        "quality": 0,
    }


@pytest.mark.parametrize(
    ("intent", "request_text", "category", "remaining"),
    [
        ("reset", "Please transfer my license.", "tech_support_reset", []),
        ("renew", "Please send my renewal invoice.", "inquiry", ["license_review"]),
    ],
)
def test_confirming_category_preserves_license_workflow(
    api, db_session, active, models, intent, request_text, category, remaining
):
    sign_in(api, db_session)
    models.platform, models.license, models.automatic = "inquiry", intent, False
    (tid,) = prepare(db_session, quote(body_text=request_text))
    run(db_session, active)
    before = thread_detail(db_session, tid)
    assert before.category == category and before.needs_review == (intent == "renew")
    task_ids = [task.id for task in tasks(db_session)]
    response = api.post(
        f"/api/threads/{tid}/annotations",
        json={
            "stage": "classification",
            "field": "category",
            "action": "accept",
            "value": category,
        },
    )
    assert response.status_code == 201, response.text
    after = thread_detail(db_session, tid)
    assert after.category == before.category and after.platform == before.platform
    assert after.category_scores == before.category_scores and after.confidence == before.confidence
    assert after.license == before.license
    assert len(prediction_history(db_session, tid)) == 2
    assert [task.id for task in tasks(db_session)] == task_ids
    items = api.get("/api/review").json()["items"]
    assert [reason for item in items for reason in item["reasons"]] == remaining
    revoke = api.post(f"/api/annotations/{response.json()['id']}/revoke")
    assert revoke.status_code == 200
    restored = api.get(f"/api/threads/{tid}").json()
    assert restored["needs_review"] == before.needs_review
    assert restored["classification"]["locked_fields"] == []
    assert [task.id for task in tasks(db_session)] == task_ids


def test_independent_review_and_filters(api, db_session, active, models):
    sign_in(api, db_session)
    models.license = "renew"
    (tid,) = prepare(db_session, quote(body_text="Please send my renewal invoice."))
    run(db_session, active)
    assert not tasks(db_session)
    assert api.get("/api/threads?license_status=pending").json()["total"] == 0
    assert api.get("/api/threads?license_status=review&license_intent=renew").json()["total"] == 1
    (item,) = api.get("/api/review?reason=license_review").json()["items"]
    assert item["license"]["reasons"] == ["invoice_or_renewal"]
    url = f"/api/threads/{tid}/license"
    body = {"message_id": item["license"]["message_id"], "intent": "renew"}
    assert api.put(url, json={**body, "message_id": -1}).status_code == 409
    response = api.put(url, json=body)
    assert response.status_code == 200, response.text
    assert response.json()["license"]["status"] == "pending"
    assert response.json()["category"] == "demo"
    assert len(tasks(db_session)) == 1
    assert api.put(url, json=body).status_code == 409


def test_only_a_license_policy_change_invalidates_license_review(api, db_session, active, models):
    sign_in(api, db_session)
    models.license = "renew"
    (tid,) = prepare(db_session, quote(body_text="Please renew and send an invoice."))
    run(db_session, active)
    row = db_session.get_one(LicenseDecision, tid)
    body = {"message_id": row.message_id, "intent": "renew"}
    url = f"/api/threads/{tid}/license"
    state = db_session.get_one(ConfigState, 1)
    for flow, expected in [
        (Workflows(license=License(review=("renew",))), 409),
        (Workflows(platform=Platform(review=("demo",))), 200),
    ]:
        changed = save_snapshot(
            db_session, {**active.snapshot, "workflows": flow.model_dump(mode="json")}
        )
        state.active_id = changed.id
        db_session.flush()
        assert api.put(url, json=body).status_code == expected
    (task,) = tasks(db_session)
    assert task.effective_config_id == active.id


def test_installed_workflows_are_the_initial_baseline(api, db_session, models):
    sign_in(api, db_session)
    api.app.state.settings.classification_url = "http://classifiers:8090"
    db_session.add(MailGroup(address="sales@example.com", name="Sales"))
    db_session.flush()
    path = "/api/settings/classification"
    data = api.get(path).json()
    assert data["active"] == data["working"] == data["defaults"]
    assert data["active"] == Workflows().model_dump(mode="json")
    active = active_config(db_session)
    assert db_session.get_one(ConfigState, 1).candidate_id is None
    (tid,) = prepare(db_session, quote())
    run(db_session, active)
    assert thread_detail(db_session, tid).license.status == "pending"
    assert models.calls == {"platform": 1, "license": 1}
    assert api.put(path, json={"workflows": data["defaults"]}).status_code == 200
    assert api.get("/api/configs").json()["candidate"] is None
    # Only a deliberate change to advanced settings needs a new candidate.
    changed = data["defaults"]
    changed["license"]["thresholds"] = {"trial": 0.01}
    staged = api.put(path, json={"workflows": changed}).json()
    assert staged["working"] == changed and staged["active"] == data["active"]
    assert api.get("/api/configs").json()["active"]["id"] == active.id


def test_install_rebases_only_existing_edits_and_preserves_rollback(api, db_session):
    sign_in(api, db_session)
    original = ensure_active(db_session, SETTINGS)
    before = {**original.snapshot, "company_domains": ["draft.example"]}
    draft = save_snapshot(db_session, before)
    state = db_session.get_one(ConfigState, 1)
    state.candidate_id = draft.id
    db_session.flush()
    local = api.app.state.settings
    local.classification_url = "http://classifiers:8090"
    active = ensure_active(db_session, local)
    workflows = Workflows().model_dump(mode="json")
    assert active.snapshot == {**original.snapshot, "workflows": workflows}
    assert db_session.get_one(EffectiveConfig, state.candidate_id).snapshot == {
        **before,
        "workflows": workflows,
    }
    assert original.snapshot["workflows"] == Workflows.offline().model_dump(mode="json")
    assert draft.snapshot["workflows"] == original.snapshot["workflows"]
    assert ensure_active(db_session, local).id == active.id
    assert db_session.scalars(select(ConfigAudit)).one().from_config_id == original.id
    response = api.post("/api/configs/rollback", json={"effective_config_id": original.id})
    assert response.status_code == 200, response.text
    assert (
        api.get("/api/settings/classification").json()["active"] == original.snapshot["workflows"]
    )
    assert api.get("/api/configs").json()["active"]["id"] == original.id


def test_install_never_creates_a_candidate_or_enables_gmail(db_session):
    original = ensure_active(db_session, SETTINGS)
    local = Settings(_env_file=None, classification_url="http://classifiers:8090")
    gmail = local.model_copy(update={"mail_source": "gmail"})
    assert ensure_active(db_session, gmail) == original
    assert active_config(db_session).snapshot["workflows"] == Workflows.offline().model_dump(
        mode="json"
    )
    new = ensure_active(db_session, local)
    assert new.snapshot["workflows"] == Workflows().model_dump(mode="json")
    assert db_session.get_one(ConfigState, 1).candidate_id is None


def test_candidate_preserves_active_workflows_until_approval(api, db_session):
    sign_in(api, db_session)
    baseline = ensure_active(db_session, SETTINGS)
    path = "/api/settings/classification"
    data = api.get(path).json()
    assert data["active"] == data["working"] == baseline.snapshot["workflows"]
    candidate = data["defaults"]
    candidate["license"]["thresholds"] = {"trial": -0.25}
    saved = api.put(path, json={"workflows": candidate})
    assert saved.status_code == 200, saved.text
    assert saved.json()["working"] == candidate
    assert active_config(db_session).id == baseline.id
    assert baseline.snapshot["workflows"] == Workflows.offline().model_dump(mode="json")
    assert db_session.get_one(ConfigState, 1).candidate_id is not None
    candidate["license"]["renewal_cut"] = -0.4
    assert api.put(path, json={"workflows": candidate}).status_code == 422


def test_viewer_cannot_change_routing(api, db_session):
    sign_in(api, db_session, UserRole.VIEWER)
    assert api.put("/api/settings/classification", json={"workflows": None}).status_code == 403
    assert (
        api.put("/api/threads/1/license", json={"message_id": 1, "intent": "renew"}).status_code
        == 403
    )


def test_rerun_never_dispatches_even_when_applied(db_session, active, models):
    models.platform, models.automatic = "inquiry", False
    (tid,) = prepare(db_session, quote())
    (proposal,) = reprocess_range(
        db_session,
        start=START,
        end=END,
        client=FakeLLM(),
        effective=active,
    )
    assert proposal.proposed["predictions"]["license"]["code"] == "trial"
    assert proposal.proposed["predictions"]["platform"]["code"] == "inquiry"
    assert proposal.proposed["category"] == "free_trial_new"
    assert proposal.proposed["confidence"] is None
    apply_proposal(db_session, proposal.id)
    assert thread_detail(db_session, tid).platform.original_code == "inquiry"
    assert not thread_detail(db_session, tid).needs_review
    assert tid not in queued_thread_ids(db_session)
    assert classification(db_session, tid).platform_result["model"] == Platform().models[0].version
    assert db_session.get(LicenseDecision, tid) is None
    assert tasks(db_session) == []
    platform, license_result = prediction_history(db_session, tid)
    assert platform.source == license_result.source == "reprocess"
    assert platform.predicted_category == "inquiry" and platform.confidence == 0.8
    assert license_result.predicted_category == "trial"


@pytest.mark.parametrize(
    ("score", "status"), [(-0.5001, "review"), (-0.5, "pending"), (1.5, "pending")]
)
def test_extra_raw_score_gate(db_session, models, score, status):
    models.score = score
    snapshot = working_snapshot(db_session, SETTINGS)
    snapshot["workflows"] = Workflows(license=License(thresholds={"trial": -0.5})).model_dump(
        mode="json"
    )
    (tid,) = prepare(db_session, quote())
    run(db_session, save_snapshot(db_session, snapshot))
    assert db_session.get_one(LicenseDecision, tid).status == status


def test_config_rejects_invalid_strategies_and_prompts():
    with pytest.raises(ValidationError):
        Model(provider="llm", version="test", prompt="测试")
    with pytest.raises(ValidationError):
        Platform(strategy="vote")
    with pytest.raises(ValidationError):
        License(specialist_cut=1)


def test_switch_and_rollback_preserve_offline_snapshot(api, db_session):
    from tests.test_activation import _runs

    sign_in(api, db_session)
    baseline = working_snapshot(db_session, SETTINGS)
    original = save_snapshot(db_session, baseline)
    db_session.add(ConfigState(id=1, active_id=original.id))
    db_session.flush()
    path = "/api/settings/classification"
    settings = api.get(path).json()
    assert api.put(path, json={"workflows": settings["defaults"]}).status_code == 200
    candidate = api.get("/api/configs").json()["candidate"]
    assert candidate["snapshot"]["model"] == baseline["model"]
    before, after = _runs(db_session, original.id, candidate["id"])
    payload = {"baseline_run_id": before.id, "candidate_run_id": after.id}
    assert api.post("/api/configs/activate", json=payload).status_code == 409
    signed = api.post("/api/configs/activate", json={**payload, "signature": "Synthetic test only"})
    assert signed.status_code == 200, signed.text
    assert api.get(path).json()["active"] == settings["defaults"]
    restored = api.post("/api/configs/rollback", json={"effective_config_id": original.id})
    assert restored.status_code == 200
    assert restored.json()["active"]["content_hash"] == original.content_hash
    assert api.get(path).json() == settings


def test_evaluation_records_both_models_without_queue(api, db_session, active, models):
    from app.learning.batch import BatchLimits
    from app.learning.eval_cases import run_evaluation
    from app.models import EvalResult
    from tests.test_annotation_confirmations import confirm, new_annotation

    models.platform = "inquiry"
    sign_in(api, db_session)
    annotation = new_annotation(api, db_session, key="eval")
    prepare(db_session, reply("<later@x>", at(3, 11), "<eval@x>", body_text="Please send a trial"))
    confirmation = confirm(api, annotation, "eval")
    job = run_evaluation(
        db_session, client=FakeLLM(), effective=active, limits=BatchLimits(10, 1, 1024)
    )
    assert job.status == "succeeded"
    row = db_session.scalars(select(EvalResult)).one()
    assert row.predicted_category == "free_trial_new"
    assert row.predictions["platform"]["code"] == "inquiry"
    assert row.predictions["platform"]["model"] == Platform().models[0].version
    assert row.predictions["license"]["scores"]["trial"] == 1.4
    platform, license_result = prediction_history(db_session, annotation["thread_id"])
    assert platform.predicted_category == "inquiry" and platform.confidence == 0.8
    assert license_result.predicted_category == "trial" and license_result.confidence is None
    for item in (platform, license_result):
        assert item.source == "eval" and item.batch_job_id == job.id
        assert item.message_id is None and item.confirmation_id == confirmation["id"]
        assert item.effective_config_id == active.id
    assert models.inputs["license"]["input"]["replies"] == ["Please send a trial"]
    assert db_session.scalar(select(LicenseDecision)) is None
    assert not tasks(db_session)


def test_failed_evaluation_keeps_predictions_without_publishing_scores(
    api, db_session, active, models
):
    from app.learning.batch import BatchLimits
    from app.learning.eval_cases import run_evaluation
    from tests.test_annotation_confirmations import confirm, new_annotation

    class OfflineSummary(FakeLLM):
        def classify(self, *args, **kwargs):
            raise LLMError("unavailable")

    sign_in(api, db_session)
    annotation = new_annotation(api, db_session)
    confirm(api, annotation, "eval")
    job = run_evaluation(
        db_session, client=OfflineSummary(), effective=active, limits=BatchLimits(10, 1, 1024)
    )
    assert job.status == "failed" and job.eval_run_id is None
    rows = prediction_history(db_session, annotation["thread_id"])
    assert [p.workflow for p in rows] == ["platform", "license"]
    assert all(p.batch_job_id == job.id for p in rows)
    assert not tasks(db_session)


def test_fallback_records_actual_model_and_honors_language(db_session, models, monkeypatch):
    from app.llm import LLMResponse

    class DistributionClient(FakeLLM):
        def classify(self, request, **kwargs):
            if not kwargs.get("decision"):
                assert request.processing_config["model"]["llm_model"] == "backup"
                assert (
                    request.processing_config["pipeline"]["prompt_rules"]["instructions"]
                    == "Choose a request."
                )
                assert all(c.code in LICENSE_LABELS for c in request.categories)
                return LLMResponse(
                    content={"scores": {k: float(k == "trial") for k in LICENSE_LABELS}},
                    model="served-2",
                )
            return super().classify(request, **kwargs)

    snapshot = working_snapshot(db_session, SETTINGS)
    primary = Model(provider="gliner", version="english", languages=("en",))
    backup = Model(provider="llm", version="backup", prompt="Choose a request.")
    snapshot["workflows"] = Workflows(
        license=License(strategy="fallback", models=(primary, backup))
    ).model_dump(mode="json")
    (tid,) = prepare(db_session, quote(body_text="请提供试用授权。"))
    report = run(db_session, save_snapshot(db_session, snapshot), client=DistributionClient())
    assert report.license_failed == 0
    info = thread_detail(db_session, tid).license
    assert info.model == "served-2" and info.status == "pending"
    assert prediction_history(db_session, tid)[-1].model_version == "served-2"
    assert models.calls == {"platform": 1}


@pytest.mark.parametrize(
    ("strategy", "choices", "reason"),
    [
        ("vote", ["renew", "trial", "activation"], "no_majority"),
        ("top3", ["trial", "activation"], "top3_disagreement"),
        ("vote", ["renew", "trial", "trial"], None),
    ],
)
def test_vote_and_shortlist_only_consult_the_license_line(
    db_session, monkeypatch, models, strategy, choices, reason
):
    observed = []

    def local(task, version, **payload):
        if task != "gliner":
            return models(task, version, **payload)
        labels = payload["labels"]
        observed.append(list(labels))
        return {"scores": {k: 0.95 if k == choices[int(version)] else 0.1 for k in labels}}

    monkeypatch.setattr(inference, "_local", local)
    specs = tuple(Model(provider="gliner", version=str(i)) for i in range(len(choices)))
    snapshot = working_snapshot(db_session, SETTINGS)
    snapshot["workflows"] = Workflows(license=License(strategy=strategy, models=specs)).model_dump(
        mode="json"
    )
    (tid,) = prepare(db_session, quote())
    run(db_session, save_snapshot(db_session, snapshot))
    detail = thread_detail(db_session, tid)
    assert detail.category == "demo"
    assert detail.license.reasons == ([reason] if reason else [])
    assert len(tasks(db_session)) == int(reason is None)
    assert all(set(codes) <= set(LICENSE_LABELS) for codes in observed)
    if strategy == "top3":
        assert len(observed[1]) == 3
    if not reason:
        assert detail.license.model == "1" and detail.license.intent == "trial"
