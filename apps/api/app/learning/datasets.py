"""Current dataset membership, distinct from the immutable cutover report.

The decision, not an assignment, prediction or old confirmation, selects the label.
Summary, search and detail must use the same projection and visibility rules.
"""

from typing import Literal

from sqlalchemy import and_, case, func, or_, select
from sqlalchemy.dialects.postgresql import aggregate_order_by
from sqlalchemy.orm import Session, aliased

from app.learning.history_baselines import AUTOMATIC, LICENSE
from app.learning.partitions import MIN_EVAL, MIN_PLATFORM_GROUPS, MIN_TRAIN_FOLDS
from app.learning.restrictions import Restrictions
from app.models import (
    Annotation,
    AnnotationAssignment,
    AnnotationConfirmation,
    AnnotationDecision,
    AppUser,
    Category,
    DatasetGroup,
    EvalCase,
    HistoricalAnnotation,
    Message,
    MessageGroup,
    Thread,
)
from app.models.enums import CategoryCode, SenderKind, UserRole

Line = Literal["platform", "license"]
Partition = Literal["train", "eval", "isolated", "pending"]
Availability = Literal["available", "missing", "expired", "disabled", "not_frozen", "restricted"]


def _labels(user: AppUser, line: Line, thread_id: int | None):
    decision = AnnotationDecision
    query = (
        select(
            Thread.id.label("thread_id"),
            Thread.subject,
            func.coalesce(Thread.last_customer_message_at, Thread.last_message_at).label("last_at"),
            Annotation.id.label("annotation_id"),
            Annotation.field,
            Annotation.subtype,
            # The platform target is a JSON scalar, including plain category corrections.
            (
                Annotation.new_value[()].astext if line == "platform" else Annotation.license_label
            ).label("category"),
            # In License, the target for a platform decision is "unclassified".
            # Keep the original human label visible alongside that target.
            Category.name.label("platform_name"),
            Category.name_zh.label("platform_name_zh"),
            decision.status.label("review_status"),
            decision.reviewed_at,
            decision.reviewed_by_id,
        )
        .select_from(Thread)
        .join(decision, decision.thread_id == Thread.id)
        .join(Annotation, Annotation.id == decision.annotation_id)
        .outerjoin(
            Category,
            and_(
                Annotation.is_license.is_not(True),
                Category.code == Annotation.new_value[()].astext,
            ),
        )
        .where(
            Annotation.status == "active",
            decision.message_id.is_(None),
            decision.status.in_(("labeled", "reviewed")),
        )
    )
    if thread_id is not None:
        query = query.where(Thread.id == thread_id)
    if line == "license":
        # Non-License business labels explicitly carry the negative target.
        query = query.where(
            decision.field == "business_label", Annotation.license_label.is_not(None)
        )
    else:
        # A separate category correction cannot duplicate or override an independent
        # business decision, including one that is still disputed.
        business = aliased(AnnotationDecision)
        has_label = (
            select(business.id)
            .where(
                business.thread_id == Thread.id,
                business.message_id.is_(None),
                business.field == "business_label",
                business.status != "unlabeled",
            )
            .exists()
        )
        query = query.where(
            or_(
                and_(decision.field == "business_label", Annotation.is_license.is_(False)),
                and_(decision.field == "category", ~has_label),
            )
        )
    if user.role != UserRole.ADMIN:
        # An unfinished second pass is blind too. Filter before counting or
        # searching so even a single-category count cannot reveal a colleague's vote.
        grants = (
            select(AnnotationAssignment.thread_id)
            .where(
                AnnotationAssignment.assignee_id == user.id,
                AnnotationAssignment.released_at.is_(None),
            )
            .group_by(AnnotationAssignment.thread_id)
            .having(func.bool_and(AnnotationAssignment.annotation_id.is_not(None)))
        )
        query = query.where(
            user.role == UserRole.ANNOTATOR,
            decision.field == "business_label",
            Thread.id.in_(grants),
        )
    return query.cte("dataset_labels")


def _source_text(labels, limit: int, *, include_text: bool):
    """Mirror customer_parts(keep_opening=True) without loading bodies into the API."""
    order = (Message.internal_date, Message.dedup_key)
    ranked = (
        select(
            Message.thread_id,
            *([Message.cleaned_body] if include_text else []),
            Message.cleaned_body.is_(None).label("missing"),
            Message.bodies_expired_at.is_not(None).label("expired"),
            func.row_number().over(partition_by=Message.thread_id, order_by=order).label("first"),
            func.row_number()
            .over(partition_by=Message.thread_id, order_by=[col.desc() for col in order])
            .label("last"),
        )
        .join(labels, labels.c.thread_id == Message.thread_id)
        .where(
            Message.sender_kind == SenderKind.CUSTOMER,
            ~Message.exclusion.has(),
            or_(Message.cleaned_body.is_(None), Message.cleaned_body.op("~")(r"\S")),
        )
        .subquery()
    )
    query = select(
        ranked.c.thread_id,
        func.bool_or(ranked.c.expired).label("expired"),
        func.bool_and(~ranked.c.missing).label("has_body"),
    )
    if include_text:
        query = query.add_columns(
            func.array_agg(aggregate_order_by(ranked.c.cleaned_body, ranked.c.first)).label("parts")
        )
    return (
        query.where(or_(ranked.c.first == 1, ranked.c.last < limit))
        .group_by(ranked.c.thread_id)
        .subquery()
    )


def restriction_filter(rules: Restrictions, thread_id):
    conditions = []
    if rules.threads:
        conditions.append(thread_id.in_([int(t) for t in rules.threads if t.isdecimal()]))
    filters = []
    if rules.senders:
        filters.append(func.lower(Message.from_address).in_(rules.senders))
    if rules.domains:
        filters.append(
            func.split_part(func.lower(Message.from_address), "@", -1).in_(rules.domains)
        )
    if rules.groups:
        filters.append(
            Message.id.in_(
                select(MessageGroup.message_id).where(
                    MessageGroup.mail_group_id.in_([int(g) for g in rules.groups if g.isdecimal()])
                )
            )
        )
    if filters:
        conditions.append(thread_id.in_(select(Message.thread_id).where(or_(*filters))))
    return or_(*conditions) if conditions else False


def members(
    session: Session,
    user: AppUser,
    line: Line,
    *,
    limit: int,
    thread_id: int | None = None,
    include_text: bool = False,
):
    labels = _labels(user, line, thread_id)
    source = _source_text(labels, limit, include_text=include_text)
    confirm = AnnotationConfirmation
    # Holdout membership belongs to the conversation, including after a new
    # vote replaces the original imported label or the use is reconfirmed.
    history = (
        select(
            Annotation.thread_id,
            func.bool_or(HistoricalAnnotation.holdout_row.is_not(None)).label("held"),
        )
        .join(HistoricalAnnotation, HistoricalAnnotation.annotation_id == Annotation.id)
        .group_by(Annotation.thread_id)
        .subquery()
    )
    partition = case(
        (confirm.id.is_(None), "pending"),
        (DatasetGroup.purpose == "train", "train"),
        (and_(line == "platform", history.c.held.is_(False)), "isolated"),
        else_="eval",
    )
    # An expired mailbox body and a disabled frozen case are independent.
    # A retained evaluation input may outlive its original messages.
    availability = case(
        (restriction_filter(Restrictions.load(session), labels.c.thread_id), "restricted"),
        (EvalCase.disabled_at.is_not(None), "disabled"),
        (EvalCase.text.op("~")(r"\S"), "available"),
        (source.c.expired, "expired"),
        (or_(EvalCase.id.is_not(None), ~func.coalesce(source.c.has_body, False)), "missing"),
        (confirm.purpose == "eval", "not_frozen"),
        else_="available",
    )
    return (
        select(
            labels,
            partition.label("dataset"),
            availability.label("availability"),
            confirm.id.label("confirmation_id"),
            confirm.confirmed_at,
            DatasetGroup.id.label("group_id"),
            DatasetGroup.fold,
            history.c.held,
            EvalCase.id.label("case_id"),
            *([source.c.parts] if include_text else []),
        )
        .select_from(labels)
        .outerjoin(source, source.c.thread_id == labels.c.thread_id)
        .outerjoin(history, history.c.thread_id == labels.c.thread_id)
        .outerjoin(confirm, and_(confirm.annotation_id == labels.c.annotation_id, confirm.active))
        .outerjoin(DatasetGroup, DatasetGroup.id == confirm.group_id)
        .outerjoin(EvalCase, EvalCase.confirmation_id == confirm.id)
        .subquery("dataset_members")
    )


def coverage(session: Session, rows, line: Line):
    c = rows.c
    train = c.dataset == "train"
    evaluation = c.dataset == "eval"
    usable = c.availability == "available"
    query = select(
        c.category,
        func.count().filter(train).label("train"),
        func.count().filter(train & usable).label("train_with_text"),
        func.count().filter(evaluation).label("eval"),
        func.count().filter(evaluation & usable).label("eval_with_text"),
        func.count().filter(c.dataset == "isolated").label("isolated"),
        func.count().filter(c.dataset == "pending").label("pending"),
        func.count(func.distinct(c.group_id if line == "platform" else c.fold))
        .filter(train & usable)
        .label("train_units"),
    ).group_by(c.category)
    counts = {row["category"]: dict(row) for row in session.execute(query).mappings()}
    codes = list(LICENSE) if line == "license" else [item.value for item in CategoryCode]
    codes.extend(sorted(counts.keys() - set(codes)))
    names = {}
    if line == "platform":
        names = {
            row.code: row
            for row in session.execute(
                select(Category.code, Category.name, Category.name_zh).where(
                    Category.code.in_(codes)
                )
            )
        }
    for code in codes:
        values = counts.get(code, {"category": code})
        minimum = MIN_TRAIN_FOLDS
        if line == "platform":
            minimum = MIN_PLATFORM_GROUPS if code in (*AUTOMATIC, "unclassified") else None
        yield {
            **values,
            "name": names[code].name if code in names else None,
            "name_zh": names[code].name_zh if code in names else None,
            "train_minimum": minimum,
            "train_gap": max(0, minimum - values.get("train_units", 0)) if minimum else None,
            "eval_gap": max(0, MIN_EVAL - values.get("eval_with_text", 0)),
        }
