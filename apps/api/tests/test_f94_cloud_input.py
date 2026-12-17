from importlib import import_module
from pathlib import Path
from types import SimpleNamespace

import pytest


@pytest.fixture
def cloud_input(monkeypatch):
    pytest.importorskip("sklearn")
    monkeypatch.syspath_prepend(str(Path(__file__).resolve().parents[3]))
    return import_module("evals.f94_cloud_input")


def test_cloud_fields_preserve_action_but_mask_identifiers(cloud_input):
    masked = cloud_input.safe_text(
        "Please renew my license C123456 at user@example.test. Contact Ada Example.",
        {"ada", "example"},
    )
    assert "renew my license" in masked
    assert all(value not in masked for value in ("example", "123456", "user@", "ada"))
    cloud_input._check_text(masked)
    with pytest.raises(ValueError, match="Unexpected token"):
        cloud_input._check_text(masked + " unknown-customer@example.test")


def test_all_message_senders_checked_before_releasing_a_thread(cloud_input):
    policy = {
        "threads": [],
        "domains": ["restricted.test"],
        "senders": [],
        "groups": [],
        "group_addresses": {},
    }
    meta = "group@example.test", [{"allowed@example.test"}, {"late@restricted.test"}], set()
    assert cloud_input.restriction_reason(meta, policy) == "restricted_domain"
    assert (
        cloud_input.restriction_reason((meta[0], [set()], set()), policy)
        == "unresolved_sender_rule"
    )
    policy.update(domains=[], groups=["4"], group_addresses={"4": "group@example.test"})
    assert cloud_input.restriction_reason(meta, policy) == "restricted_group"
    assert (
        cloud_input.restriction_reason(meta, {**policy, "groups": [], "threads": ["1"]})
        == "unresolved_thread_rule"
    )


def test_mask_collisions_remove_whole_holdout_cluster_and_coalesce_training_folds(cloud_input):
    def case(i, split, text):
        return SimpleNamespace(case_id=i, subject=i, text=text, category="trial", split=split)

    rows = [
        case("a", "tuning", "request [ENTITY]"),
        case("b", "tuning", "request [ENTITY]"),
        case("c", "holdout", "request [ENTITY]"),
        case("d", "holdout", "different input"),
        case("e", "holdout", "independent request"),
    ]
    splits = {
        "clusters": {"a": "A", "b": "B", "c": "C", "d": "C", "e": "E"},
        "folds": {"a": 1, "b": 2},
    }
    kept, _, folds, audit = cloud_input.isolate_projected(rows, splits)
    assert {c.case_id for c in kept} == {"a", "b", "e"}
    assert folds["a"] == folds["b"]
    assert audit["removed_holdout_original_clusters"] == 1
    assert audit["coalesced_tuning_fold_changes"] == 1
