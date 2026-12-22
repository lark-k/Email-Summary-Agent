"""Snapshot counts at the cutover, separate from the current editable label decisions."""

from collections import defaultdict
from dataclasses import dataclass, field

from app.learning.history_baselines import AUTOMATIC, LICENSE
from app.learning.partitions import MIN_EVAL, MIN_PLATFORM_GROUPS, MIN_TRAIN_FOLDS
from app.models import Annotation, DatasetGroup
from app.models.enums import CategoryCode


@dataclass
class Counts:
    train: int = 0
    eval: int = 0
    isolated: int = 0
    train_with_text: int = 0
    eval_with_text: int = 0
    train_groups: set[int] = field(default_factory=set)
    eval_groups: set[int] = field(default_factory=set)
    train_folds: set[int] = field(default_factory=set)

    def add(self, group: DatasetGroup, has_text: bool, *, held: bool):
        if group.purpose == "train":
            self.train += 1
            self.train_with_text += has_text
            if has_text:
                self.train_groups.add(group.id)
                self.train_folds.add(group.fold)
        elif held:
            self.eval += 1
            self.eval_with_text += has_text
            if has_text:
                self.eval_groups.add(group.id)
        else:
            # Protected by the shared boundary but outside the exact platform cohort.
            self.isolated += 1

    def report(self, line: str, code: str) -> dict:
        train_gap = max(0, MIN_TRAIN_FOLDS - len(self.train_folds))
        if line == "platform":
            train_gap = (
                max(0, MIN_PLATFORM_GROUPS - len(self.train_groups))
                if code in (*AUTOMATIC, "unclassified")
                else None
            )
        return {
            "total": self.train + self.eval + self.isolated,
            "train": self.train,
            "eval": self.eval,
            "isolated": self.isolated,
            "train_with_text": self.train_with_text,
            "eval_with_text": self.eval_with_text,
            "train_groups_with_text": len(self.train_groups),
            "eval_groups_with_text": len(self.eval_groups),
            "train_folds_with_text": sorted(self.train_folds),
            "train_gap": train_gap,
            "eval_gap": max(0, MIN_EVAL - self.eval_with_text),
        }


class Cohorts:
    def __init__(self):
        self.license = defaultdict(Counts)
        self.platform = defaultdict(Counts)

    def add(self, label: Annotation, group: DatasetGroup, has_text: bool, holdout: bool):
        self.license[label.license_label].add(group, has_text, held=True)
        if label.platform_label:
            self.platform[label.platform_label].add(group, has_text, held=holdout)

    def report(self) -> dict:
        return {
            "minimums": {
                "license_train_folds": MIN_TRAIN_FOLDS,
                "platform_train_groups": MIN_PLATFORM_GROUPS,
                "eval_cases": MIN_EVAL,
            },
            "license": {k: self.license[k].report("license", k) for k in LICENSE},
            "platform": {k.value: self.platform[k].report("platform", k) for k in CategoryCode},
        }
