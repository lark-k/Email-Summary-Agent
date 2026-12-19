"""Immediate, field-scoped overrides. The caller owns the transaction.

No annotation text is sent to the model. Replacing a correction preserves its baseline;
withdrawing the active correction restores that baseline, not an older manual mistake.
"""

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
from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.console_settings import load_company_domains
from app.core.errors import AppError, ErrorCode
from app.learning.catalog import official_codes
from app.learning.isolation import invalidate_confirmations, lock_confirmation_changes
from app.models import (
    Annotation,
    Category,
    Classification,
    Exclusion,
    MailGroup,
    Message,
    MessageGroup,
    Thread,
)
from app.models.enums import (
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
            found = session.scalar(select(Category).where(Category.code == value))
            if found is None:
                raise AppError(
                    ErrorCode.VALIDATION_FAILED,
                    422,
                    [{"field": "value", "code": "category_unknown"}],
                )
            if found.code not in official_codes(session):
                raise conflict("category_inactive")
            target.category_id = found.id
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
    if annotation.action == "accept":
        # Locking or releasing the same category doesn't change the thread's priority.
        return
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


def create_annotation(
    session: Session, thread_id: int, body: AnnotationRequest, *, user_id: int, settings: Settings
) -> Annotation:
    lock_confirmation_changes(session)
    thread = lock_thread(session, thread_id)
    target = _target(session, thread, body.message_id)
    if body.field == "group_ids":
        found = set(session.scalars(select(MailGroup.id).where(MailGroup.id.in_(body.value))))
        if found != set(body.value):
            raise AppError(ErrorCode.NOT_FOUND, 404)
    previous = session.scalar(
        select(Annotation).where(
            Annotation.thread_id == thread_id,
            Annotation.message_id == body.message_id,
            Annotation.field == body.field,
            Annotation.status == "active",
        )
    )
    snapshot = _snapshot(session, target, body.field)
    # Legacy clients omit the action, including when revising a correction's reason.
    action: AnnotationAction = body.action or "correct"
    if body.field == "category":
        # Compare under the row lock before replacing any annotation or its sample purpose.
        if body.expected_updated_at is not None and body.expected_updated_at != target.updated_at:
            raise conflict("category_review_stale")
        same = body.value == snapshot["value"]
        if action == "accept" and (not same or snapshot["locked"]):
            raise conflict("category_review_stale")
        if body.action == "correct" and same:
            raise conflict("category_review_stale")
    original = previous.original_state if previous else snapshot
    if original["source"] == ResultSource.ANNOTATION_OVERRIDE:
        # Another field already owns the target's source; restore its underlying source.
        first = session.scalar(
            select(Annotation)
            .where(
                Annotation.thread_id == thread_id,
                Annotation.message_id == body.message_id,
                Annotation.status == "active",
            )
            .order_by(Annotation.id)
        )
        original = original | {"source": first.original_state["source"] if first else "live"}
    row = session.scalar(select(Classification).where(Classification.thread_id == thread_id))
    annotation = Annotation(
        thread_id=thread_id,
        message_id=body.message_id,
        stage=body.stage,
        field=body.field,
        action=action,
        old_value=snapshot["value"],
        new_value=body.value,
        original_state=original,
        reason=body.reason,
        created_by_id=user_id,
        supersedes_id=previous.id if previous else None,
        effective_config_id=row.effective_config_id if row else None,
    )
    if previous:
        invalidate_confirmations(
            session, [thread_id], reason="annotation_replaced", user_id=user_id
        )
        previous.status = "superseded"
        session.flush()
    else:
        invalidate_confirmations(session, [thread_id], reason="annotation_changed", user_id=user_id)
    session.add(annotation)
    _write(session, target, body.field, body.value, action=action)
    target.locked_fields = sorted(set(target.locked_fields) | {body.field})
    _set_source(target, ResultSource.ANNOTATION_OVERRIDE)
    _refresh(session, target, annotation, settings)
    return annotation


def revoke_annotation(
    session: Session, annotation_id: int, *, user_id: int, settings: Settings
) -> Annotation:
    lock_confirmation_changes(session)
    annotation = session.get(Annotation, annotation_id)
    if annotation is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    thread = lock_thread(session, annotation.thread_id)
    session.refresh(annotation)
    if annotation.status != "active":
        raise conflict("annotation_not_active")
    invalidate_confirmations(
        session, [annotation.thread_id], reason="annotation_revoked", user_id=user_id
    )
    target = _target(session, thread, annotation.message_id)
    state = annotation.original_state
    _write(session, target, annotation.field, state["value"], baseline=state)
    if not state["locked"]:
        target.locked_fields = [f for f in target.locked_fields if f != annotation.field]
    _set_source(
        target,
        ResultSource.ANNOTATION_OVERRIDE if target.locked_fields else ResultSource(state["source"]),
    )
    annotation.status = "revoked"
    annotation.revoked_by_id = user_id
    annotation.revoked_at = datetime.now(UTC)
    _refresh(session, target, annotation, settings)
    return annotation
