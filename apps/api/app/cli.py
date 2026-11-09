"""Command line tools: `email-digest import PATH...` and `email-digest groups ...`.

Exit codes: 0 success, 1 some items failed (the rest is committed), 2 usage or
database errors.
"""

import argparse
import sys
from collections.abc import Callable, Sequence
from pathlib import Path
from typing import TextIO

from sqlalchemy import select
from sqlalchemy.exc import OperationalError
from sqlalchemy.orm import Session, sessionmaker

from app.connectors import FileSource
from app.core.config import Settings, get_settings
from app.core.db import create_db_engine, create_session_factory, session_scope
from app.core.logging import configure_logging
from app.models import MailGroup
from app.pipeline.ingest import ingest_messages, parse_list_id

EXIT_OK = 0
EXIT_PARTIAL = 1
EXIT_ERROR = 2

Handler = Callable[[argparse.Namespace, Settings, sessionmaker[Session], TextIO], int]


def import_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    with session_scope(factory) as session:
        report = ingest_messages(
            session, FileSource(args.paths).fetch(), digest_sender=settings.digest_sender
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


def groups_add_command(
    args: argparse.Namespace, settings: Settings, factory: sessionmaker[Session], out: TextIO
) -> int:
    address = args.address.strip().lower()
    list_id = parse_list_id(args.list_id) if args.list_id else None
    with session_scope(factory) as session:
        group = session.scalar(select(MailGroup).where(MailGroup.address == address))
        action = "updated" if group else "added"
        if group is None:
            group = MailGroup(address=address)
            session.add(group)
        group.list_id = list_id
        group.name = args.name or group.name or address.partition("@")[0]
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


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="email-digest")
    commands = parser.add_subparsers(dest="command", required=True)

    importer = commands.add_parser("import", help="import .eml / .mbox files or directories")
    importer.add_argument("paths", nargs="+", type=Path, metavar="PATH")
    importer.set_defaults(handler=import_command)

    groups = commands.add_parser("groups", help="register the groups mail is attributed to")
    group_commands = groups.add_subparsers(dest="group_command", required=True)
    add = group_commands.add_parser("add", help="add a group, or update it if it exists")
    add.add_argument("address", help="group address, e.g. sales@example.com")
    add.add_argument("--list-id", help="List-Id, e.g. sales.example.com")
    add.add_argument("--name", help="display name; defaults to the address local part")
    add.set_defaults(handler=groups_add_command)
    listing = group_commands.add_parser("list", help="list registered groups")
    listing.set_defaults(handler=groups_list_command)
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
