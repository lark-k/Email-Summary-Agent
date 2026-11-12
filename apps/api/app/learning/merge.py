"""Keep corrections and their history when late reply headers join local threads."""

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.learning.isolation import invalidate_confirmations
from app.models import Annotation, Classification
from app.models.enums import ResultSource, Signal


def merge_annotations(session: Session, target_id: int, other_ids: list[int]) -> None:
    ids = [target_id, *other_ids]
    invalidate_confirmations(session, ids, reason="thread_merged")
    history = list(
        session.scalars(
            select(Annotation).where(Annotation.thread_id.in_(ids)).order_by(Annotation.id)
        )
    )
    if not history:
        return
    # For conflicting corrections of the same field, keep the latest human decision.
    winners: dict[str, Annotation] = {}
    for annotation in history:
        if annotation.status == "active" and annotation.message_id is None:
            previous = winners.get(annotation.field)
            if previous is not None:
                previous.status = "superseded"
            winners[annotation.field] = annotation
    session.flush()
    rows = {
        row.thread_id: row
        for row in session.scalars(
            select(Classification).where(Classification.thread_id.in_(ids)).with_for_update()
        )
    }
    if winners:
        target = rows.get(target_id)
        if target is None:
            target = Classification(thread_id=target_id)
            session.add(target)
            session.flush()
        for field, annotation in winners.items():
            source = rows[annotation.thread_id]
            if field == "category":
                target.category_id = source.category_id
                target.confidence = source.confidence
            elif field == "needs_reply":
                needed = Signal.AWAITING_REPLY in source.signals
                target.signals = [s for s in target.signals if s != Signal.AWAITING_REPLY]
                if needed:
                    target.signals = [*target.signals, Signal.AWAITING_REPLY.value]
            else:
                setattr(target, field, getattr(source, field))
        target.locked_fields = sorted(set(target.locked_fields) | winners.keys())
        target.source = ResultSource.ANNOTATION_OVERRIDE
        # Recompute unlocked model fields using the merged input.
        target.classified_message_id = None
    for annotation in history:
        annotation.thread_id = target_id
    session.flush()
