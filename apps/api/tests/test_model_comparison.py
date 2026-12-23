"""Model comparison is reproducible, read-only, and separate from the release gate."""

import pytest
from sqlalchemy import select

from app.learning.eval_cases import save_license_report
from app.learning.history import BATCH
from app.llm import FakeLLM
from app.models import (
    Classification,
    ContentRestriction,
    EvalCase,
    EvalLicenseReport,
    EvalResult,
    EvalRun,
    HistoricalImport,
    LicenseTask,
    LLMUsage,
    ModelBundle,
    ModelEvaluation,
    ModelPrediction,
)
from app.models.enums import UserRole
from app.pipeline import inference
from app.pipeline.workflow_config import LICENSE_BUNDLE, PLATFORM_BUNDLE
from tests import test_model_evaluations as fixtures
from tests.api_utils import sign_in
from tests.test_historical_import import count
from tests.test_improvement_center import error_code, ok
from tests.test_model_evaluations import (
    JOBS,
    estimate,
    register,
    start,
)

DEPLOY = "/api/model-deployments"
admin = fixtures.admin
configured = fixtures.configured
GATE = "/api/evaluations"


def finish(api, runner, bundle, **params):
    job = ok(start(api, bundle, **params), 202)
    runner.run()
    result = ok(api.get(f"{JOBS}/{job['id']}"))
    assert result["status"] == "completed", result
    return result


def test_live_schemes_match_by_line_and_exact_hash(api, db_session, admin):
    _, _, _, calls = admin
    before = ok(api.get(DEPLOY))
    assert not before["bundles"] and not before["baselines"]
    assert before["active"]["workflows"]["platform"]["models"][0]["version"] == PLATFORM_BUNDLE
    base = {"kind": "historical_cross_validation", "folds": 5}
    batch = db_session.get_one(HistoricalImport, BATCH)
    for digest, lines in [
        (PLATFORM_BUNDLE[:-1] + "0", ["license"]),
        (LICENSE_BUNDLE, ["license"]),
        (PLATFORM_BUNDLE, ["license", "platform"]),
    ]:
        batch.baselines = {
            "platform": {**base, "model_sha256": digest},
            "license": {**base, "model_sha256": LICENSE_BUNDLE},
        }
        db_session.flush()
        response = ok(api.get(DEPLOY))
        assert sorted(response["baselines"]) == lines
        assert before["active"] == response["active"]
    assert calls == []
    assert not count(db_session, ModelBundle) and not count(db_session, ModelEvaluation)


@pytest.mark.parametrize("line", ["license", "platform"])
def test_score_drill_down_and_versions(api, db_session, admin, line):
    ids, runner, _, _ = admin
    bundle = register(api, line)
    run = ok(start(api, bundle), 202)
    path = f"{JOBS}/{run['id']}/cases"
    versions = f"{JOBS}/versions?business_line={line}"
    assert error_code(api.get(path), 409) == "evaluation_incomplete"
    assert ok(api.get(versions)) == []
    runner.run()
    full = ok(api.get(f"{JOBS}/{run['id']}"))
    assert ok(api.get(versions))[0]["scoring_version"] == full["scoring_version"]
    rows = ok(api.get(path))
    assert rows["total"] == run["eligible"]
    assert all(r["readable"] and r["subject"] and r["scores"] for r in rows["items"])
    report = full["report"]
    if line == "license":
        for result in ("correct_dispatch", "wrong_class", "false_dispatch", "missed"):
            assert ok(api.get(path, params={"result": result}))["total"] == report[result]
        assert ok(api.get(path + "?expected=renew&predicted=trial"))["total"] == 1
        assert api.get(path + "?mode=full").status_code == 422
    else:
        assert ok(api.get(path + "?stage=first&mode=automatic"))["total"] == 0
        first = ok(api.get(path + "?stage=first&mode=full&predicted=unclassified"))
        assert first["total"] == 2
        assert all(r["raw"] == "inquiry" and r["scores"] is None for r in first["items"])
        assert ok(api.get(path + "?result=incorrect"))["total"] == 1
        assert api.get(path + "?result=missed").status_code == 422
        for stage in ("first", "latest"):
            for mode, field in (("raw", "confusion"), ("full", "full_confusion")):
                for expected, row in report[stage][field].items():
                    for predicted, n in row.items():
                        if n:
                            params = dict(
                                stage=stage, mode=mode, expected=expected, predicted=predicted
                            )
                            assert ok(api.get(path, params=params))["total"] == n
    again = finish(api, runner, bundle, source_id=run["id"], dataset_version=run["dataset_version"])
    second = register(api, line, b"test-other")
    other = finish(api, runner, second)
    assert [v["id"] for v in ok(api.get(versions))] == [again["id"], other["id"]]
    db_session.add(ContentRestriction(target="thread", value=str(ids[0])))
    db_session.flush()
    result = ok(api.get(path))
    assert result["total"] == run["eligible"]
    hidden = next(r for r in result["items"] if r["thread_id"] == ids[0])
    assert not hidden["readable"] and hidden["subject"] is None
    assert error_code(start(api, second, source_id=run["id"]), 409) == "evaluation_dataset_changed"
    assert estimate(api, line)["dataset_version"] != run["dataset_version"]


def test_joint_report_replays_policy_without_new_calls(api, db_session, admin, monkeypatch):
    ids, runner, models, calls = admin
    active = ok(api.get(DEPLOY))["active"]
    models.platform = "inquiry"
    models.license = "trial"
    original = inference._local

    def with_first(task, version, **kwargs):
        response = original(task, version, **kwargs)
        if task == "platform":
            assert kwargs["include_first_scores"] is True
            response["first_scores"] = {k: float(k == "demo") for k in response["scores"]}
        return response

    monkeypatch.setattr(inference, "_local", with_first)
    platform = finish(api, runner, register(api))
    other = finish(api, runner, register(api, "license"))
    path = f"{JOBS}/{platform['id']}"
    first = ok(api.get(path + "/cases?stage=first"))["items"][0]
    assert first["scores"]["demo"] == 1
    params = dict(config_id=active["id"], license_id=other["id"])
    result = ok(api.get(path + "/coordination", params=params))
    report = result["report"]
    assert report["count"] == 2 and report["changed"] == 2 and report["regressed"] == 1
    assert report["confusion"]["inquiry"]["free_trial_new"] == 1
    pair = dict(
        **params, manifest=result["manifest"], expected="inquiry", predicted="free_trial_new"
    )
    cases = ok(api.get(path + "/cases", params=pair))
    assert cases["total"] == 1
    assert cases["items"][0]["license_code"] == "trial"
    assert cases["items"][0]["before"] == "inquiry"
    db_session.add(ContentRestriction(target="thread", value=str(ids[0])))
    db_session.flush()
    assert error_code(api.get(path + "/cases", params=pair), 409) == "evaluation_dataset_changed"
    changed = ok(api.get(path + "/coordination", params=params))
    assert changed["exclusions"] == {"unavailable": 1} and changed["report"]["count"] == 1
    assert count(db_session, ModelPrediction) == len(calls) == 6
    for table in (EvalRun, LLMUsage, LicenseTask, Classification):
        assert not count(db_session, table)


@pytest.mark.parametrize("line", ["platform", "license"])
def test_switch_is_gated_and_rollback_restores_both_workflows(
    api, db_session, app, admin, monkeypatch, line, tmp_path
):
    _, runner, models, _ = admin
    before = ok(api.get(DEPLOY))["active"]
    bundle = register(api, line)
    job = ok(start(api, bundle), 202)
    body = dict(business_line=line, active_id=before["id"], evaluation_id=job["id"])
    candidate = DEPLOY + "/candidate"
    assert error_code(api.post(candidate, json=body), 409) == "evaluation_incomplete"
    runner.run()
    proposed = ok(api.post(candidate, json=body), 201)
    other = "license" if line == "platform" else "platform"
    assert before["workflows"][other] == proposed["workflows"][other]
    target = proposed["workflows"][line]["models"][0]
    assert target["version"] == bundle["sha256"] and target["registered"] is True
    assert error_code(api.post(candidate, json=body), 409) == "deployment_pending"
    assert ok(api.get(DEPLOY))["active"] == before
    assert (
        api.post("/api/configs/rollback", json={"effective_config_id": proposed["id"]}).status_code
        == 409
    )
    app.state.settings.batch_size = 1
    payloads = []

    def classify(task, version, **kwargs):
        payloads.append((task, version, kwargs["registered"]))
        return models(task, version, **kwargs)

    monkeypatch.setattr(inference, "_local", classify)
    for which, config in (("active", before), ("candidate", proposed)):
        assert not ok(api.get(GATE + "/estimate", params={"target": which}))["allowed"]
        request = dict(target=which, multiple_batches=True, effective_config_id=config["id"])
        plan = ok(api.get(GATE + "/estimate", params=request))
        assert plan["allowed"] and plan["uses_token_budget"] is False
        result = ok(api.post(GATE, json=request), 202)
        assert result["params"]["batch_size"] == 1
        runner.run()
        batch = ok(api.get("/api/batch-jobs/" + str(result["id"])))
        assert batch["status"] == "succeeded" and batch["processed_count"] == 4
        assert plan["platform_cases"] == 2 and plan["license_cases"] == plan["conversations"] == 4
    assert (line, bundle["sha256"], True) in payloads
    assert all(not registered for task, _, registered in payloads if task == other)
    compare = ok(api.get(GATE + "/comparison"))
    for side in ("baseline", "proposed"):
        assert compare[side]["case_count"] == 2
        report = compare[side]["license_report"]
        assert report["count"] == 4 and report["shared_count"] == 2
        assert not report["supplemented"]
        assert sum(sum(row.values()) for row in report["confusion"].values()) == 4
    assert (
        compare["baseline"]["license_report"]["dataset_version"]
        == compare["proposed"]["license_report"]["dataset_version"]
    )
    assert compare["gate"]["status"] == "needs_signature"
    activate = {
        "baseline_run_id": compare["baseline"]["id"],
        "candidate_run_id": compare["proposed"]["id"],
    }
    assert api.post("/api/configs/activate", json=activate).status_code == 409
    activate["signature"] = "Reviewed both runs"
    path = tmp_path / (bundle["sha256"] + ".npz")
    content = path.read_bytes()
    path.write_bytes(b"changed")
    assert (
        error_code(api.post("/api/configs/activate", json=activate), 409)
        == "deployment_bundle_unavailable"
    )
    path.write_bytes(content)
    ok(api.post("/api/configs/activate", json=activate))
    deployed = ok(api.get(DEPLOY))
    assert deployed["active"] == proposed
    assert deployed["previous"] == before and deployed["previous_line"] == line
    assert error_code(api.post(candidate, json=body), 409) == "deployment_changed"
    rollback = {"active_id": proposed["id"], "effective_config_id": before["id"]}
    assert (
        ok(api.post("/api/configs/rollback", json=rollback))["active"]["content_hash"]
        == before["content_hash"]
    )
    restored = ok(api.get(DEPLOY))
    assert restored["active"] == before and not restored["candidate"]
    assert api.post("/api/configs/rollback", json=rollback).status_code == 409


def test_gate_reuses_shared_license_predictions_and_scores_the_full_cohort(
    api, db_session, admin, monkeypatch
):
    _, runner, models, _ = admin
    monkeypatch.setattr(inference, "_local", models)
    summaries = []
    classify = FakeLLM.classify

    def track(self, request, **kwargs):
        summaries.append(request.thread_key)
        return classify(self, request, **kwargs)

    monkeypatch.setattr(FakeLLM, "classify", track)
    body = dict(target="active", multiple_batches=True)
    request = ok(api.post(GATE, json=body), 202)
    runner.run()
    job = ok(api.get(f"/api/batch-jobs/{request['id']}"))
    assert job["processed_count"] == job["estimated_count"] == 4
    assert models.calls == {"platform": 2, "license": 4}
    assert len(summaries) == 2
    run = ok(api.get(GATE + "/comparison"))["baseline"]
    assert run == ok(api.get(GATE))["items"][0]
    assert run["case_count"] == count(db_session, EvalResult) == 2
    assert count(db_session, ModelPrediction) == 6
    report = run["license_report"]
    assert report["license"] == report["wrong_class"] == 1
    assert report["confusion"]["renew"]["trial"] == 1
    assert report["confusion"]["unclassified"]["trial"] == report["false_dispatch"] == 3
    assert report["macro_f1"] == 0
    assert report["missed"] == report["correct_dispatch"] == 0
    assert count(db_session, EvalLicenseReport) == 1
    for table in (Classification, LicenseTask, LLMUsage, ModelEvaluation):
        assert not count(db_session, table)

    # A historical cross-validation result is context only, for its exact bundle.
    history = db_session.get_one(HistoricalImport, BATCH)
    assert ok(api.get(GATE + "/comparison"))["license_reference"] is None
    record = {
        "kind": "historical_cross_validation",
        "method": "stratified",
        "folds": 5,
        "model_sha256": LICENSE_BUNDLE,
        "metrics": {"count": 101, "macro_f1": 0.81},
    }
    history.baselines = {"license": record}
    db_session.flush()
    result = ok(api.get(GATE + "/comparison"))
    assert result["baseline"] == run
    assert result["license_reference"] == {
        "config_ids": [run["effective_config_id"]],
        "count": 101,
        "folds": 5,
        "macro_f1": 0.81,
    }
    history.baselines = {"license": {**record, "model_sha256": "1" * 64}}
    db_session.flush()
    assert ok(api.get(GATE + "/comparison"))["license_reference"] is None


def test_combined_run_counts_shared_inputs_once_across_all_fourteen_batches(
    api, db_session, configured, app, monkeypatch
):
    from app.learning import batch

    runner, models, _ = configured
    fixtures.seed_full_cohorts(db_session)
    app.state.settings.batch_size = 50
    app.state.settings.batch_concurrency = 16
    monkeypatch.setattr(inference, "_local", models)
    waves = []
    call_wave = batch._call_wave

    def track(client, requests, concurrency):
        waves.append(len(requests))
        return call_wave(client, requests, concurrency)

    monkeypatch.setattr(batch, "_call_wave", track)
    body = {"target": "active", "multiple_batches": True}
    plan = ok(api.get(GATE + "/estimate", params=body))
    assert plan["platform_cases"] == 492 and plan["license_cases"] == plan["conversations"] == 678
    request = ok(api.post(GATE, json=body), 202)
    runner.run()
    job = ok(api.get(f"/api/batch-jobs/{request['id']}"))
    assert job["status"] == "succeeded" and job["processed_count"] == 678
    assert waves == [16, 16, 16, 2] * 13 + [16, 12]
    run = ok(api.get(GATE + "/comparison"))["baseline"]
    report = run["license_report"]
    assert run["case_count"] == report["shared_count"] == 492
    assert report["count"] == 678 and report["license"] == 186
    assert report["correct_dispatch"] == 158 and report["wrong_class"] == 28
    assert report["false_dispatch"] == 492
    assert report["macro_f1"] == 316 / (158 + 678) / 4
    assert count(db_session, ModelPrediction) == 492 + 678
    assert count(db_session, LicenseTask) == count(db_session, Classification) == 0


def test_gate_license_only_has_no_summary_cost_or_platform_evidence(
    api, db_session, admin, monkeypatch
):
    from zoneinfo import ZoneInfo

    from app.llm import MemoryTokenBudget

    _, runner, models, _ = admin
    monkeypatch.setattr(inference, "_local", models)
    # A local-only wave must finish even once the daily summary quota is spent.
    exhausted = MemoryTokenBudget(0, ZoneInfo("UTC"))
    monkeypatch.setattr("app.admin.evaluations.token_budget", lambda *_: exhausted)
    for case in db_session.scalars(select(EvalCase).where(EvalCase.business_line == "platform")):
        db_session.add(ContentRestriction(target="thread", value=str(case.thread_id)))
    db_session.commit()
    plan = ok(api.get(GATE + "/estimate", params={"target": "active"}))
    assert plan["tokens"] == plan["platform_cases"] == 0
    assert not plan["uses_token_budget"]
    assert plan["license_cases"] == plan["conversations"] == 2
    ok(api.post(GATE, json={"target": "active", "multiple_batches": True}), 202)
    runner.run()
    run = ok(api.get(GATE + "/comparison"))["baseline"]
    assert run["case_count"] == 0 and run["macro_f1"] is None
    assert run["license_report"]["shared_count"] == 0
    assert models.calls == {"license": 2}
    assert count(db_session, EvalResult) == count(db_session, LicenseTask) == 0


def test_license_supplement_is_separate_and_negative_cases_have_no_f1(api, db_session, admin):
    from tests.test_activation import _runs

    active = ok(api.get(DEPLOY))["active"]["id"]
    _, run = _runs(db_session, active, active)
    before = ok(api.get(GATE + "/comparison"))["baseline"]
    assert before["license_report"] is None
    case = db_session.scalar(
        select(EvalCase).where(EvalCase.business_line == "platform", EvalCase.text != "")
    )
    with pytest.raises(ValueError, match="distinct"):
        save_license_report(db_session, run.id, [(case, "trial"), (case, "reset")])
    save_license_report(db_session, run.id, [(case, "trial")], supplemented=True)
    db_session.expire_all()
    after = ok(api.get(GATE + "/comparison"))["baseline"]
    report = after.pop("license_report")
    assert {**after, "license_report": None} == before
    assert report["supplemented"] and report["macro_f1"] is None
    assert report["false_dispatch"] == report["shared_count"] == report["count"] == 1


def test_gate_pins_the_target_and_rechecks_availability_before_inference(api, db_session, admin):
    ids, runner, _, calls = admin
    active = ok(api.get(DEPLOY))["active"]["id"]
    body = dict(target="active", multiple_batches=True, effective_config_id=active)
    preview = api.get(GATE + "/estimate", params={**body, "effective_config_id": active + 1})
    assert error_code(preview, 409) == "deployment_changed"
    stale = api.post(GATE, json={**body, "effective_config_id": active + 1})
    assert error_code(stale, 409) == "deployment_changed"
    job = ok(api.post(GATE, json=body), 202)
    assert error_code(api.post(GATE, json=body), 409) == "deployment_check_running"
    db_session.add_all(ContentRestriction(target="thread", value=str(t)) for t in ids)
    db_session.commit()
    runner.run()
    assert ok(api.get("/api/batch-jobs/" + str(job["id"])))["status"] == "failed"
    assert not calls and not count(db_session, EvalRun)
    assert error_code(api.post(GATE, json=body), 409) == "no_evaluation_examples"


def test_model_workspace_admin_only(api, db_session):
    sign_in(api, db_session, UserRole.ANNOTATOR)
    for path in (
        DEPLOY,
        JOBS + "/versions?business_line=license",
        JOBS + "/1/cases",
        JOBS + "/1/coordination?license_id=2&config_id=1",
    ):
        assert api.get(path).status_code == 403
    assert (
        api.post(
            DEPLOY + "/candidate", json=dict(active_id=1, evaluation_id=1, business_line="platform")
        ).status_code
        == 403
    )
