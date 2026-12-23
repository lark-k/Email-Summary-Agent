"""One active revision per author. Only a resolved decision overrides the model."""

import unicodedata
from datetime import UTC, datetime
from typing import Annotated, Any, Literal

from pydantic import (
    AwareDatetime,
    BaseModel,
    ConfigDict,
    Field,
    JsonValue,
    StrictBool,
    StrictInt,
    StrictStr,
    TypeAdapter,
    ValidationError,
    field_validator,
    model_validator,
)
from sqlalchemy import select, update
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.console_settings import load_company_domains
from app.core.errors import AppError, ErrorCode
from app.learning.catalog import official_codes
from app.learning.isolation import invalidate_confirmations, lock_confirmation_changes
from app.models import (
    Annotation,
    AnnotationAssignment,
    AnnotationDecision,
    Category,
    Classification,
    Exclusion,
    MailGroup,
    Message,
    MessageGroup,
    Thread,
)
from app.models.enums import (
    CategoryCode,
    ExclusionKind,
    GroupMatch,
    Priority,
    ResultSource,
    ReviewReason,
    SenderKind,
    Signal,
)
from app.pipeline.cleaning import clean_messages, load_cleaning_rules
from app.pipeline.priority import BoostRules, prioritize_threads
from app.pipeline.threads import refresh_threads

Stage = Literal["parsing", "filtering", "classification", "summary", "priority"]
AnnotationAction = Literal["accept", "correct"]
PositiveId = Annotated[StrictInt, Field(gt=0)]
TextValue = Annotated[StrictStr, Field(max_length=50000)]
FIELDS: dict[str, tuple[str, Any]] = {
    "group_ids": ("parsing", list[PositiveId]),
    "sender_kind": ("parsing", SenderKind),
    "cleaned_body": ("parsing", TextValue),
    "customer": ("parsing", TextValue | None),
    "exclusion": ("filtering", ExclusionKind | None),
    "is_marketing": ("filtering", StrictBool),
    "business_label": ("classification", StrictStr),
    "category": (
        "classification",
        Annotated[str, Field(pattern=r"^[a-z][a-z0-9_]*$", max_length=64)],
    ),
    "needs_reply": ("classification", StrictBool),
    "summary_en": ("summary", TextValue),
    "summary_zh": ("summary", TextValue),
    "ask": ("summary", TextValue | None),
    "priority": ("priority", Priority),
}
MESSAGE_FIELDS = frozenset({"group_ids", "sender_kind", "cleaned_body", "exclusion"})


class AnnotationRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    stage: Stage
    field: str
    value: JsonValue
    is_license: StrictBool | None = None
    action: AnnotationAction | None = None
    expected_updated_at: AwareDatetime | None = None
    message_id: PositiveId | None = None
    reason: Annotated[str, Field(max_length=1000)] = ""

    @field_validator("reason")
    @classmethod
    def clean_reason(cls, value: str) -> str:
        # Includes bidi/zero-width controls; keep readable line breaks and tabs as spaces.
        return "".join(
            " " if c in "\r\n\t" else c
            for c in value
            if c in "\r\n\t" or not unicodedata.category(c).startswith("C")
        ).strip()

    @model_validator(mode="after")
    def check_field(self) -> "AnnotationRequest":
        spec = FIELDS.get(self.field)
        if spec is None or spec[0] != self.stage:
            raise ValueError("invalid annotation field or stage")
        if self.field != "category" and (self.action == "accept" or self.expected_updated_at):
            raise ValueError("only a category can be accepted or checked for freshness")
        if (self.field in MESSAGE_FIELDS) != (self.message_id is not None):
            raise ValueError("message_id is required only for message fields")
        if self.field == "business_label":
            if self.is_license is None or self.action is not None:
                raise ValueError("choose whether this is a License request")
            options = (
                {"activation", "reset", "trial", "renew", "unclassified"}
                if self.is_license
                else set(CategoryCode)
            )
            if not isinstance(self.value, str) or self.value not in options:
                raise ValueError("choose a label from the selected branch")
        elif self.is_license is not None:
            raise ValueError("only business labels accept the License flag")
        try:
            adapter = TypeAdapter(spec[1])
            value = adapter.validate_python(self.value)
            self.value = adapter.dump_python(value, mode="json")
        except ValidationError as exc:
            raise ValueError("invalid annotation value") from exc
        if self.field == "group_ids":
            self.value = sorted(set(self.value))
        return self


def conflict(code: str) -> AppError:
    return AppError(ErrorCode.CONFLICT, 409, [{"code": code}])


def lock_thread(session: Session, thread_id: int) -> Thread:
    thread = session.scalar(
        select(Thread)
        .where(Thread.id == thread_id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if thread is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    return thread


def _target(session: Session, thread: Thread, message_id: int | None) -> Message | Classification:
    if message_id is not None:
        message = session.scalar(
            select(Message)
            .where(Message.id == message_id, Message.thread_id == thread.id)
            .with_for_update()
            .execution_options(populate_existing=True)
        )
        if message is None:
            raise AppError(ErrorCode.NOT_FOUND, 404)
        return message
    row = session.scalar(
        select(Classification)
        .where(Classification.thread_id == thread.id)
        .with_for_update()
        .execution_options(populate_existing=True)
    )
    if row is None:
        row = Classification(thread_id=thread.id)
        session.add(row)
        session.flush()
    return row


def _source(target: Message | Classification) -> ResultSource:
    return target.result_source if isinstance(target, Message) else target.source


def _set_source(target: Message | Classification, value: ResultSource) -> None:
    if isinstance(target, Message):
        target.result_source = value
    else:
        target.source = value


def _snapshot(session: Session, target: Message | Classification, field: str) -> dict[str, Any]:
    state: dict[str, Any] = {
        "source": _source(target).value,
        "locked": field in target.locked_fields,
    }
    if field == "group_ids":
        state["links"] = [
            {"id": link.mail_group_id, "matched_by": link.matched_by.value}
            for link in target.group_links
        ]
        value = sorted(link["id"] for link in state["links"])
    elif field == "exclusion":
        exclusion = target.exclusion
        value = exclusion.kind.value if exclusion else None
        state["exclusion"] = (
            {
                "kind": exclusion.kind.value,
                "rule": exclusion.rule,
                "detail": exclusion.detail,
                "source": exclusion.source.value,
            }
            if exclusion
            else None
        )
    elif field == "category":
        category = session.get(Category, target.category_id) if target.category_id else None
        value = category.code if category else None
        state["confidence"] = target.confidence
        state["review_reasons"] = [
            r
            for r in target.review_reasons
            if r in (ReviewReason.LOW_CONFIDENCE, ReviewReason.INVALID_OUTPUT)
        ]
    elif field == "needs_reply":
        value = Signal.AWAITING_REPLY in target.signals
    else:
        value = getattr(target, field)
    state["value"] = value
    return state


def _write(
    session: Session,
    target: Message | Classification,
    field: str,
    value: Any,
    *,
    action: AnnotationAction = "correct",
    baseline: dict[str, Any] | None = None,
) -> None:
    if field == "group_ids":
        target.group_links.clear()
        session.flush()
        links = (
            baseline["links"]
            if baseline
            else [{"id": i, "matched_by": GroupMatch.ANNOTATION} for i in value]
        )
        target.group_links = [
            MessageGroup(mail_group_id=link["id"], matched_by=GroupMatch(link["matched_by"]))
            for link in links
        ]
    elif field == "exclusion":
        if target.exclusion is not None:
            target.exclusion = None
            session.flush()
        if value is not None:
            data = (
                baseline["exclusion"]
                if baseline
                else {
                    "kind": value,
                    "rule": "annotation_override",
                    "detail": None,
                    "source": ResultSource.ANNOTATION_OVERRIDE,
                }
            )
            target.exclusion = Exclusion(
                **(
                    data
                    | {
                        "kind": ExclusionKind(data["kind"]),
                        "source": ResultSource(data["source"]),
                    }
                )
            )
    elif field == "category":
        if baseline is None:
            target.category_id = _category(session, value).id
        else:
            target.category_id = (
                session.scalar(select(Category.id).where(Category.code == value)) if value else None
            )
        if action == "correct":
            target.confidence = baseline["confidence"] if baseline else None
        reasons = [
            r
            for r in target.review_reasons
            if r not in (ReviewReason.LOW_CONFIDENCE, ReviewReason.INVALID_OUTPUT)
        ]
        target.review_reasons = list(
            dict.fromkeys(reasons + (baseline["review_reasons"] if baseline else []))
        )
        target.needs_review = bool(target.review_reasons)
    elif field == "needs_reply":
        signals = [s for s in target.signals if s != Signal.AWAITING_REPLY]
        target.signals = signals + ([Signal.AWAITING_REPLY.value] if value else [])
    elif field == "priority":
        target.priority = Priority(value) if value is not None else None
    elif field == "sender_kind":
        target.sender_kind = SenderKind(value) if value is not None else None
    else:
        setattr(target, field, value)
    if field == "is_marketing":
        reasons = [r for r in target.review_reasons if r != ReviewReason.POSSIBLE_MARKETING]
        target.review_reasons = reasons + ([ReviewReason.POSSIBLE_MARKETING.value] if value else [])
        target.needs_review = bool(target.review_reasons)


def _refresh(
    session: Session,
    target: Message | Classification,
    annotation: Annotation,
    settings: Settings,
) -> None:
    session.flush()
    field = annotation.field
    thread_id = annotation.thread_id
    if isinstance(target, Message):
        if field == "exclusion" and target.exclusion is None:
            from app.learning.configs import active_config, cleaning_rules

            current = active_config(session)
            rules = (
                cleaning_rules(current.snapshot)
                if current
                else load_cleaning_rules(settings.cleaning_rules_file)
            )
            clean_messages(session, [target.id], rules=rules)
        refresh_threads(
            session,
            [thread_id],
            company_domains=load_company_domains(session, settings.company_domains),
        )
        if field in {"cleaned_body", "sender_kind", "exclusion"}:
            # Same-message corrections must be reclassified even without a newer email.
            row = session.scalar(
                select(Classification).where(Classification.thread_id == thread_id)
            )
            if row is not None:
                row.classified_message_id = None
    if field in {"category", "priority"}:
        prioritize_threads(session, [thread_id], rules=BoostRules.from_settings(settings))
    session.flush()


def _category(session: Session, value: str) -> Category:
    found = session.scalar(select(Category).where(Category.code == value))
    if found is None:
        raise AppError(
            ErrorCode.VALIDATION_FAILED, 422, [{"field": "value", "code": "category_unknown"}]
        )
    if found.code not in official_codes(session):
        raise conflict("category_inactive")
    return found


def _decision(
    session: Session, thread_id: int, message_id: int | None, field: str
) -> AnnotationDecision:
    decision = session.scalar(
        select(AnnotationDecision)
        .where(
            AnnotationDecision.thread_id == thread_id,
            AnnotationDecision.message_id == message_id,
            AnnotationDecision.field == field,
        )
        .execution_options(populate_existing=True)
    )
    if decision is None:
        decision = AnnotationDecision(
            thread_id=thread_id, message_id=message_id, field=field, status="unlabeled"
        )
        session.add(decision)
    return decision


def _baseline(
    session: Session, target: Message | Classification, decision: AnnotationDecision
) -> dict:
    if decision.baseline is not None:
        return decision.baseline
    state = _snapshot(session, target, decision.field)
    if state["source"] == ResultSource.ANNOTATION_OVERRIDE:
        # A different field on the same target may still be locked.
        others = session.scalars(
            select(AnnotationDecision).where(
                AnnotationDecision.thread_id == decision.thread_id,
                AnnotationDecision.message_id == decision.message_id,
                AnnotationDecision.annotation_id.is_not(None),
            )
        )
        state["source"] = next((d.baseline["source"] for d in others if d.baseline), "live")
    return state


def consensus(votes: list[Annotation]) -> Annotation | None:
    if not votes:
        return None
    first = votes[0]
    if all((v.is_license, v.new_value) == (first.is_license, first.new_value) for v in votes):
        return first
    return None


def _resolve(
    session: Session,
    target: Message | Classification | None,
    decision: AnnotationDecision,
    changed: Annotation,
    settings: Settings | None,
    *,
    reviewer: int | None = None,
) -> None:
    """Called with the thread locked, after flushing the author's revision."""
    votes = list(
        session.scalars(
            select(Annotation)
            .where(
                Annotation.thread_id == decision.thread_id,
                Annotation.message_id == decision.message_id,
                Annotation.field == decision.field,
                Annotation.status == "active",
            )
            .order_by(Annotation.id)
        )
    )
    selected = changed if reviewer is not None else consensus(votes)
    if reviewer is not None:
        status = "reviewed"
    elif not votes:
        status = "unlabeled"
    else:
        status = "labeled" if selected else "disputed"
    field = decision.field
    if (
        field == "business_label"
        and decision.annotation_id
        and (selected is None or selected.id != decision.annotation_id)
    ):
        invalidate_confirmations(
            session,
            [decision.thread_id],
            reason="label_changed",
            user_id=reviewer or changed.created_by_id,
            labels_only=True,
        )
    decision.status = status
    decision.annotation_id = selected.id if selected else None
    decision.reviewed_by_id = reviewer
    decision.reviewed_at = datetime.now(UTC) if reviewer is not None else None
    # The annotation sheet has its own conclusion, independent of both classifiers.
    if field == "business_label":
        session.flush()
        return
    assert target is not None
    previous = decision.baseline
    if selected is not None:
        baseline = _baseline(session, target, decision)
        decision.baseline = baseline
        # Accepting another person's correction must not reinstate model confidence.
        action = (
            "accept"
            if selected.action == "accept" and selected.new_value == baseline["value"]
            else "correct"
        )
        _write(session, target, field, selected.new_value, action=action)
        target.locked_fields = sorted(set(target.locked_fields) | {field})
        _set_source(target, ResultSource.ANNOTATION_OVERRIDE)
    elif previous is not None:
        decision.baseline = None
        _write(session, target, field, previous["value"], baseline=previous)
        if not previous["locked"]:
            target.locked_fields = [f for f in target.locked_fields if f != field]
        _set_source(
            target,
            ResultSource.ANNOTATION_OVERRIDE
            if target.locked_fields
            else ResultSource(previous["source"]),
        )
    else:
        session.flush()
        return
    if settings is not None:
        _refresh(session, target, changed, settings)


def create_annotation(
    session: Session, thread_id: int, body: AnnotationRequest, *, user_id: int, settings: Settings
) -> Annotation:
    lock_confirmation_changes(session)
    thread = lock_thread(session, thread_id)
    target = None if body.field == "business_label" else _target(session, thread, body.message_id)
    if body.field == "group_ids":
        found = set(session.scalars(select(MailGroup.id).where(MailGroup.id.in_(body.value))))
        if found != set(body.value):
            raise AppError(ErrorCode.NOT_FOUND, 404)
    previous = session.scalar(
        select(Annotation).where(
            Annotation.thread_id == thread_id,
            Annotation.message_id == body.message_id,
            Annotation.field == body.field,
            Annotation.created_by_id == user_id,
            Annotation.status == "active",
        )
    )
    snapshot = (
        _snapshot(session, target, body.field)
        if target
        else {"value": previous.new_value if previous else None}
    )
    action: AnnotationAction = body.action or "correct"
    subtype = None
    if body.field == "category":
        if body.expected_updated_at is not None and body.expected_updated_at != target.updated_at:
            raise conflict("category_review_stale")
        same = body.value == snapshot["value"]
        already_accepted = snapshot["locked"] and previous and previous.new_value == body.value
        if action == "accept" and (not same or already_accepted):
            raise conflict("category_review_stale")
        if body.action == "correct" and same:
            raise conflict("category_review_stale")
        _category(session, body.value)
    license_label = None
    if body.is_license is True:
        license_label = body.value
    elif body.is_license is False:
        # Negative training examples share the License fallback, but retain their own subtype.
        license_label = "unclassified"
        subtype = session.scalar(select(Category.name).where(Category.code == body.value))
        if subtype is None:
            raise conflict("category_unknown")
    decision = _decision(session, thread_id, body.message_id, body.field)
    original = _baseline(session, target, decision) if target else {}
    row = session.scalar(select(Classification).where(Classification.thread_id == thread_id))
    annotation = Annotation(
        thread_id=thread_id,
        message_id=body.message_id,
        stage=body.stage,
        field=body.field,
        action=action,
        old_value=snapshot["value"],
        new_value=body.value,
        is_license=body.is_license,
        license_label=license_label,
        subtype=subtype,
        original_state=original,
        reason=body.reason,
        created_by_id=user_id,
        supersedes_id=previous.id if previous else None,
        effective_config_id=row.effective_config_id if row else None,
    )
    if target is not None or (previous and previous.confirmation_status == "confirmed"):
        invalidate_confirmations(
            session,
            [thread_id],
            labels_only=target is None,
            reason="annotation_replaced" if previous else "annotation_changed",
            user_id=user_id,
        )
    if previous:
        previous.status = "superseded"
        session.flush()
    session.add(annotation)
    session.flush()
    _resolve(session, target, decision, annotation, settings)
    return annotation


def _active_vote(session: Session, annotation_id: int) -> tuple[Thread, Annotation]:
    lock_confirmation_changes(session)
    annotation = session.get(Annotation, annotation_id)
    if annotation is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    thread = lock_thread(session, annotation.thread_id)
    session.refresh(annotation)
    if annotation.status != "active" or annotation.thread_id != thread.id:
        raise conflict("annotation_not_active")
    return thread, annotation


def revoke_annotation(
    session: Session, annotation_id: int, *, user_id: int, settings: Settings
) -> Annotation:
    thread, annotation = _active_vote(session, annotation_id)
    if annotation.created_by_id != user_id:
        raise AppError(ErrorCode.FORBIDDEN, 403)
    if annotation.field != "business_label" or annotation.confirmation_status == "confirmed":
        invalidate_confirmations(
            session,
            [annotation.thread_id],
            reason="annotation_revoked",
            user_id=user_id,
            labels_only=annotation.field == "business_label",
        )
    target = (
        None
        if annotation.field == "business_label"
        else _target(session, thread, annotation.message_id)
    )
    decision = _decision(session, thread.id, annotation.message_id, annotation.field)
    annotation.status = "revoked"
    annotation.revoked_by_id = user_id
    annotation.revoked_at = datetime.now(UTC)
    if annotation.field == "business_label":
        # One active vote per author and thread, even across different batches.
        session.execute(
            update(AnnotationAssignment)
            .where(
                AnnotationAssignment.thread_id == thread.id,
                AnnotationAssignment.assignee_id == user_id,
                AnnotationAssignment.released_at.is_(None),
            )
            .values(annotation_id=None)
        )
    session.flush()
    _resolve(session, target, decision, annotation, settings)
    return annotation


def adjudicate(
    session: Session, annotation_id: int, *, user_id: int, settings: Settings
) -> Annotation:
    from app.learning.audit import record

    thread, annotation = _active_vote(session, annotation_id)
    decision = _decision(session, thread.id, annotation.message_id, annotation.field)
    if decision.status != "disputed":
        raise conflict("annotation_not_disputed")
    if annotation.field != "business_label":
        invalidate_confirmations(
            session, [thread.id], reason="annotation_reviewed", user_id=user_id
        )
    target = (
        None
        if annotation.field == "business_label"
        else _target(session, thread, annotation.message_id)
    )
    _resolve(session, target, decision, annotation, settings, reviewer=user_id)
    record(
        session,
        actor_id=user_id,
        action="annotation_adjudicated",
        subject_type="annotation",
        subject_id=annotation_id,
    )
    return annotation
