"""Stream the two authorised Groups exports into the private lab; no mail on disk in between."""

import hashlib
import json
import re
import subprocess
import sys
import unicodedata
from collections import Counter
from datetime import datetime
from pathlib import Path
from urllib.parse import unquote
from zoneinfo import ZoneInfo

TIME = re.compile(r"[A-Z][a-z]{2} \d{1,2}, \d{4}, \d{1,2}:\d{2}:\d{2} [AP]M(?:\s+\(.+\))?")
MAIL = re.compile(r"[\w.%+'-]+@[\w.-]+\.[a-zA-Z]{2,}")
LOCAL = ZoneInfo("Asia/Shanghai")
GROUPS = ("rosetta-group", "support-group")
ICONS = {"", "\ue15f", "\ue5d4"}


def hash_id(value):
    return hashlib.sha256(value.encode()).hexdigest()


def split_posts(lines):
    stamps = {}
    for i, line in enumerate(lines[:-1]):
        if lines[i + 1].strip() != "\ue83a":
            continue
        value = unicodedata.normalize("NFKC", line).strip()
        if TIME.fullmatch(value):
            stamps[i] = datetime.strptime(value.partition(" (")[0], "%b %d, %Y, %I:%M:%S %p")

    def author_line(index):
        return index - (2 if lines[index - 1].strip().lower() in ("read,", "unread,") else 1)

    indices = list(stamps)
    seen = Counter()
    for pos, i in enumerate(indices):
        time = stamps[i].replace(tzinfo=LOCAL).isoformat()
        seen[time] += 1
        author = lines[author_line(i)].strip()
        addresses = MAIL.findall(author)
        sender = addresses[-1].lower() if addresses else None
        start = i + 2
        end = author_line(indices[pos + 1]) if pos + 1 < len(indices) else len(lines)
        while start < end and lines[start].strip() in ICONS:
            start += 1
        if start < end and re.match(r"^to(?:\s|$)", lines[start].strip(), re.I):
            start += 1
        body = []
        for line in lines[start:end]:
            if line.strip() in {"\ue5d3", "\ue15f", "\ue944", "\ue5d4"}:
                break
            if line.lower().startswith(
                ("you received this message because", "to unsubscribe from this group")
            ):
                break
            body.append(line)
        yield (
            (time, seen[time]),
            {
                "sender": sender,
                "name": author.partition("<")[0].strip() or None,
                "time": time,
                "body": "\n".join(body).strip(),
            },
        )


def corpus(root):
    from openpyxl import load_workbook

    threads = {}
    copies = 0
    for folder in ("email-group-2025", "email-group"):
        base = root / folder
        for group in GROUPS:
            book = load_workbook(base / f"{group}-tracker.xlsx", data_only=True)
            try:
                rows = iter(book["人工标注"].rows)
                header = [c.value for c in next(rows)]
                date_col, link_col = (header.index(s) for s in ("邮件日期", "原邮件"))
                for row in rows:
                    # Only date and local link are used. Human intent labels stay out of inference.
                    path = (base / unquote(row[link_col].hyperlink.target)).resolve()
                    if path.suffix != ".txt" or not path.is_relative_to((base / group).resolve()):
                        raise ValueError("Unexpected export link")
                    lines = path.read_text(encoding="utf-8-sig").replace("\x00", "").splitlines()
                    if not (lines[0].startswith("Subject: ") and lines[1].startswith("URL: ")):
                        raise ValueError("Unexpected export format")
                    uid = hash_id(lines[1][5:].strip())
                    copies += 1
                    item = threads.setdefault(
                        uid,
                        {
                            "title": lines[0][9:].strip(),
                            "posts": {},
                            "groups": set(),
                            "date": row[date_col].value.replace(tzinfo=LOCAL).isoformat(),
                        },
                    )
                    item["groups"].add(group)
                    for key, post in split_posts(lines):
                        old = item["posts"].get(key)
                        if old is None or len(post["body"]) > len(old["body"]):
                            item["posts"][key] = post
            finally:
                book.close()
    print(f"Linked files {copies}, unique threads {len(threads)}", flush=True)
    for uid, item in sorted(threads.items()):
        yield {
            "uid": uid,
            "title": item["title"],
            "groups": sorted(item["groups"]),
            "posts": [item["posts"][k] for k in sorted(item["posts"])],
            "date": item["date"],
        }


def messages(thread):
    from app.connectors.base import NormalizedMessage

    uid = thread["uid"]
    parent = None
    first = None
    # Keep title-only records visible with their tracker date and no invented post content.
    posts = thread["posts"] or [dict(sender=None, name=None, body="", time=thread["date"])]
    for index, post in enumerate(posts):
        msgid = f"<groups.{uid}.{index}@archive.test>"
        time = datetime.fromisoformat(post["time"])
        yield NormalizedMessage(
            source="file",
            source_ref=f"archive:{uid}:{index}" if thread["posts"] else f"archive:{uid}:metadata",
            rfc_message_id=msgid,
            in_reply_to=parent,
            reference_ids=(first,) if first else (),
            internal_date=time,
            sent_at=time if thread["posts"] else None,
            subject=thread["title"],
            from_address=post["sender"],
            from_name=post["name"],
            to_addresses=tuple(group + "@groups.test" for group in thread["groups"]),
            body_text=post["body"],
        )
        first = first or msgid
        parent = msgid


def receive():
    from sqlalchemy import select
    from sqlalchemy.engine import make_url

    from app.core.config import get_settings
    from app.core.db import create_db_engine, create_session_factory, session_scope
    from app.models import MailGroup
    from app.pipeline.run import PipelineConfig, prepare_messages

    settings = get_settings()
    if (
        make_url(settings.database_url).database != "license_lab"
        or settings.mail_source != "file"
        or settings.email_sender != "file"
        or settings.llm_provider != "fake"
        or settings.classification_url != "http://classifiers:8090"
    ):
        raise RuntimeError("Archive import requires the isolated offline lab")
    factory = create_session_factory(create_db_engine(settings.database_url))
    with session_scope(factory) as session:
        for group in (*GROUPS, "lab"):
            address = group + "@groups.test"
            if not session.scalar(select(MailGroup).where(MailGroup.address == address)):
                session.add(MailGroup(name=group, address=address))

    counts = Counter()
    config = PipelineConfig.from_settings(settings)

    def store(batch):
        report = prepare_messages(factory, batch, config=config)
        if report.ingest.failures or report.ingest.unknown_group:
            raise RuntimeError("Batch contains rejected messages or unmatched groups")
        counts.update(stored=report.ingest.stored, duplicates=report.ingest.duplicates)
        print(json.dumps(counts), flush=True)

    batch = []
    for raw in sys.stdin.buffer:
        item = json.loads(raw)
        batch.extend(messages(item))
        counts.update(threads=1, posts=len(item["posts"]), metadata=int(not item["posts"]))
        if len(batch) >= 400:
            store(batch)
            batch.clear()
    if batch:
        store(batch)


def send():
    here = Path(__file__).resolve().parent
    command = ["docker", "compose", "--env-file", ".lab/env", "run", "-T", "--rm", "archive"]
    with subprocess.Popen(command, cwd=here, stdin=subprocess.PIPE) as process:
        for item in corpus(here.parents[1] / "evals/samples/demo/mail"):
            process.stdin.write(json.dumps(item, ensure_ascii=False).encode() + b"\n")
        process.stdin.close()
        if process.wait():
            raise RuntimeError("Archive import failed")


if __name__ == "__main__":
    receive() if sys.argv[1:] == ["receive"] else send()
