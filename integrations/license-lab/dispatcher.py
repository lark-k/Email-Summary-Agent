"""Only run the standard delivery job here. Mail replay is an explicit local command."""

from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory
from app.worker.main import main
from app.worker.tasks import LICENSE_DISPATCH, WorkerServices, default_jobs


def serve():
    settings = get_settings()
    engine = create_db_engine(settings.database_url)
    services = WorkerServices.from_settings(settings, engine, create_session_factory(engine))
    try:
        jobs = [job for job in default_jobs(services) if job.name == LICENSE_DISPATCH]
        if not jobs:
            raise RuntimeError("Agent delivery is disabled. Check the isolated lab settings.")
        return main(settings=settings, jobs=jobs)
    finally:
        services.close()
        engine.dispose()


if __name__ == "__main__":
    raise SystemExit(serve())
