"""Worker process: `email-digest-worker` or `python -m app.worker`.

Only the worker runs scheduled jobs; the API never does. SIGTERM and Ctrl+C stop it after
the running jobs finish. Exit codes: 0 after a normal stop, 2 when the database is
unreachable at start.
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
from app.worker.scheduler import ScheduledJob, create_scheduler

logger = structlog.get_logger(__name__)

EXIT_OK = 0
EXIT_ERROR = 2


def _exit_on_signal(signum: int, frame: FrameType | None) -> None:
    raise SystemExit(EXIT_OK)


def main(
    *,
    settings: Settings | None = None,
    jobs: Sequence[ScheduledJob] = (),
    scheduler_cls: type[BaseScheduler] = BlockingScheduler,
) -> int:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    engine = create_db_engine(settings.database_url)
    try:
        try:
            ping(engine)
        except OperationalError as exc:
            logger.error("worker_database_unavailable", error=type(exc.orig).__name__)
            return EXIT_ERROR
        scheduler = create_scheduler(
            engine,
            create_session_factory(engine),
            jobs,
            tz=settings.tz,
            scheduler_cls=scheduler_cls,
        )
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
        engine.dispose()
