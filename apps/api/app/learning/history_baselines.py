"""Verify historical out-of-fold metrics against independent aggregate counts.

These belong to the delivered parameters. They are never eligible as release-gate runs.
"""

from typing import Annotated, Any, Literal

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, TypeAdapter

from app.models.enums import CategoryCode

LICENSE = ("activation", "reset", "trial", "renew", "unclassified")
AUTOMATIC = (
    "tech_support_others_desktop",
    "tech_support_others_enterprise",
    "invoice_extend",
    "invoice_new",
    "inquiry",
    "quote_extend",
    "quote_new",
    "demo",
)
SHA256 = Annotated[str, Field(pattern=r"^[0-9a-f]{64}$")]
Matrix = dict[str, dict[str, int]]


class Experiment(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    models: dict[Literal["license", "platform"], SHA256]
    manifest: SHA256
    review: SHA256
    license_evidence: SHA256
    platform_evidence: SHA256
    license: dict[str, Any]
    platform: dict[str, Any]
    matrices: dict[Literal["original", "grouped"], list[list[NonNegativeInt]]]
    routing: dict[Literal["first", "latest"], dict[str, dict[str, NonNegativeInt]]]


def per_class(matrix: Matrix, labels: tuple[str, ...], *, automatic=False) -> dict:
    result = {}
    for code in labels:
        support = sum(matrix[code].values())
        if automatic:
            support -= matrix[code].get("review", 0)
        predicted = sum(row.get(code, 0) for row in matrix.values())
        correct = matrix[code].get(code, 0)
        result[code] = {
            "support": support,
            "predicted": predicted,
            "correct": correct,
            "precision": correct / max(1, predicted),
            "recall": correct / max(1, support),
            "f1": 2 * correct / max(1, support + predicted),
        }
    return result


def _license(values: list[list[int]], counts: dict[str, int]) -> dict:
    matrix = {
        code: dict(zip(LICENSE, row, strict=True))
        for code, row in zip(LICENSE, values, strict=True)
    }
    if any(sum(row.values()) != counts.get(code, 0) for code, row in matrix.items()):
        raise ValueError("License cohort mismatch")
    return license_metrics(matrix)


def license_metrics(matrix: Matrix) -> dict:
    by_class = per_class(matrix, LICENSE[:-1])
    correct = sum(row["correct"] for row in by_class.values())
    positive = sum(row["support"] for row in by_class.values())
    missed = sum(matrix[code]["unclassified"] for code in by_class)
    return {
        "count": sum(sum(row.values()) for row in matrix.values()),
        "license": positive,
        "correct_dispatch": correct,
        "missed": missed,
        "wrong_class": positive - correct - missed,
        "false_dispatch": sum(matrix["unclassified"][code] for code in by_class),
        "macro_f1": sum(row["f1"] for row in by_class.values()) / len(by_class),
        "per_class": by_class,
        "confusion": matrix,
    }


def _platform(matrix: Matrix, counts: dict[str, int]) -> tuple[dict, dict]:
    if set(matrix) != set(CategoryCode) or any(
        set(row) - {*AUTOMATIC, "review"} for row in matrix.values()
    ):
        raise ValueError("Invalid routing matrix")
    support = {code: sum(row.values()) for code, row in matrix.items()}
    if any(n > counts.get(code, 0) for code, n in support.items()):
        raise ValueError("Platform cohort mismatch")
    auto = {code: support[code] - row.get("review", 0) for code, row in matrix.items()}
    business = sum(support.values()) - support["unclassified"]
    covered = sum(auto.values()) - auto["unclassified"]
    return support, {
        "automatic": sum(auto.values()),
        "business_automatic": covered,
        "business_coverage": covered / max(1, business),
        "correct": sum(row.get(code, 0) for code, row in matrix.items()),
        "automatic_per_class": per_class(matrix, AUTOMATIC, automatic=True),
        "full_per_class": per_class(matrix, AUTOMATIC),
    }


def verify_baselines(source: Experiment, license_counts: dict, platform_counts: dict) -> dict:
    original = _license(source.matrices["original"], license_counts)
    grouped = _license(source.matrices["grouped"], license_counts)
    support, first = _platform(source.routing["first"], platform_counts)
    latest_support, latest = _platform(source.routing["latest"], platform_counts)
    count = sum(support.values())
    if latest_support != support or count != 2466:
        raise ValueError("Incomplete customer-first replay")
    # Compare *all* reported class metrics. Never store arbitrary report fields.
    decision = TypeAdapter(SHA256)
    events = TypeAdapter(NonNegativeInt)
    license_metrics = {
        **{key: value for key, value in original.items() if key != "confusion"},
        "decision_sha256": decision.validate_python(source.license["decision_sha256"]),
    }
    platform_metrics = {
        "count": count,
        "business": count - support["unclassified"],
        "updates": events.validate_python(source.platform["updates"], strict=True),
        "ever_queued": events.validate_python(source.platform["ever_queued"], strict=True),
        "first": first,
        "latest": latest,
        "decision_sha256": decision.validate_python(source.platform["decision_sha256"]),
    }
    if license_metrics != source.license or platform_metrics != source.platform:
        raise ValueError("Reported metrics disagree with archived decisions")
    shared = {
        "kind": "historical_cross_validation",
        "folds": 5,
        "report_sha256": source.review,
        "manifest_sha256": source.manifest,
    }
    return {
        "license": {
            **shared,
            "model_sha256": source.models["license"],
            "evidence_sha256": source.license_evidence,
            "method": "stratified",
            "metrics": license_metrics,
            "confusion": original["confusion"],
            "grouped_comparison": grouped,
        },
        "platform": {
            **shared,
            "model_sha256": source.models["platform"],
            "evidence_sha256": source.platform_evidence,
            "method": "grouped_customer_first",
            "excluded_without_confirmed_customer_first": sum(platform_counts.values()) - count,
            "metrics": platform_metrics,
            "confusion": source.routing,
            "support": support,
        },
    }
