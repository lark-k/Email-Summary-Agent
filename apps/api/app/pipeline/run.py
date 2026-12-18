"""The processing pipeline: ingest, thread, filter, assign customers, clean, classify, prioritize.

The deterministic steps share one transaction, so a message is never left threaded but
unfiltered. They pick up every message without a thread, including mail stored by an
earlier `import`. Classification commits per thread: a thread that fails is rolled back
and logged, the others keep their results, and the next run tries it again together with
threads a service error or the token budget left behind.

The worker runs the two halves as separate jobs: `prepare_messages` on every sync and
`classify_pending` for the model and priority steps.
"""

from collections.abc import Iterable
from dataclasses import dataclass, field, replace
from time import perf_counter
from typing import Any

import structlog
from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.connectors.base import FetchFailure, NormalizedMessage
from app.core.config import Settings
from app.core.db import session_scope
from app.customers.assign import assign_customers
from app.learning.configs import cleaning_rules, filter_rules, processing_config
from app.llm import Classifier, LLMClient
from app.models import Classification, EffectiveConfig, MailGroup, Message
from app.models.enums import Signal
from app.pipeline.classify import (
    ClassificationPolicy,
    ClassificationReport,
    classify_threads,
    threads_to_classify,
)
from app.pipeline.cleaning import CleaningReport, CleaningRules, clean_messages, load_cleaning_rules
from app.pipeline.filters import FilterReport, FilterRules, apply_filters
from app.pipeline.ingest import GroupDirectory, IngestReport, ingest_messages
from app.pipeline.priority import BoostRules, PriorityReport, prioritize_threads
from app.pipeline.threads import ThreadingReport, assign_threads

logger = structlog.get_logger(__name__)


@dataclass(frozen=True, slots=True)
class PipelineConfig:
    # Bootstrap defaults; each processing run resolves the complete active snapshot.
    company_domains: tuple[str, ...]
    digest_sender: str
    # Editable console rows are not read directly once a snapshot is active.
    filters: FilterRules
    cleaning: CleaningRules
    classification: ClassificationPolicy
    boost: BoostRules
    settings: Settings = field(repr=False, compare=False)
    effective: EffectiveConfig | None = field(default=None, repr=False, compare=False)

    @classmethod
    def from_settings(cls, settings: Settings) -> "PipelineConfig":
        return cls(
            company_domains=tuple(settings.company_domains),
            digest_sender=settings.digest_sender,
            filters=FilterRules.from_settings(settings),
            cleaning=load_cleaning_rules(),
            classification=ClassificationPolicy.from_settings(settings),
            boost=BoostRules.from_settings(settings),
            settings=settings,
        )


@dataclass(frozen=True, slots=True)
class StepResult:
    name: str
    # Messages or threads the step looked at.
    processed: int
    duration_ms: int
    counts: dict[str, int]


@dataclass(slots=True)
class PipelineReport:
    steps: list[StepResult] = field(default_factory=list)
    ingest: IngestReport = field(default_factory=IngestReport)
    threading: ThreadingReport = field(default_factory=ThreadingReport)
    filters: FilterReport = field(default_factory=FilterReport)
    cleaning: CleaningReport = field(default_factory=CleaningReport)
    classification: ClassificationReport = field(default_factory=ClassificationReport)
    priority: PriorityReport = field(default_factory=PriorityReport)
    # Threads whose classification raised an unexpected error; retried on the next run.
    failed_threads: list[int] = field(default_factory=list)

    @property
    def complete(self) -> bool:
        """False when anything was left for a later run or could not be imported."""
        c = self.classification
        return not (
            self.ingest.failures
            or c.failed
            or c.license_failed
            or c.budget_exhausted
            or self.failed_threads
        )


def run_pipeline(
    factory: sessionmaker[Session],
    items: Iterable[NormalizedMessage | FetchFailure] = (),
    *,
    config: PipelineConfig,
    client: LLMClient,
    classifier: Classifier | None = None,
) -> PipelineReport:
    report = prepare_messages(factory, items, config=config)
    classify_pending(factory, config=config, client=client, report=report, classifier=classifier)
    logger.info(
        "pipeline_finished",
        complete=report.complete,
        duration_ms=sum(s.duration_ms for s in report.steps),
    )
    return report


def prepare_messages(
    factory: sessionmaker[Session],
    items: Iterable[NormalizedMessage | FetchFailure] = (),
    *,
    config: PipelineConfig,
) -> PipelineReport:
    """Ingest `items`, then thread, filter and clean every message without a thread."""
    report = PipelineReport()
    with session_scope(factory) as session:
        _prepare(session, items, config, report)
    return report


def classify_pending(
    factory: sessionmaker[Session],
    *,
    config: PipelineConfig,
    client: LLMClient,
    report: PipelineReport | None = None,
    classifier: Classifier | None = None,
    effective: EffectiveConfig | None = None,
) -> PipelineReport:
    """Classify pending threads using the snapshot that created the clients, if supplied."""
    report = report if report is not None else PipelineReport()
    started = perf_counter()
    with session_scope(factory) as session:
        config = _effective_pipeline(session, config, effective=effective)
        dual = bool(config.effective and config.effective.snapshot.get("workflows"))
        pending = threads_to_classify(session, retry_license=dual)
    from app.llm.embedding import create_embedding_client

    embedder = create_embedding_client(
        config.effective.snapshot if config.effective is not None else None, config.settings
    )
    try:
        for thread_id in pending:
            part = _classify_one(
                factory,
                thread_id,
                client,
                config.classification,
                report,
                config.effective,
                embedder,
                classifier,
            )
            if part is not None:
                report.classification.merge(part)
                if part.budget_exhausted and not dual:
                    break
    finally:
        if embedder is not None:
            embedder.close()
    c = report.classification
    _record(
        report,
        "classify",
        started,
        c.checked,
        classified=c.classified,
        license_classified=c.license_classified,
        license_failed=c.license_failed,
        cached=c.cached,
        no_customer_mail=c.no_customer_mail,
        uncleaned=c.uncleaned,
        needs_review=c.needs_review,
        failed=c.failed + len(report.failed_threads),
        budget_exhausted=int(c.budget_exhausted),
        tokens=c.usage.total_tokens,
    )

    started = perf_counter()
    with session_scope(factory) as session:
        # Results from before priority existed, or from a run that stopped before this step.
        unset = session.scalars(
            select(Classification.thread_id).where(Classification.priority.is_(None))
        )
        ids = [*c.thread_ids, *unset]
        report.priority = p = prioritize_threads(
            session, ids, rules=config.boost, effective=config.effective
        )
    _record(
        report,
        "priority",
        started,
        p.checked,
        changed=p.changed,
        overridden=p.overridden,
        boosted=p.boosted,
    )
    return report


def _prepare(
    session: Session,
    items: Iterable[NormalizedMessage | FetchFailure],
    config: PipelineConfig,
    report: PipelineReport,
) -> None:
    config = _effective_pipeline(session, config)
    assert config.effective is not None
    directory = GroupDirectory(MailGroup(**g) for g in config.effective.snapshot["groups"])
    started = perf_counter()
    report.ingest = i = ingest_messages(
        session,
        items,
        digest_sender=config.digest_sender,
        directory=directory,
        max_bytes=config.settings.forward_max_bytes,
    )
    _record(
        report,
        "ingest",
        started,
        i.stored + i.duplicates + i.loops_dropped + len(i.failures),
        stored=i.stored,
        duplicates=i.duplicates,
        loops_dropped=i.loops_dropped,
        unknown_group=i.unknown_group,
        failed=len(i.failures),
    )

    started = perf_counter()
    domains = config.company_domains
    batch = list(
        session.scalars(select(Message.id).where(Message.thread_id.is_(None)).order_by(Message.id))
    )
    report.threading = t = assign_threads(session, batch, company_domains=domains)
    _record(
        report,
        "threads",
        started,
        len(batch),
        assigned=t.assigned,
        created=t.created,
        merged=t.merged,
    )

    started = perf_counter()
    report.filters = f = apply_filters(
        session,
        batch,
        rules=config.filters,
        company_domains=domains,
    )
    _record(
        report,
        "filters",
        started,
        f.checked,
        marketing=f.marketing,
        system_notifications=f.system_notifications,
        allowed=f.allowed.total(),
    )

    started = perf_counter()
    touched = report.threading.thread_ids
    customers = assign_customers(session, touched)
    _record(report, "customers", started, len(touched), **customers.counts())

    started = perf_counter()
    report.cleaning = cl = clean_messages(session, batch, rules=config.cleaning)
    _record(report, "clean", started, cl.cleaned, empty=cl.empty)


def _classify_one(
    factory: sessionmaker[Session],
    thread_id: int,
    client: LLMClient,
    policy: ClassificationPolicy,
    report: PipelineReport,
    effective: EffectiveConfig | None = None,
    embedder: Any = None,
    classifier: Classifier | None = None,
) -> ClassificationReport | None:
    try:
        with session_scope(factory) as session:
            return classify_threads(
                session,
                [thread_id],
                client=client,
                policy=policy,
                effective=effective,
                embedder=embedder,
                classifier=classifier,
            )
    except OperationalError:
        raise
    except Exception as exc:
        # The exception text could quote mail content, so only its type is logged.
        logger.error(
            "pipeline_thread_failed",
            step="classify",
            thread_id=thread_id,
            error=type(exc).__name__,
        )
        report.failed_threads.append(thread_id)
        return None


def _record(
    report: PipelineReport, name: str, started: float, processed: int, **counts: int
) -> None:
    duration_ms = round((perf_counter() - started) * 1000)
    report.steps.append(StepResult(name, processed, duration_ms, counts))
    logger.info("pipeline_step", step=name, processed=processed, duration_ms=duration_ms, **counts)


def _effective_pipeline(
    session: Session, config: PipelineConfig, *, effective: EffectiveConfig | None = None
) -> PipelineConfig:
    current = effective or processing_config(session, config.settings)
    data = current.snapshot
    boost = data["priority"]["boost"]
    return replace(
        config,
        effective=current,
        company_domains=tuple(data["company_domains"]),
        digest_sender=data["digest_sender"],
        filters=filter_rules(data),
        cleaning=cleaning_rules(data),
        classification=ClassificationPolicy(**data["classification"]),
        boost=BoostRules(
            enabled=boost["enabled"],
            domains=frozenset(boost["domains"]),
            signals=frozenset(Signal(v) for v in boost["signals"]),
        ),
    )
