"""Pin the dataset browser's evaluation population without extending text retention."""

from collections import Counter
from dataclasses import dataclass
from typing import Any

from sqlalchemy import Text, case, cast, func, select
from sqlalchemy.orm import Session

from app.learning.annotations import conflict
from app.learning.configs import config_hash
from app.learning.datasets import Line, members
from app.learning.history_baselines import LICENSE
from app.learning.isolation import lock_confirmation_changes
from app.learning.model_scoring import PLATFORM
from app.models import AppUser, EvalCase, ModelBundle, ModelEvaluation, ModelEvaluationItem


def input_hash():
    """Check current inputs, not just the hash stored when a case was first frozen."""
    values = func.jsonb_build_array(
        EvalCase.thread_id, EvalCase.subject, EvalCase.text, EvalCase.post_starts
    )
    return func.encode(func.sha256(func.convert_to(cast(values, Text), "UTF8")), "hex")


@dataclass(frozen=True)
class Cohort:
    dataset_version: str
    items: list[dict[str, Any]]
    exclusions: dict[str, int]

    @property
    def total(self) -> int:
        return len(self.items)

    @property
    def eligible(self) -> int:
        return self.total - sum(self.exclusions.values())


def cohort(session: Session, user: AppUser, line: Line, limit: int) -> Cohort:
    data = members(session, user, line, limit=limit)
    c = data.c
    labels = PLATFORM if line == "platform" else LICENSE
    reason = case(
        (c.availability != "available", c.availability),
        (c.case_id.is_(None), "not_frozen"),
        (c.category.not_in(labels), "unsupported"),
        else_=None,
    )
    # Include License negatives even when the shared EvalCase is a platform case.
    rows = session.execute(
        select(
            c.thread_id,
            c.confirmation_id,
            c.case_id.label("eval_case_id"),
            c.category.label("expected"),
            reason.label("exclusion"),
            case((reason.is_(None), input_hash())).label("input_hash"),
        )
        .select_from(data)
        .outerjoin(EvalCase, EvalCase.id == c.case_id)
        .where(c.dataset == "eval")
        .order_by(c.thread_id)
    ).mappings()
    items = [dict(row) for row in rows]
    exclusions = Counter(row["exclusion"] for row in items if row["exclusion"])
    return Cohort(config_hash([line, items]), items, dict(exclusions))


def scoring_config(bundle: ModelBundle) -> dict:
    """Score the selected offline classifier alone, independent of live policy edits."""
    return {
        "protocol": 1,
        "business_line": bundle.business_line,
        "model_version": bundle.sha256,
        "schema": bundle.schema_version,
        "settings": bundle.settings_hash,
        "labels": list(PLATFORM if bundle.business_line == "platform" else LICENSE),
    }


def select_cohort(
    session: Session, user: AppUser, line: Line, limit: int, source_id: int | None
) -> Cohort:
    """Replay a previous manifest only while all its frozen inputs remain eligible."""
    current = cohort(session, user, line, limit)
    if source_id is None:
        return current
    source = session.get(ModelEvaluation, source_id)
    if not source or source.bundle.business_line != line or source.status != "completed":
        raise conflict("evaluation_dataset_changed")
    item = ModelEvaluationItem
    rows = session.execute(
        select(
            item.thread_id,
            item.confirmation_id,
            item.eval_case_id,
            item.expected,
            item.exclusion,
            item.input_hash,
        )
        .where(item.evaluation_id == source.id)
        .order_by(item.thread_id)
    ).mappings()
    pinned = [dict(row) for row in rows]
    available = {row["thread_id"]: row for row in current.items}
    if config_hash([line, pinned]) != source.dataset_version or any(
        row != available.get(row["thread_id"]) for row in pinned if not row["exclusion"]
    ):
        raise conflict("evaluation_dataset_changed")
    return Cohort(source.dataset_version, pinned, source.exclusions)


def plan(
    session: Session,
    user: AppUser,
    bundle: ModelBundle,
    *,
    limit: int,
    batch_size: int,
    concurrency: int,
    dataset_version: str | None,
    source_id: int | None = None,
) -> ModelEvaluation:
    lock_confirmation_changes(session)
    data = select_cohort(session, user, bundle.business_line, limit, source_id)
    if not data.eligible:
        raise conflict("no_evaluation_examples")
    if dataset_version and dataset_version != data.dataset_version:
        raise conflict("evaluation_dataset_changed")
    job = ModelEvaluation(
        bundle=bundle,
        dataset_version=data.dataset_version,
        scoring_config=scoring_config(bundle),
        batch_size=batch_size,
        concurrency=concurrency,
        created_by_id=user.id,
        total=data.total,
        eligible=data.eligible,
        exclusions=data.exclusions,
    )
    session.add(job)
    session.flush()
    position = 0
    items = []
    for row in data.items:
        item = ModelEvaluationItem(evaluation_id=job.id, **row)
        if not item.exclusion:
            position += 1
            item.position = position
            item.batch_number = (position - 1) // batch_size + 1
        items.append(item)
    session.add_all(items)
    session.flush()
    return job
