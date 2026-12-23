"""One transaction to cut over from the historical trackers to platform-only labeling."""

import re
from collections import Counter
from typing import Annotated, Self

from pydantic import BaseModel, ConfigDict, Field, NonNegativeInt, model_validator
from sqlalchemy import select
from sqlalchemy.orm import Session, selectinload

from app.core.config import Settings
from app.learning.annotations import conflict
from app.learning.audit import record
from app.learning.configs import active_config, config_hash, runtime_snapshot
from app.learning.confirmations import new_confirmation, partition_input
from app.learning.eval_cases import build_eval_case, customer_parts
from app.learning.history_baselines import LICENSE, SHA256, Experiment, verify_baselines
from app.learning.history_report import Cohorts
from app.learning.isolation import lock_confirmation_changes
from app.learning.partitions import Sample, assign_groups
from app.learning.restrictions import Restrictions
from app.models import (
    UNCLASSIFIED_CODE,
    Annotation,
    AnnotationDecision,
    AppUser,
    Category,
    Classification,
    HistoricalAnnotation,
    HistoricalImport,
    Message,
    Thread,
)
from app.models.enums import CategoryCode, UserRole

BATCH = "f94-trackers-v1"
TRACKER = r"^email-group(-2025)?/(rosetta|support)-group-tracker\.xlsx$"
MANIFESTS = {"12.17-platform/predictions-group.csv", "12.17-platform-focus/tables/holdout-521.csv"}
RowNumber = Annotated[int, Field(ge=2)]


class Source(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    file: str = Field(pattern=TRACKER)
    row: RowNumber


class Label(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    archive_id: SHA256
    is_license: bool
    value: str
    sources: list[Source] = Field(min_length=1)
    holdout_row: RowNumber | None

    @model_validator(mode="after")
    def valid_branch(self) -> Self:
        if self.is_license:
            if self.holdout_row is not None or self.value not in LICENSE:
                raise ValueError("Invalid License label or holdout membership")
        elif self.value not in set(CategoryCode):
            raise ValueError("Invalid platform category")
        return self


class Archive(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True)

    rows: list[Label] = Field(min_length=1)
    blank: NonNegativeInt
    files: dict[str, SHA256]

    @model_validator(mode="after")
    def unique_rows(self) -> Self:
        keys = [row.archive_id for row in self.rows]
        sources = [(s.file, s.row) for row in self.rows for s in row.sources]
        held = [row.holdout_row for row in self.rows if row.holdout_row]
        if any(len(group) != len(set(group)) for group in (keys, sources, held)):
            raise ValueError("Repeated source, conversation or holdout row")
        if {file for file, _ in sources} | MANIFESTS != self.files.keys():
            raise ValueError("Unexpected or missing source manifest")
        return self


class Delivery(Archive):
    experiment: Experiment

    def verify(self) -> dict:
        """Reject incomplete deliveries before taking the isolation lock."""
        license_counts = Counter(
            row.value if row.is_license else UNCLASSIFIED_CODE for row in self.rows
        )
        platform_counts = Counter(row.value for row in self.rows if not row.is_license)
        held = {row.holdout_row for row in self.rows if row.holdout_row}
        if (
            len(self.rows) != 3846
            or sum(platform_counts.values()) != 2839
            or license_counts[UNCLASSIFIED_CODE] != 2862
            or held != set(range(2, 523))
            or self.blank != 15
            or sum(len(row.sources) for row in self.rows) != 3854
            or len(self.files) != 6
        ):
            raise ValueError("Incomplete tracker delivery")
        return verify_baselines(self.experiment, license_counts, platform_counts)


def _threads(session: Session, keys: set[str]) -> dict[str, Thread]:
    refs = session.execute(
        select(Message.source_ref, Message.thread_id).where(Message.source_ref.like("archive:%"))
    )
    ids = {}
    for ref, thread_id in refs:
        parts = ref.split(":")
        if len(parts) != 3 or parts[1] not in keys:
            continue
        if thread_id is None or ids.setdefault(parts[1], thread_id) != thread_id:
            raise conflict("archive_ambiguous_thread")
    if ids.keys() != keys:
        raise conflict("archive_missing_thread")
    if len(set(ids.values())) != len(keys):
        raise conflict("archive_merged_threads")
    messages = selectinload(Thread.messages).load_only(
        Message.thread_id,
        Message.source_ref,
        Message.rfc_message_id,
        Message.gmail_thread_id,
        Message.dedup_key,
        Message.internal_date,
        Message.from_address,
        Message.sender_kind,
        Message.subject,
        Message.cleaned_body,
        Message.body_text,
        Message.bodies_expired_at,
    )
    threads = session.scalars(
        select(Thread)
        .where(Thread.id.in_(ids.values()))
        .order_by(Thread.id)
        .with_for_update()
        # A previous read may still contain the membership from before a merge.
        .execution_options(populate_existing=True)
        .options(
            messages.selectinload(Message.exclusion),
            messages.selectinload(Message.group_links),
            selectinload(Thread.classification).load_only(Classification.is_marketing),
        )
    )
    rules = Restrictions.load(session)
    by_id = {}
    for thread in threads:
        if rules.blocks(thread) or any(m.bodies_expired_at for m in thread.messages):
            raise conflict("archive_input_restricted")
        by_id[thread.id] = thread
    if session.scalar(
        select(Annotation.id)
        .where(Annotation.thread_id.in_(ids.values()), Annotation.field == "business_label")
        .limit(1)
    ) or session.scalar(
        select(AnnotationDecision.id)
        .where(
            AnnotationDecision.thread_id.in_(ids.values()),
            AnnotationDecision.field == "business_label",
        )
        .limit(1)
    ):
        raise conflict("archive_existing_label")
    result = {}
    for key, thread_id in ids.items():
        thread = by_id.get(thread_id)
        if (
            not thread
            or not thread.messages
            or any(not (m.source_ref or "").startswith(f"archive:{key}:") for m in thread.messages)
        ):
            raise conflict("archive_merged_threads")
        result[key] = thread
    return result


def _author(session: Session, handle: str) -> AppUser:
    # A historical attribution must not grant access or impersonate a real account.
    email = f"{handle}@history.invalid"
    if session.scalar(select(AppUser.id).where(AppUser.email == email)):
        raise conflict("archive_identity_exists")
    author = AppUser(name=handle, email=email, role=UserRole.VIEWER, enabled=False)
    session.add(author)
    session.flush()
    return author


def install(
    session: Session, data: Archive, baselines: dict, *, annotator: str, settings: Settings
) -> tuple[HistoricalImport, bool]:
    """Called after source validation. The caller commits only on explicit application."""
    if not re.fullmatch(r"[a-z0-9][a-z0-9_.-]{0,62}", annotator):
        raise ValueError("Invalid attribution handle")
    digest = config_hash([annotator, data.model_dump(), baselines])
    lock_confirmation_changes(session)
    previous = session.get(HistoricalImport, BATCH)
    if previous:
        if previous.digest != digest:
            raise conflict("archive_already_closed")
        return previous, False
    threads = _threads(session, {row.archive_id for row in data.rows})
    author = _author(session, annotator)
    categories = dict(session.execute(select(Category.code, Category.name)).all())
    samples = []
    inputs = {}
    for row in data.rows:
        thread = threads[row.archive_id]
        label = Annotation(
            thread_id=thread.id,
            stage="classification",
            field="business_label",
            old_value=None,
            new_value=row.value,
            original_state={},
            created_by_id=author.id,
            is_license=row.is_license,
            license_label=row.value if row.is_license else UNCLASSIFIED_CODE,
            subtype=None if row.is_license else categories[row.value],
        )
        session.add(label)
        messages = sorted(thread.messages, key=lambda m: (m.internal_date, m.dedup_key))
        inputs[thread.id] = customer_parts(messages, settings, keep_opening=True)
        samples.append(
            Sample(
                label,
                label.platform_label or UNCLASSIFIED_CODE,
                *partition_input(thread, messages),
                has_text=bool(inputs[thread.id]),
            )
        )
    session.flush()
    held = {
        sample.annotation.id
        for row, sample in zip(data.rows, samples, strict=True)
        if row.holdout_row
    }
    groups = assign_groups(session, samples, None, held_out=held)
    confirmations = []
    for sample in samples:
        label = sample.annotation
        session.add(
            AnnotationDecision(
                thread_id=label.thread_id,
                field=label.field,
                status="labeled",
                annotation_id=label.id,
            )
        )
        confirmations.append(
            new_confirmation(
                label,
                category=sample.category,
                fingerprints=sample.fingerprints,
                group=groups[label.id],
                user_id=author.id,
            )
        )
    session.add_all(confirmations)
    session.flush()

    cohorts = Cohorts()
    history = []
    assignments = []
    for row, sample, confirmation in zip(data.rows, samples, confirmations, strict=True):
        label = sample.annotation
        group = groups[label.id]
        thread = threads[row.archive_id]
        parts = inputs[thread.id]
        platform = row.holdout_row is not None
        assignments.append((row.archive_id, group.split_key, group.purpose, group.fold, platform))
        if platform and group.purpose != "eval":
            raise conflict("archive_holdout_in_train")
        if group.purpose == "eval":
            session.add(
                build_eval_case(
                    confirmation,
                    label,
                    subject=thread.subject,
                    parts=parts,
                    settings=settings,
                    platform=platform,
                    is_marketing=bool(thread.classification and thread.classification.is_marketing),
                )
            )
        history.append(
            HistoricalAnnotation(
                batch=BATCH,
                archive_id=row.archive_id,
                annotation_id=label.id,
                confirmation_id=confirmation.id,
                group_id=group.id,
                holdout_row=row.holdout_row,
                sources=[s.model_dump() for s in row.sources],
                has_customer_text=bool(parts),
            )
        )
        cohorts.add(label, group, bool(parts), platform)
    labeled = sum(len(row.sources) for row in data.rows)
    summary = {
        "annotator": annotator,
        "files": data.files,
        "source_rows": labeled + data.blank,
        "blank": data.blank,
        "duplicates": labeled - len(data.rows),
        "total": len(data.rows),
        "holdout": len(held),
        "groups": len({g.id for g in groups.values()}),
        "assignment_sha256": config_hash(sorted(assignments)),
        **cohorts.report(),
    }
    batch = HistoricalImport(
        name=BATCH, digest=digest, author_id=author.id, summary=summary, baselines=baselines
    )
    session.add(batch)
    session.flush()
    session.add_all(history)
    record(
        session,
        actor_id=None,
        action="historical_annotations_imported",
        subject_type="historical_import",
        subject_id=BATCH,
        after={
            "count": len(history),
            "author_id": author.id,
            "digest": digest,
            "platform_holdout": len(held),
        },
    )
    return batch, True


def historical_report(session: Session) -> dict | None:
    batch = session.get(HistoricalImport, BATCH)
    if not batch:
        return None
    config = active_config(session)
    workflows = runtime_snapshot(config.snapshot)["workflows"] if config else {}
    baselines = {}
    for line, baseline in batch.baselines.items():
        models = workflows.get(line, {}).get("models", [])
        baselines[line] = {
            **baseline,
            "matches_active": any(m.get("version") == baseline["model_sha256"] for m in models),
        }
    return {
        "name": batch.name,
        "digest": batch.digest,
        "imported_at": batch.created_at,
        "summary": batch.summary,
        "baselines": baselines,
    }
