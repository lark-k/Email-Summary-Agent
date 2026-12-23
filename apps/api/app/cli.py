"""Command line tools: `email-digest import PATH...`, `email-digest run [PATH...]`,
`email-digest import-annotations`, `email-digest preview daily|weekly`,
`email-digest send daily|weekly`, `email-digest check-summary [--live]`,
`email-digest groups ...`, `email-digest users ...`
and `email-digest gmail ...`.

Exit codes: 0 success, 1 some items failed (the rest is committed), 2 usage or
database errors.
"""

import argparse
import json
import sys
from collections.abc import Callable, Sequence
from dataclasses import replace
from datetime import UTC, date, datetime, time, timedelta
from pathlib import Path
from typing import TextIO
from zoneinfo import ZoneInfo

from sqlalchemy import select
from sqlalchemy.exc import OperationalError, SQLAlchemyError
from sqlalchemy.orm import Session, selectinload, sessionmaker

from app.admin.auth import normalize_email
from app.admin.users import disable_user, upsert_user
from app.connectors import FileSource, GmailSource, GmailSyncError, create_mail_source
from app.connectors.gmail_store import DatabaseGmailSyncStore
from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory, session_scope
from app.core.errors import AppError
from app.core.logging import configure_logging
from app.delivery import create_email_sender
from app.digest.daily import build_daily_digest
from app.digest.issue import issue_digests, send_pending
from app.digest.periods import previous_business_day, previous_week_start
from app.digest.render import render_digest
from app.digest.rules import Content
from app.digest.weekly import build_weekly_digest
from app.learning.configs import (
    active_config,
    enable_real_summaries,
    ensure_active,
    finish_settings_change,
    lock_configs,
)
from app.llm import (
    CategoryInput,
    ClassificationRequest,
    LLMError,
    MessageInput,
    OpenAICompatClient,
    classify,
    create_llm_client,
)
from app.models import AppUser, Digest, MailGroup
from app.models.enums import (
    CategoryCode,
    DeliveryStatus,
    DigestLanguage,
    DigestPeriod,
    DigestStatus,
    UserRole,
)
from app.pipeline.ingest import ingest_messages, parse_list_id
from app.pipeline.run import PipelineConfig, prepare_messages, run_pipeline

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_ERROR = 2

Handler = Callable[[argparse.Namespace, Settings, sessionmaker[Session], TextIO], int]


def history_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    from app.learning.history import Delivery, install

    try:
        data = Delivery.model_validate_json(sys.stdin.buffer.read())
        baselines = data.verify()
        with factory() as session:
            batch, created = install(
                session, data, baselines, annotator=args.annotator, settings=settings
            )
            result = {
                "status": ("imported" if args.apply else "dry_run") if created else "unchanged",
                "digest": batch.digest,
                "summary": batch.summary,
            }
            if args.apply:
                session.commit()
    except AppError as exc:
        reason = exc.details[0]["code"] if exc.details else exc.code
        print(f"annotation import stopped ({reason})", file=sys.stderr)
        return EXIT_ERROR
    except (ValueError, KeyError, SQLAlchemyError) as exc:
        # Validation and database exception messages can contain private input.
        print(f"invalid annotation delivery ({type(exc).__name__})", file=sys.stderr)
        return EXIT_ERROR
    print(json.dumps(result, sort_keys=True), file=out)
    return EXIT_OK


def import_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    with session_scope(factory) as session:
        current = ensure_active(session, settings)
        report = ingest_messages(
            session,
            FileSource(args.paths).fetch(),
            digest_sender=current.snapshot["digest_sender"],
            max_bytes=settings.forward_max_bytes,
        )
    print(
        f"stored {report.stored}, duplicates {report.duplicates}, "
        f"loops dropped {report.loops_dropped}, unknown group {report.unknown_group}, "
        f"failed {len(report.failures)}",
        file=out,
    )
    for failure in report.failures:
        print(f"failed {failure.source_ref}: {failure.code} ({failure.detail})", file=out)
    return EXIT_PARTIAL if report.failures else EXIT_OK


def check_summary_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    """Check the server's actual summary path without capturing a baseline or reading mail."""
    with factory() as session:
        active = active_config(session)
        snapshot = active.snapshot if active else None
        source = f"config #{active.id}" if active else "deployment defaults"
    try:
        client = create_llm_client(
            settings.model_copy(update={"llm_require_real": True}),
            factory,
            effective_config=snapshot,
        )
    except ValueError as exc:
        print(f"summary check failed ({source}): {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        if not isinstance(client, OpenAICompatClient):
            print("summary check failed: expected a real model client", file=sys.stderr)
            return EXIT_ERROR
        print(f"{source}: provider={client.provider} model={client.model}", file=out)
        if not args.live:
            print("Configuration checked. No request sent.", file=out)
            return EXIT_OK
        request = ClassificationRequest(
            subject="Quote for a new subscription",
            messages=(
                MessageInput(
                    sender_address="buyer@example.test",
                    sent_at=datetime.now(UTC),
                    text="Please send a quote for 25 new seats by Friday.",
                ),
            ),
            categories=(CategoryInput(code=CategoryCode.QUOTE_NEW, name="New quote"),),
        )
        result = classify(client, request, decided=(CategoryCode.QUOTE_NEW.value, 1.0, False))
        if result.output is None:
            print("summary check failed: invalid bilingual output", file=sys.stderr)
            return EXIT_ERROR
        print(
            f"Bilingual summary OK. Served by {result.model}, "
            f"{result.attempts} call(s), {result.usage.total_tokens} tokens.",
            file=out,
        )
        return EXIT_OK
    except LLMError as exc:
        print(f"summary check failed: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        client.close()


def enable_summaries_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    try:
        with session_scope(factory) as session:
            installed = enable_real_summaries(session, settings, from_config=args.from_config)
            target_id = installed.id
    except ValueError as exc:
        print(f"summary setup stopped: {exc}", file=sys.stderr)
        return EXIT_ERROR
    print(f"Real summaries enabled: config #{args.from_config} -> #{target_id}", file=out)
    return EXIT_OK


def run_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    config = PipelineConfig.from_settings(settings)
    try:
        with session_scope(factory) as session:
            current = ensure_active(session, settings)
        client = create_llm_client(settings, factory, effective_config=current.snapshot)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        report = run_pipeline(
            factory,
            FileSource(args.paths).fetch(),
            config=replace(config, effective=current),
            client=client,
        )
    finally:
        client.close()
    for step in report.steps:
        counts = ", ".join(f"{name.replace('_', ' ')} {n}" for name, n in step.counts.items())
        print(f"{step.name}: {step.processed} in {step.duration_ms} ms ({counts})", file=out)
    for failure in report.ingest.failures:
        print(f"failed {failure.source_ref}: {failure.code} ({failure.detail})", file=out)
    for thread_id in report.failed_threads:
        print(f"failed thread {thread_id}: classification error, retried next run", file=out)
    if report.classification.budget_exhausted:
        print("daily token limit reached; unfinished work will retry on the next run", file=out)
    return EXIT_OK if report.complete else EXIT_PARTIAL


def preview_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    tz = ZoneInfo(settings.timezone)
    now = datetime.now(UTC)
    try:
        with session_scope(factory) as session:
            if args.period == "daily":
                day = args.date or previous_business_day(now, tz)
                content: Content = build_daily_digest(session, day, tz=tz)
            else:
                day = args.date or previous_week_start(now, tz)
                content = build_weekly_digest(session, day, tz=tz)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    rendered = render_digest(content, args.language, console_url=settings.console_base_url)
    args.out.mkdir(parents=True, exist_ok=True)
    stem = f"{args.period}-{day.isoformat()}-{args.language.value}"
    for suffix, body in ((".html", rendered.html), (".txt", rendered.text)):
        (args.out / f"{stem}{suffix}").write_text(body, encoding="utf-8", newline="\n")
    print(f"subject: {rendered.subject}", file=out)
    print(f"wrote {args.out / stem}.html and .txt", file=out)
    return EXIT_OK


def send_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    tz = settings.tz
    now = datetime.now(UTC)
    period = DigestPeriod(args.period)
    if period == DigestPeriod.DAILY:
        day = args.date or previous_business_day(now, tz)
    else:
        day = args.date or previous_week_start(now, tz)
    try:
        sender = create_email_sender(settings, factory)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    try:
        with session_scope(factory) as session:
            ids = [
                d.id
                for d in issue_digests(
                    session,
                    period,
                    day,
                    tz=tz,
                    console_url=settings.console_base_url,
                    now=now,
                    settings=settings,
                )
            ]
        send_pending(factory, sender, sender_address=settings.digest_sender)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    finally:
        sender.close()

    with session_scope(factory) as session:
        digests = session.scalars(
            select(Digest)
            .where(Digest.id.in_(ids))
            .options(selectinload(Digest.recipient_rule), selectinload(Digest.deliveries))
            .order_by(Digest.recipient_rule_id)
        ).all()
        if not digests:
            print(f"no enabled {period.value} rules", file=out)
        for d in digests:
            sent = sum(x.status == DeliveryStatus.SENT for x in d.deliveries)
            delivered = (
                f"{sent}/{len(d.deliveries)} delivered" if d.deliveries else "nothing to deliver"
            )
            print(
                f"rule {d.recipient_rule_id} ({d.recipient_rule.name}), {day.isoformat()} "
                f"revision {d.revision}: {d.status.value}, {delivered}",
                file=out,
            )
            for x in d.deliveries:
                if x.status != DeliveryStatus.SENT and x.error_code:
                    print(
                        f"  failed {x.recipient}: {x.error_code} (attempt {x.attempts})",
                        file=out,
                    )
        unfinished = [d for d in digests if d.status != DigestStatus.SENT]
    return EXIT_PARTIAL if unfinished else EXIT_OK


def groups_add_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    address = args.address.strip().lower()
    list_id = parse_list_id(args.list_id) if args.list_id else None
    with session_scope(factory) as session:
        lock_configs(session)
        current = active_config(session)
        group = session.scalar(select(MailGroup).where(MailGroup.address == address))
        action = "updated" if group else "added"
        if group is None:
            group = MailGroup(address=address)
            session.add(group)
        group.list_id = list_id
        group.name = args.name or group.name or address.partition("@")[0]
        if current is not None:
            finish_settings_change(session, settings, user_id=None)
    print(f"{action} {address} (list-id {list_id or '-'})", file=out)
    return EXIT_OK


def groups_list_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    with session_scope(factory) as session:
        groups = session.scalars(select(MailGroup).order_by(MailGroup.address)).all()
        for g in groups:
            state = "enabled" if g.enabled else "disabled"
            print(f"{g.address}\t{g.list_id or '-'}\t{g.name}\t{state}", file=out)
    return EXIT_OK


def _user_error(exc: AppError) -> str:
    if exc.details and "code" in exc.details[0]:
        return str(exc.details[0]["code"])
    return exc.code.value


def users_add_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    try:
        email = normalize_email(args.email)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    role = UserRole(args.role) if args.role else None
    try:
        with session_scope(factory) as session:
            user, created = upsert_user(
                session,
                settings,
                email=email,
                name=args.name,
                role=role,
                actor_id=None,
                set_name=bool(args.name),
            )
            saved = (created, user.email, user.role.value)
    except AppError as exc:
        print(f"error: {_user_error(exc)}", file=sys.stderr)
        return EXIT_ERROR
    action = "added" if saved[0] else "updated"
    print(f"{action} {saved[1]} ({saved[2]}, enabled)", file=out)
    return EXIT_OK


def users_list_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    with session_scope(factory) as session:
        for u in session.scalars(select(AppUser).order_by(AppUser.email)):
            state = "enabled" if u.enabled else "disabled"
            print(
                f"{u.email}\t{u.role.value}\t{u.language.value}\t{state}\t{u.name or '-'}",
                file=out,
            )
    return EXIT_OK


def users_disable_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    email = args.email.strip().lower()
    try:
        with session_scope(factory) as session:
            user, ended = disable_user(session, email=email, actor_id=None)
            saved = (user.email, ended)
    except AppError as exc:
        if exc.status_code == 404:
            print(f"error: no user {email}", file=sys.stderr)
        else:
            print(f"error: {_user_error(exc)}", file=sys.stderr)
        return EXIT_ERROR
    print(f"disabled {saved[0]}, ended {saved[1]} sessions", file=out)
    return EXIT_OK


def gmail_status_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    cursor = DatabaseGmailSyncStore(factory).load()
    print(f"phase {cursor.phase}", file=out)
    print(f"history_id {cursor.history_id or '-'}", file=out)
    print(f"last_success_at {_stamp(cursor.last_success_at)}", file=out)
    print(f"latest_seen_at {_stamp(cursor.latest_seen_at)}", file=out)
    print(f"backfill_after {_stamp(cursor.backfill_after)}", file=out)
    print(f"backfill_before {_stamp(cursor.backfill_before)}", file=out)
    print(f"pages_done {cursor.pages_done}", file=out)
    print(f"messages_seen {cursor.messages_seen}", file=out)
    print(f"paused {'yes' if cursor.pause_reason else 'no'}", file=out)
    print(f"pause_reason {cursor.pause_reason or '-'}", file=out)
    print(f"manual {'yes' if cursor.manual else 'no'}", file=out)
    return EXIT_OK


def gmail_backfill_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    if args.before is not None and args.before < args.after:
        print("error: --before is earlier than --after", file=sys.stderr)
        return EXIT_ERROR
    if settings.mail_source != "gmail":
        print("error: MAIL_SOURCE=gmail is required", file=sys.stderr)
        return EXIT_ERROR
    start = datetime.combine(args.after, time.min, tzinfo=settings.tz)
    end = None
    if args.before is not None:
        end = datetime.combine(args.before + timedelta(days=1), time.min, tzinfo=settings.tz)
    try:
        source = create_mail_source(settings, factory)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    if not isinstance(source, GmailSource):
        source.close()
        print("error: MAIL_SOURCE=gmail is required", file=sys.stderr)
        return EXIT_ERROR
    try:
        source.request_backfill(start, end)
        try:
            report = prepare_messages(
                factory, source.fetch(), config=PipelineConfig.from_settings(settings)
            )
        except GmailSyncError as exc:
            print(f"error: {exc.code}", file=sys.stderr)
            return EXIT_ERROR
        progress = source.finish_sync() or {}
    finally:
        source.close()
    paused = progress.get("paused") is True
    paused_note = f", paused {progress.get('pause_reason')}" if paused else ""
    print(
        f"stored {report.ingest.stored}, duplicates {report.ingest.duplicates}, "
        f"failed {len(report.ingest.failures)}, pages {progress.get('pages', 0)}, "
        f"messages {progress.get('messages', 0)}{paused_note}",
        file=out,
    )
    return EXIT_PARTIAL if paused else EXIT_OK


def gmail_check_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    from app.connectors.gmail_check import CHECKLIST, run_configured_checks

    print(CHECKLIST, file=out)
    if settings.mail_source != "gmail" or settings.email_sender != "gmail":
        print(
            "error: MAIL_SOURCE=gmail and EMAIL_SENDER=gmail are required",
            file=sys.stderr,
        )
        return EXIT_ERROR
    try:
        with session_scope(factory) as session:
            checks = run_configured_checks(settings, factory, session)
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return EXIT_ERROR
    failed = False
    for check in checks:
        print(f"{'ok' if check.ok else 'fail'} {check.name}: {check.detail}", file=out)
        failed = failed or not check.ok
    return EXIT_ERROR if failed else EXIT_OK


def _stamp(value: datetime | None) -> str:
    if value is None:
        return "-"
    return value.astimezone(UTC).strftime("%Y-%m-%dT%H:%M:%SZ")


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="email-digest")
    commands = parser.add_subparsers(dest="command", required=True)

    importer = commands.add_parser("import", help="import .eml / .mbox files or directories")
    importer.add_argument("paths", nargs="+", type=Path, metavar="PATH")
    importer.set_defaults(handler=import_command)

    history = commands.add_parser("import-annotations", help="verify historical labels from stdin")
    history.add_argument("--annotator", required=True)
    history.add_argument("--apply", action="store_true", help="commit after successful checks")
    history.set_defaults(handler=history_command)

    check_summary = commands.add_parser(
        "check-summary", help="verify real summary configuration without processing stored mail"
    )
    check_summary.add_argument(
        "--live", action="store_true", help="send a synthetic request and charge normal token usage"
    )
    check_summary.set_defaults(handler=check_summary_command)

    enable = commands.add_parser(
        "enable-real-summaries",
        help="upgrade only the summary provider on a restored offline database",
    )
    enable.add_argument("--from-config", type=int, required=True, help="expected active config ID")
    enable.set_defaults(handler=enable_summaries_command)

    runner = commands.add_parser(
        "run",
        help="import files if given, then thread, filter, clean, classify and prioritize "
        "everything still pending",
    )
    runner.add_argument("paths", nargs="*", type=Path, metavar="PATH")
    runner.set_defaults(handler=run_command)

    preview = commands.add_parser(
        "preview", help="render a daily or weekly digest of everything into local files"
    )
    preview.add_argument("period", choices=("daily", "weekly"))
    preview.add_argument(
        "--date",
        type=date.fromisoformat,
        help="business day, or the Monday of the week (YYYY-MM-DD); defaults to the last one",
    )
    preview.add_argument(
        "--language", type=DigestLanguage, choices=list(DigestLanguage), default=DigestLanguage.EN
    )
    preview.add_argument("--out", type=Path, default=Path("digest-preview"), metavar="DIR")
    preview.set_defaults(handler=preview_command)

    send = commands.add_parser(
        "send",
        help="finalize the period's digest of every enabled rule and deliver it with "
        "EMAIL_SENDER; finalized digests are kept and only unsent deliveries are retried",
    )
    send.add_argument("period", choices=("daily", "weekly"))
    send.add_argument(
        "--date",
        type=date.fromisoformat,
        help="business day, or the Monday of the week (YYYY-MM-DD); defaults to the last one",
    )
    send.set_defaults(handler=send_command)

    groups = commands.add_parser("groups", help="register the groups mail is attributed to")
    group_commands = groups.add_subparsers(dest="group_command", required=True)
    add = group_commands.add_parser("add", help="add a group, or update it if it exists")
    add.add_argument("address", help="group address, e.g. sales@example.com")
    add.add_argument("--list-id", help="List-Id, e.g. sales.example.com")
    add.add_argument("--name", help="display name; defaults to the address local part")
    add.set_defaults(handler=groups_add_command)
    listing = group_commands.add_parser("list", help="list registered groups")
    listing.set_defaults(handler=groups_list_command)

    users = commands.add_parser("users", help="manage who may sign in to the admin console")
    user_commands = users.add_subparsers(dest="user_command", required=True)
    user_add = user_commands.add_parser(
        "add", help="allow a company user, or update and re-enable an existing one"
    )
    user_add.add_argument("email")
    user_add.add_argument(
        "--role",
        choices=[r.value for r in UserRole],
        help="admin, annotator (assigned tasks only) or viewer (default)",
    )
    user_add.add_argument("--name", help="display name")
    user_add.set_defaults(handler=users_add_command)
    user_list = user_commands.add_parser("list", help="list users")
    user_list.set_defaults(handler=users_list_command)
    user_disable = user_commands.add_parser(
        "disable",
        help="stop a user from signing in and end their sessions; the last administrator stays",
    )
    user_disable.add_argument("email")
    user_disable.set_defaults(handler=users_disable_command)

    gmail = commands.add_parser("gmail", help="show Gmail sync progress or backfill a date range")
    gmail_commands = gmail.add_subparsers(dest="gmail_command", required=True)
    status = gmail_commands.add_parser("status", help="show the collector sync cursor")
    status.set_defaults(handler=gmail_status_command)
    backfill = gmail_commands.add_parser(
        "backfill", help="list mail from the collector mailbox for a date range, then store it"
    )
    backfill.add_argument("--after", type=date.fromisoformat, required=True, metavar="YYYY-MM-DD")
    backfill.add_argument("--before", type=date.fromisoformat, metavar="YYYY-MM-DD")
    backfill.set_defaults(handler=gmail_backfill_command)
    check = gmail_commands.add_parser(
        "check", help="print the mailbox checklist and probe collector and sender access"
    )
    check.set_defaults(handler=gmail_check_command)
    return parser


def main(
    argv: Sequence[str] | None = None,
    *,
    settings: Settings | None = None,
    session_factory: sessionmaker[Session] | None = None,
    out: TextIO | None = None,
) -> int:
    args = build_parser().parse_args(argv)
    settings = settings or get_settings()
    out = out or sys.stdout
    configure_logging(settings.log_level, settings.log_format)

    engine = None
    if session_factory is None:
        engine = create_db_engine(settings.database_url)
        session_factory = create_session_factory(engine)
    handler: Handler = args.handler
    try:
        return handler(args, settings, session_factory, out)
    except OperationalError as exc:
        print(f"error: database unavailable ({type(exc.orig).__name__})", file=sys.stderr)
        return EXIT_ERROR
    finally:
        if engine is not None:
            engine.dispose()


if __name__ == "__main__":
    sys.exit(main())
