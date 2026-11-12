"""Alert emails to admins when a job keeps failing.

A failed run alerts when it makes exactly `after_failures` consecutive failures of its
job, so a job that stays broken alerts once until it succeeds again, and at once when a
retry cannot fix it. Sending an alert never fails the job.
"""

import html
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import session_scope
from app.delivery import EmailSender, OutgoingEmail
from app.models import JobRun
from app.models.enums import JobStatus

logger = structlog.get_logger(__name__)


def consecutive_failures(session: Session, job_name: str, *, limit: int) -> int:
    """Failed runs of the job since its last success, counting at most `limit`."""
    statuses = session.scalars(
        select(JobRun.status)
        .where(JobRun.job_name == job_name, JobRun.status != JobStatus.RUNNING)
        .order_by(JobRun.id.desc())
        .limit(limit)
    )
    streak = 0
    for status in statuses:
        if status != JobStatus.FAILED:
            break
        streak += 1
    return streak


class JobAlerts:
    def __init__(
        self,
        factory: sessionmaker[Session],
        sender: EmailSender,
        *,
        sender_address: str,
        recipients: list[str],
        after_failures: int,
        console_url: str,
        tz: ZoneInfo,
    ) -> None:
        self.factory = factory
        self.sender = sender
        self.sender_address = sender_address
        self.recipients = recipients
        self.after_failures = after_failures
        self.console_url = console_url
        self.tz = tz

    def notify(self, run: JobRun) -> bool:
        """Alert about a finished run if it is due; True when it was."""
        if run.status != JobStatus.FAILED:
            return False
        with session_scope(self.factory) as session:
            streak = consecutive_failures(session, run.job_name, limit=self.after_failures + 1)
        retryable = run.details.get("retryable", True)
        if retryable and streak != self.after_failures:
            return False
        logger.error(
            "job_alert",
            job=run.job_name,
            job_run_id=run.id,
            consecutive_failures=streak,
            error_code=run.error_code,
            recipients=len(self.recipients),
        )
        for recipient in self.recipients:
            self._send(run, streak, recipient)
        return True

    def _send(self, run: JobRun, streak: int, recipient: str) -> None:
        finished = run.finished_at.astimezone(self.tz) if run.finished_at else None
        lines = [
            f"Job: {run.job_name}",
            f"Run: {run.id} (attempt {run.attempt})",
            f"Consecutive failures: {streak}",
            f"Error: {run.error_code}",
            f"Detail: {run.error_detail or '-'}",
            f"Finished: {finished.isoformat(timespec='seconds') if finished else '-'}",
            f"Job log: {self.console_url}/jobs",
        ]
        try:
            self.sender.send(
                OutgoingEmail(
                    reference=f"job-alert-{run.id}",
                    sender=self.sender_address,
                    recipient=recipient,
                    subject=f"Job {run.job_name} failed: {run.error_code}",
                    html="<br>\n".join(html.escape(line) for line in lines),
                    text="\n".join(lines) + "\n",
                )
            )
        except Exception as exc:
            logger.error(
                "job_alert_not_sent", job=run.job_name, job_run_id=run.id, error=type(exc).__name__
            )
