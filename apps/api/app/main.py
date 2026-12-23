"""FastAPI application entry point: `uvicorn app.main:app`."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

import structlog
from fastapi import FastAPI
from sqlalchemy.exc import SQLAlchemyError

from app import __version__
from app.admin import router as admin_router
from app.admin.batch_jobs import ThreadRunner
from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory, session_scope
from app.core.errors import register_error_handlers
from app.core.logging import configure_logging
from app.core.middleware import RequestContextMiddleware
from app.health import router as health_router
from app.learning.batch import fail_abandoned_jobs
from app.learning.configs import active_config
from app.learning.model_evaluations import interrupt_abandoned
from app.llm.factory import summary_provider

logger = structlog.get_logger(__name__)


def create_app(settings: Settings | None = None) -> FastAPI:
    settings = settings or get_settings()
    configure_logging(settings.log_level, settings.log_format)
    engine = create_db_engine(settings.database_url)
    session_factory = create_session_factory(engine)

    @asynccontextmanager
    async def lifespan(app: FastAPI) -> AsyncIterator[None]:
        if settings.llm_require_real:
            # Read only. Group setup must still precede capture of the initial snapshot.
            with session_factory() as session:
                current = active_config(session)
                summary_provider(settings, current.snapshot if current else None)
        # Console jobs run in this process, so one still running belongs to a stopped one.
        try:
            with session_scope(session_factory) as session:
                fail_abandoned_jobs(session)
                interrupt_abandoned(session)
        except SQLAlchemyError:
            logger.warning("batch_job_cleanup_skipped", exc_info=True)
        yield
        engine.dispose()

    app = FastAPI(title="Email Summary Agent API", version=__version__, lifespan=lifespan)
    app.state.settings = settings
    app.state.engine = engine
    app.state.session_factory = session_factory
    app.state.job_runner = ThreadRunner(session_factory)
    app.add_middleware(RequestContextMiddleware)
    register_error_handlers(app)
    app.include_router(health_router)
    app.include_router(admin_router)
    return app


app = create_app()
