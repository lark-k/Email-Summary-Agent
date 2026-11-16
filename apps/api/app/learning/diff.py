"""Field-level differences between two configuration snapshots and their example sets."""

from dataclasses import dataclass
from typing import Any, Literal

from sqlalchemy.orm import Session

from app.models import ExampleSetVersion

ChangeKind = Literal["added", "removed", "changed"]
# Prefer a readable identity when a keyed list item names itself.
LABEL_KEYS = ("code", "address", "name")


@dataclass(frozen=True)
class Change:
    path: tuple[str, ...]
    kind: ChangeKind
    before: Any = None
    after: Any = None


def _keyed(value: Any) -> bool:
    """A list of records with unique ids, such as groups and categories."""
    if not isinstance(value, list) or not all(isinstance(v, dict) and "id" in v for v in value):
        return False
    return len({v["id"] for v in value}) == len(value)


def _label(item: dict[str, Any]) -> str:
    return next((str(item[k]) for k in LABEL_KEYS if item.get(k)), f"#{item['id']}")


def _pairs(before: Any, after: Any) -> list[tuple[str, Any, Any]] | None:
    """Matching members of two containers, missing ones as `...`; None when not comparable."""
    if isinstance(before, dict) and isinstance(after, dict):
        keys = sorted(before.keys() | after.keys())
        return [(str(k), before.get(k, ...), after.get(k, ...)) for k in keys]
    if (before == [] or _keyed(before)) and (after == [] or _keyed(after)) and (before or after):
        old = {v["id"]: v for v in before}
        new = {v["id"]: v for v in after}
        return [
            (_label(new.get(i) or old[i]), old.get(i, ...), new.get(i, ...))
            for i in sorted(old.keys() | new.keys())
        ]
    return None


def snapshot_changes(before: Any, after: Any, path: tuple[str, ...] = ()) -> list[Change]:
    """Changed leaves; records with ids match by id, other lists compare as one value."""
    if before == after:
        return []
    pairs = _pairs(before, after)
    if pairs is None:
        return [Change(path, "changed", before, after)]
    changes: list[Change] = []
    for key, old, new in pairs:
        if old is ...:
            changes.append(Change((*path, key), "added", after=new))
        elif new is ...:
            changes.append(Change((*path, key), "removed", before=old))
        else:
            changes.extend(snapshot_changes(old, new, (*path, key)))
    return changes


def set_members(session: Session, version_id: int | None) -> list[int]:
    """Example ids declared by an immutable set version, in their order."""
    if version_id is None:
        return []
    version = session.get_one(ExampleSetVersion, version_id)
    return [m["example_id"] for m in version.snapshot["members"]]
