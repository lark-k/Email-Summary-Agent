"""Canonical snapshots and the candidate boundary for processing settings.

Console tables are the editable working copy. Processing reads the active snapshot;
editing the working copy only moves the candidate pointer. Activation belongs to the
evaluation gate, not to these helpers.
"""

import hashlib
import json
import re
from dataclasses import fields, is_dataclass
from enum import Enum
from typing import Any

import structlog
from sqlalchemy import select, text
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.llm.factory import MODEL_FIELDS, pinned_model, summary_provider
from app.llm.prompt import load_prompt_rules, prompt_contract
from app.models import (
    AppSetting,
    BatchJob,
    Category,
    ConfigAudit,
    FilterEntry,
    MailGroup,
    PriorityRule,
)
from app.models.app_setting import SETTINGS_ROW_ID
from app.models.effective_config import ConfigState, EffectiveConfig, PipelineVersion
from app.pipeline.cleaning import CleaningRules, HeaderBlock, load_cleaning_rules
from app.pipeline.filters import FilterRules
from app.pipeline.workflow_config import Workflows

logger = structlog.get_logger(__name__)

CONFIG_LOCK = 503004299811


def runtime_snapshot(snapshot: dict[str, Any]) -> dict[str, Any]:
    """Read a historical snapshot without changing its stored content or hash.

    Pre-workflow configurations use the fixed platform and License defaults. Only
    supported LLM fields can reach the client or a candidate derived from history.
    """
    data = dict(snapshot)
    for key in ("retrieval", "embedding", "example_set_version_id"):
        data.pop(key, None)
    data["model"] = pinned_model(snapshot)
    if not data.get("workflows"):
        data["workflows"] = Workflows().model_dump(mode="json")
    return data


def json_value(value: Any) -> Any:
    if isinstance(value, Enum):
        return value.value
    if isinstance(value, re.Pattern):
        return {"pattern": value.pattern, "flags": value.flags}
    if is_dataclass(value) and not isinstance(value, type):
        return {f.name: json_value(getattr(value, f.name)) for f in fields(value)}
    if isinstance(value, dict):
        return {str(k): json_value(v) for k, v in value.items()}
    if isinstance(value, (set, frozenset)):
        return sorted(json_value(v) for v in value)
    if isinstance(value, (list, tuple)):
        return [json_value(v) for v in value]
    return value


def canonical_json(value: Any) -> str:
    return json.dumps(
        json_value(value),
        ensure_ascii=False,
        sort_keys=True,
        separators=(",", ":"),
        allow_nan=False,
    )


def config_hash(value: Any) -> str:
    return hashlib.sha256(canonical_json(value).encode("utf-8")).hexdigest()


def lock_configs(session: Session) -> None:
    # Always before locking editable settings rows; serializes bootstrap and edits.
    session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": CONFIG_LOCK})


def active_config(session: Session) -> EffectiveConfig | None:
    active_id = session.scalar(select(ConfigState.active_id).where(ConfigState.id == 1))
    return session.get(EffectiveConfig, active_id) if active_id is not None else None


def _local_defaults(settings: Settings) -> bool:
    # An already deployed Gmail pipeline must still go through its release gate.
    return settings.mail_source == "file" and bool(settings.classification_url)


def working_snapshot(session: Session, settings: Settings) -> dict[str, Any]:
    """Read editable values directly: never accidentally snapshot the active reader."""
    general = session.get(AppSetting, SETTINGS_ROW_ID)
    domains = general.company_domains if general is not None else None
    prompt = load_prompt_rules(settings.llm_prompt_file)
    filters = FilterRules.from_settings(settings).with_entries(
        session.scalars(select(FilterEntry).order_by(FilterEntry.id))
    )
    open_categories = list(
        session.scalars(
            select(Category)
            .where(Category.archived_at.is_(None))
            .order_by(Category.sort_order, Category.id)
        )
    )
    open_ids = {category.id for category in open_categories}
    snapshot = json_value(
        {
            "schema_version": 1,
            "pipeline": {
                "prompt_rules": prompt.model_dump(mode="json"),
                "prompt_contract": prompt_contract(prompt),
                "categories": [
                    {
                        "id": c.id,
                        "code": c.code,
                        "name": c.name,
                        "name_zh": c.name_zh,
                        "description": c.description_en,
                        "description_zh": c.description_zh,
                        "sort_order": c.sort_order,
                    }
                    for c in open_categories
                ],
                "cleaning_rules": load_cleaning_rules(settings.cleaning_rules_file),
            },
            "company_domains": sorted(
                set(domains if domains is not None else settings.company_domains)
            ),
            "groups": [
                {
                    "id": g.id,
                    "address": g.address,
                    "list_id": g.list_id,
                    "name": g.name,
                    "enabled": g.enabled,
                }
                for g in session.scalars(select(MailGroup).order_by(MailGroup.id))
            ],
            "filters": filters,
            "priority": {
                "defaults": {
                    str(r.category_id): r.priority.value
                    for r in session.scalars(select(PriorityRule).order_by(PriorityRule.id))
                    if r.category_id in open_ids
                },
                "boost": {
                    "enabled": settings.priority_boost_enabled,
                    "domains": sorted(settings.priority_boost_domains),
                    "signals": sorted(settings.priority_boost_signals),
                },
            },
            "classification": {
                "default_threshold": settings.low_confidence_threshold,
                "thresholds": settings.low_confidence_overrides,
                "max_messages": settings.classification_max_messages,
            },
            "evaluation": {
                "min_cases_per_category": settings.eval_min_cases_per_category,
                "macro_f1_drop": settings.eval_macro_f1_drop,
                "recall_drop": settings.eval_recall_drop,
            },
            "model": {name: getattr(settings, name) for name in MODEL_FIELDS},
            "digest_sender": settings.digest_sender,
        }
    )
    workflows = general.workflows if general else None
    if not workflows:
        demo = (
            settings.mail_source == "file"
            and not settings.classification_url
            and settings.llm_provider == "fake"
        )
        workflows = (Workflows.offline() if demo else Workflows()).model_dump(mode="json")
        if demo and (settings.low_confidence_threshold != 0.7 or settings.low_confidence_overrides):
            # Only the file demo inherits the keyword model's confidence settings.
            workflows["platform"]["thresholds"] = {
                c.code: settings.low_confidence_overrides.get(
                    c.code, settings.low_confidence_threshold
                )
                for c in open_categories
            }
    snapshot["workflows"] = workflows
    # Keep hashes of pre-hint configurations unchanged when there are no hints.
    if not snapshot["pipeline"]["prompt_rules"]["category_hints"]:
        snapshot["pipeline"]["prompt_rules"].pop("category_hints")
    from app.learning.suggestion_rules import apply_accepted_rules

    apply_accepted_rules(session, snapshot)
    return snapshot


def save_snapshot(
    session: Session, snapshot: dict[str, Any], *, user_id: int | None = None
) -> EffectiveConfig:
    snapshot = runtime_snapshot(snapshot)
    pipeline = snapshot["pipeline"]
    pipeline_hash = config_hash(pipeline)
    session.execute(
        insert(PipelineVersion)
        .values(content_hash=pipeline_hash, snapshot=pipeline)
        .on_conflict_do_nothing(index_elements=[PipelineVersion.content_hash])
    )
    pipeline_id = session.scalar(
        select(PipelineVersion.id).where(PipelineVersion.content_hash == pipeline_hash)
    )
    digest = config_hash(snapshot)
    session.execute(
        insert(EffectiveConfig)
        .values(
            pipeline_version_id=pipeline_id,
            content_hash=digest,
            snapshot=snapshot,
            created_by_id=user_id,
        )
        .on_conflict_do_nothing(index_elements=[EffectiveConfig.content_hash])
    )
    return session.scalars(
        select(EffectiveConfig).where(EffectiveConfig.content_hash == digest)
    ).one()


def _needs_install(current: EffectiveConfig, settings: Settings) -> bool:
    if not _local_defaults(settings):
        return False
    workflows = current.snapshot.get("workflows")
    if not workflows:
        return True
    offline = Workflows.offline().model_dump(mode="json")
    return all(workflows[line]["models"] == offline[line]["models"] for line in offline)


def _install_defaults(session: Session, current: EffectiveConfig) -> EffectiveConfig:
    """Upgrade the local baseline once, preserving all other pinned inputs and edits."""
    row = session.get(AppSetting, SETTINGS_ROW_ID)
    if row is not None and row.workflows is not None:
        return current  # an explicit choice, including a rollback
    defaults = Workflows().model_dump(mode="json")
    installed = save_snapshot(session, {**current.snapshot, "workflows": defaults})
    state = session.get_one(ConfigState, 1)
    state.active_id = installed.id
    if state.candidate_id is not None:
        # Rebase existing edits without activating them. The original snapshots
        # and their evaluation results remain immutable and addressable by id.
        old = session.get_one(EffectiveConfig, state.candidate_id)
        edited = old.snapshot.get("workflows")
        if not edited or edited == current.snapshot.get("workflows"):
            edited = defaults
        rebased = save_snapshot(
            session, {**old.snapshot, "workflows": edited}, user_id=old.created_by_id
        )
        state.candidate_id = rebased.id if rebased.id != installed.id else None
    session.add(
        ConfigAudit(
            action="activate",
            from_config_id=current.id,
            to_config_id=installed.id,
            reasons=["default_workflows"],
        )
    )
    session.flush()
    return installed


def enable_real_summaries(
    session: Session, settings: Settings, *, from_config: int
) -> EffectiveConfig:
    """Provision a restored offline database once, without releasing any classifier edits."""
    if not settings.llm_require_real:
        raise ValueError("Set LLM_REQUIRE_REAL=true on the server before provisioning summaries")
    summary_provider(settings)
    lock_configs(session)
    current = active_config(session)
    if current is None or current.id != from_config:
        raise ValueError("Active configuration changed or missing. Run check-summary first")
    state = session.get_one(ConfigState, 1)
    if state.candidate_id is not None:
        raise ValueError("Resolve pending changes before migrating the database")
    if session.scalar(select(BatchJob.id).where(BatchJob.status == "running").limit(1)):
        raise ValueError("Wait for evaluation and reprocessing jobs to finish")
    if pinned_model(current.snapshot).get("llm_provider") != "fake":
        raise ValueError("Only a simulated summary provider can be upgraded")
    workflows = current.snapshot.get("workflows")
    if not workflows or any(
        model["provider"] != "f94"
        for line in ("platform", "license")
        for model in workflows[line]["models"]
    ):
        raise ValueError("Both classification workflows must already use local fitted models")
    # Do not import groups, policies, prompts or any other working-copy changes.
    model = {name: getattr(settings, name) for name in MODEL_FIELDS}
    installed = save_snapshot(session, {**current.snapshot, "model": model})
    state.active_id = installed.id
    session.add(
        ConfigAudit(
            action="activate",
            from_config_id=current.id,
            to_config_id=installed.id,
            reasons=["real_summaries"],
        )
    )
    session.flush()
    return installed


def processing_config(session: Session, settings: Settings) -> EffectiveConfig:
    """Fast read once installed. Only bootstrap and upgrades need the config lock."""
    current = active_config(session)
    if current and not _needs_install(current, settings):
        return current
    return ensure_active(session, settings)


def ensure_active(session: Session, settings: Settings) -> EffectiveConfig:
    lock_configs(session)
    current = active_config(session)
    if current is not None:
        if _needs_install(current, settings):
            return _install_defaults(session, current)
        return current
    # Do not seal a simulated baseline on a misconfigured server's first start.
    summary_provider(settings)
    current = save_snapshot(session, working_snapshot(session, settings))
    session.add(ConfigState(id=1, active_id=current.id))
    session.flush()
    return current


def begin_settings_change(session: Session, settings: Settings) -> EffectiveConfig:
    """Capture the baseline before mutating a working-copy row."""
    return ensure_active(session, settings)


def finish_settings_change(
    session: Session, settings: Settings, user_id: int | None, *, workflows_only: bool = False
) -> EffectiveConfig:
    session.flush()
    state = session.get_one(ConfigState, 1)
    if workflows_only:
        # A routing edit must not pick up unapproved environment or file changes.
        previous = session.get_one(EffectiveConfig, state.candidate_id or state.active_id)
        row = session.get_one(AppSetting, SETTINGS_ROW_ID)
        snapshot = {**runtime_snapshot(previous.snapshot), "workflows": row.workflows}
    else:
        snapshot = working_snapshot(session, settings)
    # Saving the same visible settings after rollback must not create a candidate
    # merely because the historical snapshot still holds retired keys.
    current = session.get_one(EffectiveConfig, state.active_id)
    candidate = (
        current
        if runtime_snapshot(current.snapshot) == snapshot
        else save_snapshot(session, snapshot, user_id=user_id)
    )
    state.candidate_id = candidate.id if candidate.id != state.active_id else None
    session.flush()
    logger.info(
        "config_candidate_saved",
        user_id=user_id,
        active_id=state.active_id,
        candidate_id=state.candidate_id,
        content_hash=candidate.content_hash,
    )
    return candidate


def cleaning_rules(snapshot: dict[str, Any]) -> CleaningRules:
    values = dict(snapshot["pipeline"]["cleaning_rules"])
    for name in (
        "quote_headers",
        "signature_delimiters",
        "sign_offs",
        "disclaimer_starts",
        "trailing_separators",
    ):
        values[name] = tuple(re.compile(p["pattern"], p["flags"]) for p in values[name])
    values["header_blocks"] = tuple(
        HeaderBlock(
            re.compile(b["start"]["pattern"], b["start"]["flags"]),
            re.compile(b["confirm"]["pattern"], b["confirm"]["flags"]),
            b["within"],
        )
        for b in values["header_blocks"]
    )
    return CleaningRules(**values)


def filter_rules(snapshot: dict[str, Any]) -> FilterRules:
    return FilterRules(
        **{
            k: tuple(v) if k == "blocked_keywords" else frozenset(v)
            for k, v in snapshot["filters"].items()
        }
    )
