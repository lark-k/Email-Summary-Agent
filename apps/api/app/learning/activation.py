"""Activate or roll back a whole effective-configuration snapshot.

Activation records the gate result and moves the active pointer only when the gate
passes, or when it asks for a signature and one is supplied. A failure never activates.
Rollback points at an older snapshot, so its hash is unchanged. Rollback and discard also
edit the working copy back to the configuration that stays active.
"""

from collections import Counter

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.core.config import Settings
from app.core.errors import AppError, ErrorCode
from app.learning.annotations import conflict
from app.learning.catalog import introduced_codes
from app.learning.configs import lock_configs, runtime_snapshot
from app.learning.diff import Change
from app.learning.gate import GateDecision, GatePolicy, judge_gate, same_model
from app.learning.isolation import lock_confirmation_changes
from app.learning.metrics import EvalReport
from app.learning.restore import restore_working_copy
from app.llm.factory import MODEL_FIELDS
from app.models import ConfigAudit, ConfigState, EffectiveConfig, EvalResult, EvalRun

logger = structlog.get_logger(__name__)


def activate_config(
    session: Session,
    *,
    user_id: int,
    baseline_run_id: int,
    candidate_run_id: int,
    signature: str | None,
) -> tuple[GateDecision, EffectiveConfig]:
    """Judge the gate and activate when it allows. The caller commits, including refusals."""
    lock_configs(session)
    state = session.get_one(ConfigState, 1)
    if state.candidate_id is None:
        raise conflict("candidate_missing")
    baseline = session.get(EvalRun, baseline_run_id)
    candidate_run = session.get(EvalRun, candidate_run_id)
    if baseline is None or candidate_run is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    if baseline.effective_config_id != state.active_id:
        raise conflict("baseline_run_mismatch")
    if candidate_run.effective_config_id != state.candidate_id:
        raise conflict("candidate_run_mismatch")
    active = session.get_one(EffectiveConfig, state.active_id)
    candidate = session.get_one(EffectiveConfig, state.candidate_id)
    decision = _decision(session, active, candidate, baseline, candidate_run)
    signed = (signature or "").strip()
    allowed = decision.status == "pass" or (decision.status == "needs_signature" and bool(signed))
    if allowed:
        state.active_id = candidate.id
        state.candidate_id = None
    _record(
        session,
        action="activate" if allowed else "gate",
        user_id=user_id,
        source_id=active.id,
        target_id=candidate.id,
        decision=decision,
        signature=signed or None,
    )
    session.flush()
    logger.info(
        "config_activation_reviewed",
        user_id=user_id,
        from_config_id=active.id,
        to_config_id=candidate.id,
        gate_status=decision.status,
        activated=allowed,
    )
    return decision, candidate if allowed else active


def rollback_config(
    session: Session, settings: Settings, *, user_id: int, target_id: int
) -> tuple[EffectiveConfig, list[Change]]:
    """Point the active configuration at an existing snapshot and edit the working copy to it.

    Returns what the working copy could not take back.
    """
    lock_confirmation_changes(session)
    target = session.get(EffectiveConfig, target_id)
    if target is None:
        raise AppError(ErrorCode.NOT_FOUND, 404)
    state = session.get_one(ConfigState, 1)
    if state.active_id == target.id:
        raise conflict("already_active")
    previous = state.active_id
    state.active_id = target.id
    state.candidate_id = None
    session.add(
        ConfigAudit(
            action="rollback",
            actor_id=user_id,
            from_config_id=previous,
            to_config_id=target.id,
            gate_status=None,
            reasons=[],
            signature=None,
        )
    )
    session.flush()
    unresolved = restore_working_copy(session, settings, target, user_id=user_id)
    logger.info(
        "config_rolled_back",
        user_id=user_id,
        from_config_id=previous,
        to_config_id=target.id,
        content_hash=target.content_hash,
    )
    return target, unresolved


def discard_candidate(
    session: Session, settings: Settings, *, user_id: int
) -> tuple[EffectiveConfig, list[Change]]:
    """Drop the candidate and edit the working copy back to the active configuration.

    Returns what the working copy could not take back; the next change brings that back.
    """
    lock_confirmation_changes(session)
    state = session.get_one(ConfigState, 1)
    if state.candidate_id is None:
        raise conflict("candidate_missing")
    candidate_id = state.candidate_id
    state.candidate_id = None
    session.add(
        ConfigAudit(
            action="discard",
            actor_id=user_id,
            from_config_id=state.active_id,
            to_config_id=candidate_id,
            gate_status=None,
            reasons=[],
            signature=None,
        )
    )
    session.flush()
    active = session.get_one(EffectiveConfig, state.active_id)
    unresolved = restore_working_copy(session, settings, active, user_id=user_id)
    logger.info("config_candidate_discarded", user_id=user_id, candidate_id=candidate_id)
    return active, unresolved


def preview_gate(
    session: Session,
    active: EffectiveConfig,
    candidate: EffectiveConfig,
    baseline: EvalRun,
    candidate_run: EvalRun,
) -> GateDecision:
    """What activation would decide for these runs, without recording anything."""
    return _decision(session, active, candidate, baseline, candidate_run)


def case_counts(session: Session, run_id: int) -> Counter[str]:
    return _counts(session, run_id)


def _decision(
    session: Session,
    active: EffectiveConfig,
    candidate: EffectiveConfig,
    baseline: EvalRun,
    candidate_run: EvalRun,
) -> GateDecision:
    baseline_cases = _workflow_cases(session, baseline)
    proposed_cases = _workflow_cases(session, candidate_run)
    if baseline_cases is None or proposed_cases is None:
        return GateDecision("not_comparable", ("workflow_predictions_missing",), False, False)
    decision = judge_gate(
        _report(baseline),
        _report(candidate_run),
        case_counts=_counts(session, candidate_run.id),
        policy=GatePolicy.from_snapshot(active.snapshot),
        same_model=same_model(active.snapshot, candidate.snapshot, MODEL_FIELDS),
        same_held_out=baseline_cases == proposed_cases,
        introduced=introduced_codes(active.snapshot, candidate.snapshot),
    )
    # The current evaluation gate scores platform categories only. A platform score cannot
    # authorize a new routing model or a change in its dispatch thresholds.
    old = runtime_snapshot(active.snapshot)["workflows"]["license"]
    new = runtime_snapshot(candidate.snapshot)["workflows"]["license"]
    if old != new and decision.status in {"pass", "needs_signature"}:
        return GateDecision(
            "needs_signature", (*decision.reasons, "license_changed"), True, decision.sufficient
        )
    return decision


def _report(run: EvalRun) -> EvalReport:
    return EvalReport(
        macro_f1=run.macro_f1,
        recall=dict(run.recall),
        confusion=dict(run.confusion),
        ad_false_kill_rate=run.ad_false_kill_rate,
        parsing_pass_rate=run.parsing_pass_rate,
        case_count=run.case_count,
    )


def _counts(session: Session, run_id: int) -> Counter[str]:
    labels = session.scalars(
        select(EvalResult.expected_category).where(EvalResult.eval_run_id == run_id)
    )
    return Counter(labels)


def _workflow_cases(session: Session, run: EvalRun) -> set[int] | None:
    """Historical single-line scores remain readable but cannot release a new workflow."""
    cases = set(
        session.scalars(
            select(EvalResult.eval_case_id).where(
                EvalResult.eval_run_id == run.id,
                func.jsonb_typeof(EvalResult.predictions["platform"]) == "object",
                func.jsonb_typeof(EvalResult.predictions["license"]) == "object",
            )
        )
    )
    return cases if len(cases) == run.case_count else None


def _record(
    session: Session,
    *,
    action: str,
    user_id: int,
    source_id: int,
    target_id: int,
    decision: GateDecision,
    signature: str | None,
) -> None:
    session.add(
        ConfigAudit(
            action=action,
            actor_id=user_id,
            from_config_id=source_id,
            to_config_id=target_id,
            gate_status=decision.status,
            reasons=list(decision.reasons),
            signature=signature,
        )
    )
