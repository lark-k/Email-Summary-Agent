"""Keep corrections and their history when late reply headers join local threads."""

from collections import defaultdict

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.isolation import invalidate_confirmations
from app.models import Annotation, AnnotationDecision, Classification


def merge_annotations(session: Session, target_id: int, other_ids: list[int]) -> None:
    from app.learning.assignments import merge_assignments

    ids = [target_id, *other_ids]
    invalidate_confirmations(session, ids, reason="thread_merged")
    merge_assignments(session, target_id, other_ids)
    history = list(
        session.scalars(
            select(Annotation).where(Annotation.thread_id.in_(ids)).order_by(Annotation.id)
        )
    )
    if not history:
        return
    from app.learning.annotations import _decision, _resolve

    # A bridge supersedes duplicate revisions by the same person only.
    latest: dict[tuple[str, int], Annotation] = {}
    origins: dict[str, set[int]] = defaultdict(set)
    moved: dict[str, Annotation] = {}
    for row in history:
        if row.status == "active" and row.message_id is None:
            origins[row.field].add(row.thread_id)
            key = (row.field, row.created_by_id)
            if key in latest:
                latest[key].status = "superseded"
            latest[key] = row
            if row.thread_id != target_id:
                moved[row.field] = row
    reviews = {}
    for decision in session.scalars(
        select(AnnotationDecision).where(AnnotationDecision.thread_id.in_(other_ids))
    ):
        if decision.message_id is None:
            # Keep the original adjudication if the set of choices is unchanged.
            if decision.status == "reviewed" and origins[decision.field] == {decision.thread_id}:
                reviews[decision.field] = decision
            session.delete(decision)
        else:
            decision.thread_id = target_id
    session.flush()
    for row in history:
        row.thread_id = target_id
    session.flush()

    target = session.scalar(
        select(Classification).where(Classification.thread_id == target_id).with_for_update()
    )
    if target is None and moved.keys() - {"business_label"}:
        target = Classification(thread_id=target_id)
        session.add(target)
        session.flush()
    for field, changed in moved.items():
        decision = _decision(session, target_id, None, field)
        if prior := reviews.get(field):
            winner = session.get_one(Annotation, prior.annotation_id)
            _resolve(session, target, decision, winner, None, reviewer=prior.reviewed_by_id)
            decision.reviewed_at = prior.reviewed_at
        else:
            _resolve(session, target, decision, changed, None)
    if target is not None:
        target.classified_message_id = None
    session.flush()
