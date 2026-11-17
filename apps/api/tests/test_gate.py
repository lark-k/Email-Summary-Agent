from app.learning.gate import GatePolicy, judge_gate, same_model
from app.learning.metrics import EvalReport


def report(**overrides: object) -> EvalReport:
    values: dict[str, object] = {
        "macro_f1": 0.8,
        "recall": {"quote_new": 0.9},
        "confusion": {},
        "ad_false_kill_rate": 0.0,
        "parsing_pass_rate": 1.0,
        "case_count": 20,
    }
    values.update(overrides)
    return EvalReport(**values)  # type: ignore[arg-type]


def decide(candidate: EvalReport, **overrides: object):
    arguments: dict[str, object] = {
        "case_counts": {"quote_new": 20},
        "policy": GatePolicy(),
        "same_example_set": True,
        "same_model": True,
        "same_held_out": True,
    }
    arguments.update(overrides)
    return judge_gate(report(), candidate, **arguments)  # type: ignore[arg-type]


def test_a_new_category_needs_a_signature_until_it_has_enough_cases() -> None:
    thin = decide(report(), case_counts={"quote_new": 20}, introduced=("renewal",))
    assert thin.status == "needs_signature"
    assert "insufficient_cases" in thin.reasons
    ready = decide(
        report(recall={"quote_new": 0.9, "renewal": 0.9}),
        case_counts={"quote_new": 20, "renewal": 20},
        introduced=("renewal",),
    )
    assert ready.status == "pass"


def test_matching_runs_pass() -> None:
    decision = decide(report())
    assert decision.status == "pass"
    assert decision.passed
    assert decision.reasons == ()


def test_tolerances_fail_closed() -> None:
    assert "macro_f1_drop" in decide(report(macro_f1=0.78)).reasons
    assert any(
        reason.startswith("recall_drop:")
        for reason in decide(report(recall={"quote_new": 0.8})).reasons
    )
    assert decide(report(ad_false_kill_rate=0.01)).status == "fail"
    assert decide(report(parsing_pass_rate=0.9)).status == "fail"


def test_short_categories_need_a_signature_unless_a_hard_check_fails() -> None:
    signed = decide(report(macro_f1=0.9), case_counts={"quote_new": 3})
    assert signed.status == "needs_signature"
    assert signed.comparable and not signed.sufficient
    assert decide(report(ad_false_kill_rate=0.2), case_counts={"quote_new": 3}).status == "fail"


def test_different_inputs_are_not_comparable() -> None:
    decision = decide(report(), same_example_set=False, same_model=False, same_held_out=False)
    assert decision.status == "not_comparable"
    assert decision.reasons == ("example_set_mismatch", "model_mismatch", "held_out_mismatch")


def test_model_parameters_and_policy_defaults() -> None:
    assert same_model({"model": {"llm_model": "a"}}, {"model": {"llm_model": "a"}}, ["llm_model"])
    assert not same_model(
        {"model": {"llm_model": "a"}}, {"model": {"llm_model": "b"}}, ["llm_model"]
    )
    assert GatePolicy.from_snapshot(None) == GatePolicy()
    assert GatePolicy.from_snapshot({"evaluation": {"recall_drop": 0.1}}).recall_drop == 0.1
