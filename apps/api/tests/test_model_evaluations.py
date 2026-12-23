"""End-to-end console jobs with synthetic mail and a version-aware local classifier."""

from collections import Counter
from datetime import UTC, datetime
from hashlib import sha256

import pytest
from sqlalchemy import select, update
from sqlalchemy.exc import IntegrityError

from app.admin import model_bundles
from app.learning.model_evaluations import interrupt_abandoned
from app.learning.model_scoring import Decision, score
from app.llm import ClassifierError
from app.models import (
    Classification,
    ContentRestriction,
    EvalCase,
    EvalRun,
    LicenseTask,
    LLMUsage,
    ModelBundle,
    ModelEvaluation,
    ModelEvaluationItem,
    ModelPrediction,
    TrainingExport,
)
from app.models.enums import UserRole
from app.pipeline import inference
from tests.api_utils import sign_in
from tests.test_historical_import import add_mail, archive, count, item, load
from tests.test_improvement_center import Runner, error_code, ok
from tests.test_training_exports import export
from tests.test_workflows import Models

BUNDLES = "/api/model-bundles"
JOBS = "/api/model-evaluations"


@pytest.fixture
def admin(api, db_session, configured):
    shared = "Hold out a shared customer input from all training exports."
    rows = [
        (shared, False, "demo", 2),
        (shared, False, "inquiry", None),
        (shared, True, "renew", None),
        ("Second held case", False, "inquiry", 3),
        ("Internal only", False, "unclassified", 4),
        ("Train on this text", False, "invoice_new", None),
        ("Release the old device.", True, "reset", None),
    ]
    ids = []
    labels = []
    for n, (body, positive, code, held) in enumerate(rows, 2):
        ids.append(add_mail(db_session, n, body, internal=n == 6))
        labels.append(item(n, positive, code, held=held))
    load(db_session, archive(*labels))
    db_session.commit()
    return ids, *configured


@pytest.fixture
def configured(app, api, db_session, tmp_path, monkeypatch):
    sign_in(api, db_session)
    app.state.settings.model_bundle_dir = tmp_path
    app.state.settings.classification_url = "http://local-classifier"
    app.state.job_runner = Runner(db_session, defer=True)
    models = Models()
    calls = []

    def fake(task, version, **payload):
        assert payload["endpoint"] == "http://local-classifier"
        assert payload["registered"] is True
        assert task in {"platform", "license"}
        doc = payload["input"]
        calls.append((task, version, doc["subject"]))
        result = models(task, version, **payload)
        if task == "platform":
            result["first_automatic"] = False
        return result

    def inspect(upload, line, endpoint):
        assert upload.path.read_bytes().startswith(b"test-")
        return model_bundles.Signature(task=line, schema=1, settings="a" * 64, training_sha256=None)

    monkeypatch.setattr(inference, "_local", fake)
    monkeypatch.setattr(model_bundles, "inspect_upload", inspect)
    return app.state.job_runner, models, calls


def upload(api, line="platform", data=None, batch=None, **params):
    if batch is None:
        batch, _ = export(api, line)
    return api.post(
        BUNDLES,
        params={
            "business_line": line,
            "training_export_id": batch,
            "trained_at": datetime.now(UTC).isoformat(),
            **params,
        },
        content=data if data is not None else f"test-{line}".encode(),
    )


def register(api, line="platform", data=None):
    return ok(upload(api, line, data), 201)


def start(api, bundle, **params):
    return api.post(
        JOBS, json={"business_line": bundle["business_line"], "bundle_id": bundle["id"], **params}
    )


def estimate(api, line="platform"):
    return ok(api.get(f"{JOBS}/estimate", params={"business_line": line}))


def test_registration_pins_export_hash_and_cleans_staging(api, admin, tmp_path, db_session):
    batch, data = export(api)
    content = b"test-file"
    digest = sha256(content).hexdigest()
    assert error_code(upload(api, "license", batch=batch), 422) == "bundle_batch_mismatch"
    assert error_code(upload(api, data=b"", batch=batch), 422) == "invalid_bundle"
    assert (
        error_code(upload(api, batch=batch, expected_sha256="0" * 64), 422)
        == "bundle_hash_mismatch"
    )
    assert not list(tmp_path.iterdir())
    bundle = ok(upload(api, batch=batch, data=content, expected_sha256=digest), 201)
    assert bundle["data_version"] == sha256(data).hexdigest()
    assert not bundle["training_verified"] and bundle["sha256"] == digest
    assert bundle["size_bytes"] == len(content) and bundle["training_export_id"] == batch
    assert error_code(upload(api, data=content, batch=batch), 409) == "bundle_registered"
    path = tmp_path / f"{digest}.npz"
    assert list(tmp_path.iterdir()) == [path] and path.read_bytes() == content
    assert ok(api.get(BUNDLES, params={"business_line": "license"}))["total"] == 0
    assert ok(api.get(BUNDLES, params={"business_line": "platform"}))["items"] == [bundle]
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(update(ModelBundle).values(sha256="c" * 64))


@pytest.mark.parametrize("line, total, eligible", [("platform", 3, 2), ("license", 5, 4)])
def test_membership_progress_complete_report_and_no_gate(
    api, db_session, admin, line, total, eligible
):
    ids, runner, _, calls = admin
    bundle = register(api, line)
    preview = estimate(api, line)
    assert preview["total"] == total and preview["eligible"] == eligible
    assert preview["exclusions"] == {"missing": 1}
    assert preview["batch_size"] == 50 and preview["concurrency"] == 1
    result = ok(
        start(api, bundle, batch_size=2, concurrency=3, dataset_version=preview["dataset_version"]),
        202,
    )
    url = f"{JOBS}/{result['id']}"
    assert result["status"] == "running" and result["percentage"] == 0
    assert result["total_batches"] == eligible // 2
    assert ok(api.get(url))["report"] is None
    assert error_code(start(api, bundle), 409) == "evaluation_running"
    runner.run()
    detail = ok(api.get(url))
    assert detail["status"] == "completed", detail
    assert detail["percentage"] == 100
    assert detail["completed"] == detail["eligible"] == eligible
    assert [b["completed"] for b in detail["batches"]] == [2] * (eligible // 2)
    assert len(calls) == eligible and {(t, v) for t, v, _ in calls} == {(line, bundle["sha256"])}
    report = detail["report"]
    assert report["count"] == eligible
    if line == "license":
        assert report["false_dispatch"] == 3 and report["wrong_class"] == 1
        assert report["confusion"]["renew"]["trial"] == 1
    else:
        assert report["first"]["business_coverage"] == 0
        assert report["latest"]["business_coverage"] == 1
        assert report["latest"]["full_per_class"]["demo"]["f1"] == 2 / 3
    rows = ok(api.get(f"{url}/items"))["items"]
    assert len(rows) == total and rows[-1]["thread_id"] == ids[4]
    assert rows[-1]["exclusion"] == "missing" and rows[-1]["prediction_id"] is None
    assert all(row["model_version"] == bundle["sha256"] for row in rows[:-1])
    assert count(db_session, ModelPrediction) == eligible
    for table in (Classification, LicenseTask, LLMUsage, EvalRun):
        assert count(db_session, table) == 0
    assert error_code(api.post(f"{url}/resume"), 409) == "evaluation_not_resumable"
    assert error_code(api.post(f"{url}/cancel"), 409) == "evaluation_not_running"
    assert "Hold out" not in api.get(url).text
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(update(ModelEvaluationItem).values(expected="demo"))
    with pytest.raises(IntegrityError), db_session.begin_nested():
        db_session.execute(update(ModelEvaluation).values(completed=0))


def test_failure_successful_siblings_and_idempotent_resume(api, admin, db_session, monkeypatch):
    _, runner, _, calls = admin
    original = inference._local
    fail = True

    def unreliable(*args, **payload):
        prediction = original(*args, **payload)
        if fail and payload["input"]["subject"] == "Request 3":
            raise ClassifierError("wrong_model")
        return prediction

    monkeypatch.setattr(inference, "_local", unreliable)
    bundle = register(api, "license")
    result = ok(start(api, bundle, batch_size=3, concurrency=3), 202)
    url = f"{JOBS}/{result['id']}"
    runner.run()
    partial = ok(api.get(url))
    assert partial["status"] == "failed" and partial["reason"] == "wrong_model"
    assert partial["completed"] == 2 and partial["report"] is None
    assert partial["percentage"] == 50 and partial["batches"][0]["failed"] == 1
    assert ok(api.get(url + "/items?outcome=failed"))["items"][0]["position"] == 2
    assert count(db_session, ModelPrediction) == 2
    fail = False
    ok(api.post(url + "/resume"), 202)
    assert error_code(api.post(url + "/resume"), 409) == "evaluation_not_resumable"
    runner.run()
    done = ok(api.get(url))
    assert done["status"] == "completed" and done["attempt"] == 2
    assert done["report"]["count"] == 4 and done["dataset_version"] == result["dataset_version"]
    assert done["batches"][-1]["total"] == 1 and done["batches"][0]["failed"] == 0
    assert count(db_session, ModelPrediction) == 4
    assert Counter(doc for _, _, doc in calls) == {
        "Request 2": 1,
        "Request 3": 2,
        "Request 4": 1,
        "Request 5": 1,
    }


def seed_full_cohorts(db_session):
    labels = []
    # The short last batch has a different class distribution. A mean of
    # per-batch scores cannot give the whole-population F1 below.
    for i in range(678):
        positive = i >= 492
        code = ("trial" if i < 650 else "renew") if positive else ("demo" if i < 450 else "inquiry")
        # License positives are connected peers of explicit platform holdouts.
        add_mail(db_session, i + 2, f"Held customer request number {i % 492}.")
        labels.append(item(i + 2, positive, code, held=None if positive else i + 2))
    for n, code in [(680, "invoice_new"), (681, "reset")]:
        add_mail(db_session, n, f"Separate training example for {code}.")
        labels.append(item(n, code == "reset", code))
    load(db_session, archive(*labels))
    db_session.commit()


def test_full_cohorts_use_every_prediction_once_including_partial_final_batches(
    api, db_session, configured
):
    runner, _, calls = configured
    seed_full_cohorts(db_session)
    for line, total, sizes in [
        ("platform", 492, [50] * 9 + [42]),
        ("license", 678, [50] * 13 + [28]),
    ]:
        job = ok(start(api, register(api, line), concurrency=25), 202)
        assert job["eligible"] == total
        runner.run()
        result = ok(api.get(f"{JOBS}/{job['id']}"))
        assert result["status"] == "completed", result["reason"]
        assert result["total_batches"] == result["current_batch"] == len(sizes)
        assert [batch["completed"] for batch in result["batches"]] == sizes
        report = result["report"]
        assert report["count"] == result["completed"] == total
        if line == "platform":
            expected = ["demo"] * 450 + ["inquiry"] * 42
            decisions = [Decision(code, "demo", True, "inquiry", False, 0) for code in expected]
            first, latest = report["first"], report["latest"]
            assert first["business_coverage"] == 0 and latest["business_coverage"] == 1
            assert first["confusion"]["demo"]["inquiry"] == 450
            assert latest["confusion"]["inquiry"]["demo"] == 42
            assert latest["automatic_per_class"]["demo"]["f1"] == 900 / (450 + 492)
            assert latest["full_per_class"]["demo"]["f1"] == 900 / (450 + 492)
        else:
            expected = ["unclassified"] * 492 + ["trial"] * 158 + ["renew"] * 28
            decisions = [Decision(code, "trial", True) for code in expected]
            assert report["correct_dispatch"] == 158 and report["wrong_class"] == 28
            assert report["false_dispatch"] == 492 and report["missed"] == 0
            assert report["confusion"]["renew"]["trial"] == 28
            assert report["macro_f1"] == 316 / (158 + 678) / 4
        assert report == score(line, decisions)
    assert len(calls) == count(db_session, ModelPrediction) == 492 + 678
    assert count(db_session, LicenseTask) == 0


def test_cancel_restart_stale_runners_and_fixed_inputs(api, admin, db_session):
    ids, runner, _, calls = admin
    bundle = register(api)
    job = ok(start(api, bundle, batch_size=1), 202)
    url = f"{JOBS}/{job['id']}"
    assert ok(api.post(url + "/cancel"))["status"] == "cancelled"
    assert ok(api.get(url))["report"] is None
    ok(api.post(url + "/resume"), 202)
    interrupt_abandoned(db_session)
    db_session.commit()
    assert ok(api.get(url))["status"] == "interrupted"
    ok(api.post(url + "/resume"), 202)
    # Both abandoned attempts remain queued in this test. Neither can run under the new attempt.
    db_session.add(ContentRestriction(target="thread", value=str(ids[3])))
    db_session.commit()
    runner.run()
    detail = ok(api.get(url))
    assert detail["attempt"] == 3 and detail["reason"] == "content_restricted"
    assert detail["completed"] == 1 and detail["current_batch"] == 2
    assert len(calls) == 1 and detail["report"] is None
    assert estimate(api)["dataset_version"] != job["dataset_version"]
    assert (
        error_code(start(api, bundle, dataset_version=job["dataset_version"]), 409)
        == "evaluation_dataset_changed"
    )
    db_session.delete(db_session.scalar(select(ContentRestriction)))
    case = db_session.scalar(select(EvalCase).where(EvalCase.thread_id == ids[3]))
    case.text = "Changed input"
    db_session.commit()
    ok(api.post(url + "/resume"), 202)
    runner.run()
    failed = ok(api.get(url))
    assert failed["reason"] == "evaluation_input_changed" and len(calls) == 1
    assert failed["dataset_version"] == job["dataset_version"]
    case.text = "Second held case"
    db_session.commit()
    ok(api.post(url + "/resume"), 202)
    runner.run()
    assert ok(api.get(url))["report"]["count"] == len(calls) == 2
    assert count(db_session, ModelPrediction) == 2


def test_multiple_versions_same_data_and_rerun(api, admin):
    _, runner, _, calls = admin
    one = register(api)
    two = register(api, data=b"test-second")
    runs = [ok(start(api, bundle), 202) for bundle in (one, two)]
    runner.run()
    runs.append(ok(start(api, one), 202))
    runner.run()
    reports = [ok(api.get(f"{JOBS}/{job['id']}"))["report"] for job in runs]
    assert len({job["dataset_version"] for job in runs}) == 1
    assert reports[0] == reports[1] == reports[2]
    assert Counter(version for _, version, _ in calls) == {one["sha256"]: 4, two["sha256"]: 2}
    page = ok(
        api.get(JOBS, params={"business_line": "platform", "bundle_id": one["id"], "page_size": 1})
    )
    assert page["total"] == 2 and page["items"][0]["id"] == runs[-1]["id"]
    assert "report" not in page["items"][0]


def test_bad_batch_zero_cases_and_unavailable_classifier(api, admin, app, db_session):
    ids, _, _, calls = admin
    bundle = register(api)
    assert (
        error_code(start(api, bundle, business_line="license"), 422) == "evaluation_bundle_mismatch"
    )
    for bad in ({"concurrency": 33}, {"batch_size": 0}, {"batch_size": 1001}, {"ignored": True}):
        assert start(api, bundle, **bad).status_code == 422
    db_session.add_all([ContentRestriction(target="thread", value=str(ids[n])) for n in (0, 3)])
    db_session.commit()
    assert estimate(api)["exclusions"] == {"restricted": 2, "missing": 1}
    assert error_code(start(api, bundle), 409) == "no_evaluation_examples"
    assert count(db_session, ModelEvaluation) == 0 and not calls
    app.state.settings.classification_url = ""
    assert not estimate(api)["classifier_configured"]
    assert error_code(start(api, bundle), 409) == "classifier_unavailable"


@pytest.mark.parametrize("role", [UserRole.VIEWER, UserRole.ANNOTATOR])
def test_non_admin_has_no_model_access(api, db_session, role):
    sign_in(api, db_session, role)
    for path in [BUNDLES, JOBS, JOBS + "/estimate", JOBS + "/1", JOBS + "/1/items"]:
        assert api.get(path, params={"business_line": "license"}).status_code == 403
    for path in [BUNDLES, JOBS, JOBS + "/1/cancel", JOBS + "/1/resume"]:
        assert api.post(path, json={}).status_code == 403


def test_embedded_training_source_and_upload_limit(api, admin, db_session, monkeypatch, tmp_path):
    batch, _ = export(api)
    version = db_session.get_one(TrainingExport, batch).data_version

    def inspect(upload, line, endpoint):
        return model_bundles.Signature(
            task=line, schema=1, settings="c" * 64, training_sha256=version
        )

    monkeypatch.setattr(model_bundles, "inspect_upload", inspect)
    assert ok(upload(api, batch=batch), 201)["training_verified"]
    version = "d" * 64
    assert error_code(upload(api, batch=batch, data=b"test-new"), 422) == "bundle_data_mismatch"
    monkeypatch.setattr(model_bundles, "MAX_UPLOAD", 2)
    assert error_code(upload(api, batch=batch), 413) == "bundle_too_large"
    assert not list(tmp_path.glob("*.upload"))
