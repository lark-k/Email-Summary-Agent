"""Assign complete similarity groups once, sharing the boundary across both classifiers."""

from collections import Counter, defaultdict
from collections.abc import Collection
from dataclasses import dataclass, field

from sqlalchemy import or_, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, load_only

from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.learning.gate import GatePolicy
from app.learning.grouping_v1 import (
    clusters,
    digest,
    duplicate_reason,
    lookup_keys,
    permanent_signature,
    signature_hash,
)
from app.learning.isolation import Purpose, default_purpose
from app.models import Annotation, AnnotationConfirmation, DatasetFingerprint, DatasetGroup

N_FOLDS = 5
MIN_TRAIN_FOLDS = 3
MIN_EVAL = GatePolicy().min_cases_per_category
MIN_PLATFORM_GROUPS = 5


@dataclass
class Strata:
    license: set[str] = field(default_factory=set)
    platform: set[str] = field(default_factory=set)
    with_text: set[str] = field(default_factory=set)

    def add(self, annotation: Annotation, *, has_text: bool = True) -> None:
        if annotation.license_label:
            self.license.add(annotation.license_label)
            if has_text:
                self.with_text.add(annotation.license_label)
        if annotation.platform_label:
            self.platform.add(annotation.platform_label)


@dataclass(frozen=True)
class Assignment:
    purpose: Purpose
    fold: int


def stratify(
    labels: dict[str, Strata],
    fixed: dict[str, Assignment],
    requested: Purpose | None = None,
    *,
    fixed_platform: bool = False,
) -> dict[str, Assignment]:
    """Count independent groups, not individual votes. Existing partitions always win.

    Aim at 20% per label. Where feasible reserve the evaluation gate's 20 License
    groups while keeping at least three groups for training across different folds.
    Platform balancing can break ties but cannot consume a License training reserve.
    """
    result = dict(fixed)
    held = {key for key, side in fixed.items() if side.purpose == "eval" and key in labels}
    total_l = Counter(label for item in labels.values() for label in item.license)
    total_p = Counter(label for item in labels.values() for label in item.platform)
    need_l = {
        label: min(
            max(0, count - MIN_TRAIN_FOLDS),
            max(MIN_EVAL, round(count / 5)),
        )
        for label, count in total_l.items()
    }
    need_p = {
        label: min(max(0, count - MIN_PLATFORM_GROUPS), round(count / 5))
        for label, count in total_p.items()
    }

    # Historical trackers include subject-only cases. Protect enough usable
    # groups for the License gate without filling a second platform cohort.
    usable = Counter(label for item in labels.values() for label in item.with_text)
    need_text = {label: min(MIN_EVAL, n - MIN_TRAIN_FOLDS) for label, n in usable.items()}

    room_l = {label: count - MIN_TRAIN_FOLDS for label, count in total_l.items()}
    room_p = {label: count - MIN_PLATFORM_GROUPS for label, count in total_p.items()}

    def reserve(key: str) -> None:
        for label in labels[key].with_text:
            need_text[label] -= 1
            usable[label] -= 1
        for label in labels[key].license:
            need_l[label] -= 1
            room_l[label] -= 1
        for label in labels[key].platform:
            need_p[label] -= 1
            room_p[label] -= 1

    for key in held:
        reserve(key)
    if requested is None:
        # Groups with the same labels have the same priority. Rank only the
        # next group in each bucket, even when importing thousands of records.
        buckets = defaultdict(list)
        for key in sorted(labels.keys() - fixed.keys()):
            item = labels[key]
            buckets[
                frozenset(item.license), frozenset(item.platform), frozenset(item.with_text)
            ].append(key)

        def rank(bucket: tuple[frozenset[str], ...]) -> tuple[int, int, int, int, str]:
            license_labels, platform, available = bucket
            text_gain = sum(need_text[label] > 0 for label in available)
            license_gain = sum(need_l[label] > 0 for label in license_labels)
            platform_gain = sum(need_p[label] > 0 for label in platform)
            scarce = sum(room_p[label] <= 0 for label in platform)
            if (
                any(room_l[label] <= 0 for label in license_labels)
                or any(usable[label] <= MIN_TRAIN_FOLDS for label in available)
                or (
                    not license_gain
                    and not text_gain
                    and (fixed_platform or scarce or not platform_gain)
                )
            ):
                return (0, 0, 0, 0, "")
            return (text_gain, license_gain, -scarce, platform_gain, buckets[bucket][-1])

        while buckets:
            best = max(buckets, key=rank)
            if not rank(best)[-1]:
                break
            selected = buckets[best].pop()
            if not buckets[best]:
                del buckets[best]
            held.add(selected)
            reserve(selected)

    counts: Counter[tuple[str, int]] = Counter()

    def count_fold(key: str, assignment: Assignment) -> None:
        if assignment.purpose == "train":
            for label in labels[key].license:
                counts[label, assignment.fold] += 1

    for key, assignment in fixed.items():
        if key in labels:
            count_fold(key, assignment)
    for key in sorted(labels.keys() - fixed.keys()):
        preferred = int(digest(key), 16) % N_FOLDS
        fold = min(
            range(N_FOLDS),
            key=lambda n: (
                sum(counts[label, n] for label in labels[key].license),
                (n - preferred) % N_FOLDS,
            ),
        )
        assignment = Assignment(requested or ("eval" if key in held else "train"), fold)
        result[key] = assignment
        count_fold(key, assignment)
    return result


@dataclass
class Sample:
    annotation: Annotation
    category: str
    fingerprints: dict
    split_key: str
    has_text: bool = True


def _matches(session: Session, thread_id: int, signature: dict):
    """Also remember moved annotations when a late reply joined two conversations."""
    previous = (
        select(AnnotationConfirmation.group_id)
        .join(Annotation)
        .where(Annotation.thread_id == thread_id)
    )
    rows = session.scalars(
        select(DatasetFingerprint)
        .options(
            load_only(
                DatasetFingerprint.thread_id,
                DatasetFingerprint.group_id,
                DatasetFingerprint.fingerprints,
            )
        )
        .execution_options(yield_per=64)
        .where(
            or_(
                DatasetFingerprint.thread_id == thread_id,
                DatasetFingerprint.lookup_keys.overlap(lookup_keys(signature)),
            )
        )
        .order_by(DatasetFingerprint.id)
    )
    for row in rows:
        reason = (
            "same_thread"
            if row.thread_id == thread_id
            else duplicate_reason(signature, row.fingerprints)
        )
        if reason:
            yield row.group_id, reason
    for group_id in session.scalars(previous.distinct()):
        if group_id is not None:
            yield group_id, "same_thread"


def _existing(
    session: Session,
    ids: list[int],
    samples: dict[int, tuple[int, dict]],
    requested: Purpose | None,
) -> DatasetGroup | None:
    matches = {}
    for i in ids:
        for group_id, reason in _matches(session, *samples[i]):
            matches.setdefault(group_id, reason)
    if not matches:
        return None
    if len(matches) > 1:
        # A late bridge between committed groups cannot silently reassign either side.
        raise conflict("dataset_group_collision")
    group_id, reason = next(iter(matches.items()))
    group = session.get_one(DatasetGroup, group_id)
    if requested and requested != group.purpose:
        source = session.scalar(
            select(AnnotationConfirmation.annotation_id)
            .where(AnnotationConfirmation.group_id == group_id)
            .order_by(AnnotationConfirmation.id)
        )
        raise AppError(
            ErrorCode.CONFLICT,
            409,
            [
                {
                    "code": "cross_purpose_duplicate",
                    "match": reason,
                    "annotation_id": source,
                    "purpose": group.purpose,
                }
            ],
        )
    return group


def assign_groups(
    session: Session,
    entries: list[Sample],
    purpose: Purpose | None,
    *,
    held_out: Collection[int] = (),
) -> dict[int, DatasetGroup]:
    """Called under the isolation lock. Keep every distinct input snapshot permanently."""
    samples = {
        i: (entry.annotation.thread_id, permanent_signature(entry.fingerprints))
        for i, entry in enumerate(entries)
    }
    groups = {}
    members = defaultdict(list)
    labels: dict[str, Strata] = defaultdict(Strata)
    fixed = {}
    for indices in clusters(samples):
        protected = any(entries[i].annotation.id in held_out for i in indices)
        if protected and purpose == "train":
            raise conflict("cross_purpose_duplicate")
        group = _existing(session, indices, samples, "eval" if protected else purpose)
        key = group.split_key if group else min(entries[i].split_key for i in indices)
        if group:
            groups[key] = group
            fixed[key] = Assignment(group.purpose, group.fold)
        elif protected:
            fixed[key] = Assignment("eval", int(digest(key), 16) % N_FOLDS)
        for i in indices:
            members[key].append(i)
            labels[key].add(entries[i].annotation, has_text=entries[i].has_text)

    # A non-classification correction may lack a human label. Use the
    # historical stable hash for that group, even in a mixed selection.
    if purpose is None:
        for key in members.keys() - fixed.keys():
            if not labels[key].license and not labels[key].platform:
                category = entries[members[key][0]].category
                fixed[key] = Assignment(
                    default_purpose(category, key), int(digest(key), 16) % N_FOLDS
                )

    pending = members.keys() - fixed.keys()
    if pending and (
        purpose is None or (purpose == "train" and any(labels[k].license for k in pending))
    ):
        rows = session.execute(
            select(DatasetGroup, Annotation)
            .select_from(DatasetGroup)
            .options(
                load_only(
                    Annotation.field,
                    Annotation.license_label,
                    Annotation.is_license,
                    Annotation.new_value,
                )
            )
            .join(AnnotationConfirmation, AnnotationConfirmation.group_id == DatasetGroup.id)
            .join(Annotation, Annotation.id == AnnotationConfirmation.annotation_id)
            .where(
                AnnotationConfirmation.active, Annotation.field.in_(("business_label", "category"))
            )
        )
        for group, annotation in rows:
            fixed[group.split_key] = Assignment(group.purpose, group.fold)
            labels[group.split_key].add(annotation)

    plan = stratify(labels, fixed, purpose, fixed_platform=bool(held_out))
    for key in sorted(members.keys() - groups.keys()):
        groups[key] = DatasetGroup(split_key=key, purpose=plan[key].purpose, fold=plan[key].fold)
        session.add(groups[key])
    session.flush()
    assigned = {}
    fingerprints = []
    for key, indices in members.items():
        for i in indices:
            thread_id, signature = samples[i]
            fingerprints.append(
                {
                    "thread_id": thread_id,
                    "group_id": groups[key].id,
                    "input_hash": signature_hash(signature),
                    "lookup_keys": lookup_keys(signature),
                    "fingerprints": signature,
                }
            )
            assigned[entries[i].annotation.id] = groups[key]
    if fingerprints:
        session.execute(insert(DatasetFingerprint).on_conflict_do_nothing(), fingerprints)
    return assigned
