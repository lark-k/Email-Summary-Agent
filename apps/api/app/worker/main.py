"""Worker process: `email-digest-worker` or `python -m app.worker`.

Only the worker runs scheduled jobs; the API never does. SIGTERM and Ctrl+C stop it after
the running jobs finish. Exit codes: 0 after a normal stop, 2 when the database is
unreachable or the configuration is unusable at start.
"""

import signal
from collections.abc import Sequence
from types import FrameType

import structlog
from apscheduler.schedulers.base import BaseScheduler
from apscheduler.schedulers.blocking import BlockingScheduler
from sqlalchemy.exc import OperationalError

from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory, ping
from app.core.logging import configure_logging
from app.worker.alerts import JobAlerts
from app.worker.scheduler import ScheduledJob, create_scheduler
from app.worker.tasks import WorkerServices, default_jobs, send_time, watch_send_time

logger = structlog.get_logger(__name__)

EXIT_OK = 0
EXIT_ERROR = 2


def _exit_on_signal(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(EXIT_OK)


def main(
    *,
    settings: Settings | None = None,
    jobs: Sequence[ScheduledJob] | None = None,
    alerts: JobAlerts | None = None,
    scheduler_cls: type[BaseScheduler] = BlockingScheduler,
) -> int:
    """Runs `default_jobs` with alerts from the settings unless `jobs` is given."""
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    engine = create_db_engine(settings.database_url)
    services: WorkerServices | None = None
    try:
        try:
            ping(engine)
        except OperationalError as exc:
            logger.error("worker_database_unavailable", error=type(exc.orig).__name__)
            return EXIT_ERROR
        factory = create_session_factory(engine)
        if jobs is None:
            try:
                services = WorkerServices.from_settings(settings, engine, factory)
            except ValueError as exc:
                logger.error("worker_config_invalid", error=str(exc))
                return EXIT_ERROR
            at = send_time(services)
            jobs = default_jobs(services, at)
            alerts = JobAlerts(
                factory,
                services.sender,
                sender_address=settings.digest_sender,
                recipients=settings.alert_recipients,
                after_failures=settings.job_alert_after_failures,
                console_url=settings.console_base_url,
                tz=settings.tz,
            )
        scheduler = create_scheduler(
            engine, factory, jobs, tz=settings.tz, alerts=alerts, scheduler_cls=scheduler_cls
        )
        if services is not None:
            watch_send_time(services, scheduler, at)
        previous = signal.signal(signal.SIGTERM, _exit_on_signal)
        logger.info("worker_started", jobs=[j.name for j in jobs], timezone=settings.timezone)
        try:
            scheduler.start()
        except (KeyboardInterrupt, SystemExit):
            pass
        finally:
            if scheduler.running:
                scheduler.shutdown(wait=True)
            signal.signal(signal.SIGTERM, previous)
        logger.info("worker_stopped")
        return EXIT_OK
    finally:
        if services is not None:
            services.close()
        engine.dispose()
