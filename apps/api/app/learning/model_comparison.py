"""Read completed classifier evidence. Never infer from current mail or a live prediction."""

from collections import Counter
from dataclasses import dataclass
from typing import Literal

from sqlalchemy import and_, case, not_, select
from sqlalchemy.orm import Session, aliased

from app.learning.annotations import conflict
from app.learning.catalog import offered_categories
from app.learning.configs import config_hash, runtime_snapshot
from app.learning.datasets import restriction_filter
from app.learning.eval_cases import eval_posts
from app.learning.evaluation_cohort import input_hash
from app.learning.history_baselines import per_class
from app.learning.model_scoring import PLATFORM
from app.learning.restrictions import Restrictions
from app.llm import ClassificationRequest, MessageInput
from app.models import (
    UNCLASSIFIED_CODE,
    AnnotationConfirmation,
    EffectiveConfig,
    EvalCase,
    ModelEvaluation,
    ModelEvaluationItem,
    ModelPrediction,
)
from app.pipeline.coordination import category_code, coordinate
from app.pipeline.workflow_config import Workflows
from app.pipeline.workflows import apply_license_policy, apply_platform_policy

Stage = Literal["first", "latest"]
Mode = Literal["raw", "full", "automatic"]
Assessment = Literal[
    "correct",
    "incorrect",
    "correct_dispatch",
    "missed",
    "wrong_class",
    "false_dispatch",
]


def _readable(session: Session):
    item = ModelEvaluationItem
    return and_(
        AnnotationConfirmation.active,
        EvalCase.disabled_at.is_(None),
        EvalCase.confirmation_id == item.confirmation_id,
        EvalCase.thread_id == item.thread_id,
        input_hash() == item.input_hash,
        not_(restriction_filter(Restrictions.load(session), item.thread_id)),
    )


def scored_query(
    session: Session, job: ModelEvaluation, stage: Stage, mode: Mode, result: Assessment | None
):
    item, prediction = ModelEvaluationItem, ModelPrediction
    first = stage == "first"
    raw = item.first_category if first else prediction.predicted_category
    auto = item.first_automatic if first else prediction.automatic
    scores = item.platform_evidence["first_scores"] if first else prediction.scores
    label = case((auto, raw), else_=UNCLASSIFIED_CODE) if mode == "full" else raw
    expected = item.expected
    readable = _readable(session)
    query = (
        select(
            item.thread_id,
            item.position,
            expected,
            raw.label("raw"),
            label.label("predicted"),
            auto.label("automatic"),
            scores.label("scores"),
            (label == expected).label("correct"),
            case((readable, EvalCase.subject)).label("subject"),
            readable.is_(True).label("readable"),
        )
        .join(prediction, prediction.id == item.prediction_id)
        .outerjoin(EvalCase, EvalCase.id == item.eval_case_id)
        .outerjoin(AnnotationConfirmation, AnnotationConfirmation.id == item.confirmation_id)
        .where(item.evaluation_id == job.id)
    )
    if mode == "automatic":
        query = query.where(auto)
    if result:
        positive = expected != UNCLASSIFIED_CODE
        dispatched = label != UNCLASSIFIED_CODE
        query = query.where(
            {
                "correct": label == expected,
                "incorrect": label != expected,
                "correct_dispatch": positive & (label == expected),
                "missed": positive & ~dispatched,
                "wrong_class": positive & dispatched & (label != expected),
                "false_dispatch": ~positive & dispatched,
            }[result]
        )
    return query.subquery()


@dataclass(frozen=True)
class Coordination:
    rows: list[dict]
    exclusions: dict[str, int]

    @property
    def manifest(self) -> str:
        return config_hash([(r["thread_id"], r["expected"], r["predicted"]) for r in self.rows])

    def report(self) -> dict | None:
        if not self.rows:
            return None
        matrix = {code: dict.fromkeys(PLATFORM, 0) for code in PLATFORM}
        changed = improved = regressed = correct = 0
        for row in self.rows:
            matrix[row["expected"]][row["predicted"]] += 1
            changed += row["before"] != row["predicted"]
            previously_correct = row["expected"] == row["before"]
            improved += row["correct"] and not previously_correct
            regressed += previously_correct and not row["correct"]
            correct += row["correct"]
        return {
            "count": len(self.rows),
            "correct": correct,
            "changed": changed,
            "improved": improved,
            "regressed": regressed,
            "confusion": matrix,
            "per_class": per_class(matrix, PLATFORM),
        }


def coordinate_runs(
    session: Session,
    platform: ModelEvaluation,
    license_run: ModelEvaluation,
    config: EffectiveConfig,
) -> Coordination:
    """Replay routing only on shared, unchanged, still-readable platform test cases."""
    item, other = ModelEvaluationItem, aliased(ModelEvaluationItem)
    pp, lp = ModelPrediction, aliased(ModelPrediction)
    # Do not fetch any text that is no longer permitted for replay.
    eligible = (
        select(item.thread_id)
        .select_from(item)
        .join(EvalCase, EvalCase.id == item.eval_case_id)
        .join(AnnotationConfirmation, AnnotationConfirmation.id == item.confirmation_id)
        .where(
            item.evaluation_id == platform.id, item.prediction_id.is_not(None), _readable(session)
        )
    )
    pairs = session.execute(
        select(item, pp, lp, EvalCase)
        .join(pp, pp.id == item.prediction_id)
        .join(EvalCase, EvalCase.id == item.eval_case_id)
        .outerjoin(
            other,
            and_(
                other.evaluation_id == license_run.id,
                other.thread_id == item.thread_id,
                other.eval_case_id == item.eval_case_id,
                other.confirmation_id == item.confirmation_id,
                other.input_hash == item.input_hash,
            ),
        )
        .outerjoin(lp, lp.id == other.prediction_id)
        .where(item.evaluation_id == platform.id, item.thread_id.in_(eligible))
        .order_by(item.position)
    )
    policies = Workflows.model_validate(runtime_snapshot(config.snapshot)["workflows"])
    offered = offered_categories(session, config)
    if not offered:
        raise conflict("eval_categories_required")
    rows = []
    exclusions = Counter()
    readable = 0
    for pinned, primary, secondary, frozen in pairs:
        readable += 1
        if secondary is None:
            exclusions["unpaired"] += 1
            continue
        evidence = pinned.platform_evidence or {}
        if not {"fit", "sample", "low_match"}.issubset(evidence):
            exclusions["no_evidence"] += 1
            continue
        request = ClassificationRequest(
            thread_key=str(pinned.thread_id),
            subject=frozen.subject,
            messages=tuple(
                MessageInput(
                    sender_address="held-out@evaluation.invalid",
                    sent_at=frozen.created_at,
                    text=post,
                )
                for post in eval_posts(frozen)
            ),
            categories=offered,
        )
        platform_decision = apply_platform_policy(
            policies.platform,
            request,
            {
                **evidence,
                "provider": "f94",
                "code": primary.predicted_category,
                "scores": primary.scores,
                "automatic": primary.automatic,
                "reasons": [],
            },
        )
        license_decision = apply_license_policy(
            policies.license,
            request,
            {
                "provider": "f94",
                "code": secondary.predicted_category,
                "scores": secondary.scores,
                "reasons": [],
            },
        )
        final = category_code(
            coordinate(platform_decision, license_decision, request, policies.platform)
        )
        rows.append(
            {
                "thread_id": pinned.thread_id,
                "position": pinned.position,
                "subject": frozen.subject,
                "expected": pinned.expected,
                "predicted": final,
                "raw": primary.predicted_category,
                "before": platform_decision["code"],
                "license_code": secondary.predicted_category,
                "scores": primary.scores,
                "license_scores": secondary.scores,
                "correct": final == pinned.expected,
                "readable": True,
            }
        )
    if platform.eligible > readable:
        exclusions["unavailable"] = platform.eligible - readable
    return Coordination(rows, dict(exclusions))
