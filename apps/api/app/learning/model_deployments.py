"""Read and switch immutable classifier versions without folding in other pending edits."""

import hashlib

from sqlalchemy import select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.learning.annotations import conflict
from app.learning.configs import runtime_snapshot
from app.learning.datasets import Line
from app.models import ConfigAudit, EffectiveConfig, ModelBundle

LINES: tuple[Line, ...] = ("platform", "license")


def workflow_versions(config: EffectiveConfig) -> dict:
    return runtime_snapshot(config.snapshot)["workflows"]


def switched_line(active: EffectiveConfig, other: EffectiveConfig | None) -> Line | None:
    """Only expose the quick switch when nothing except one model selection differs."""
    if not other:
        return None
    before = runtime_snapshot(active.snapshot)
    after = runtime_snapshot(other.snapshot)
    left, right = before.pop("workflows"), after.pop("workflows")
    changed = [line for line in LINES if left[line] != right[line]]
    if before != after or len(changed) != 1:
        return None
    line = changed[0]
    ignored = {"models", "strategy"}
    if {k: v for k, v in left[line].items() if k not in ignored} != {
        k: v for k, v in right[line].items() if k not in ignored
    }:
        return None
    return line


def previous_switch(session: Session, active: EffectiveConfig) -> EffectiveConfig | None:
    previous = session.scalar(
        select(ConfigAudit.from_config_id)
        .where(
            ConfigAudit.action.in_(("activate", "rollback")),
            ConfigAudit.to_config_id == active.id,
        )
        .order_by(ConfigAudit.id.desc())
        .limit(1)
    )
    target = session.get(EffectiveConfig, previous) if previous else None
    return target if switched_line(active, target) else None


def check_registry(session: Session, settings: Settings, workflows: dict) -> None:
    """Verify the exact files needed after a cold start, even if inference is cached."""
    for line in LINES:
        for model in workflows[line]["models"]:
            if not model.get("registered"):
                continue
            bundle = session.scalar(
                select(ModelBundle).where(
                    ModelBundle.business_line == line,
                    ModelBundle.sha256 == model["version"],
                )
            )
            if model["provider"] != "f94" or not bundle or not settings.classification_url:
                raise conflict("deployment_bundle_unavailable")
            path = settings.model_bundle_dir / f"{bundle.sha256}.npz"
            try:
                with path.open("rb") as stream:
                    digest = hashlib.file_digest(stream, "sha256").hexdigest()
            except OSError:
                raise conflict("deployment_bundle_unavailable") from None
            if digest != bundle.sha256:
                raise conflict("deployment_bundle_unavailable")
