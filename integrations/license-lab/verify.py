"""Verify the isolated replay, including the Agent's copy of each receipt. Print counts only."""

import json
from collections import Counter

import httpx2
from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory
from app.models import LicenseTask
from app.pipeline.classify import threads_to_classify
from app.pipeline.dispatch import LAB_URL, Receipt, enabled

COVERAGE = text("""
    WITH sources AS (
        SELECT thread_id, count(*) AS messages,
               CASE WHEN bool_and(source_ref LIKE 'archive:%') THEN 'archive'
                    WHEN bool_and(source_ref LIKE '/fixtures/%') THEN 'fixture'
                    ELSE 'other' END AS source
        FROM message GROUP BY thread_id
    )
    SELECT s.source, s.messages, t.id, t.last_customer_message_at IS NOT NULL AS eligible,
           c.platform_result IS NOT NULL AS classified, d.intent, d.status,
           d.details->>'task_id' AS task, d.details->'agent'->>'ticket' AS ticket,
           d.details->'agent'->>'state' AS state
    FROM sources s JOIN thread t ON t.id=s.thread_id
    LEFT JOIN classification c ON c.thread_id=t.id
    LEFT JOIN license_decision d ON d.thread_id=t.id
""")


def verify(session, items):
    problems = Counter()
    counts = {"archive": Counter(), "fixture": Counter()}
    sources = {}
    decisions = {}
    for row in session.execute(COVERAGE):
        if row.source not in counts:
            problems["unknown_source"] += 1
            continue
        sources[row.id] = row.source
        group = counts[row.source]
        group.update(threads=1, messages=row.messages, eligible=int(row.eligible))
        if not row.eligible:
            continue
        if not row.classified or not row.status or row.status in {"pending", "failed"}:
            problems["unfinished"] += 1
        if row.classified:
            group["classified"] += 1
        group[row.status or "unprocessed"] += 1
        if row.status == "dispatched":
            decisions[row.task] = (row.id, row.intent, row.ticket, row.state)
            group["dispatched_" + row.intent] += 1

    receipts = {r.request_id: r for r in items}
    if len(receipts) != len(items) or len({r.ticket for r in items}) != len(items):
        problems["duplicate_receipt"] += 1
    for task in session.scalars(select(LicenseTask)):
        if task.status == "held":
            continue
        if task.status != "dispatched" or not task.agent_result or task.attempts:
            problems["unconfirmed_delivery"] += 1
            continue
        receipt = Receipt.model_validate(task.agent_result)
        if receipts.pop(receipt.request_id, None) != receipt:
            problems["out_of_sync"] += 1
        expected = (task.thread_id, task.intent, receipt.ticket, receipt.state)
        if str(task.id) in decisions and decisions.pop(str(task.id)) != expected:
            problems["stale_decision"] += 1
        if (receipt.conversation, receipt.intent) != expected[:2]:
            problems["mismatched_request"] += 1
        source = sources.get(task.thread_id)
        if source == "archive" and (
            receipt.test
            or receipt.proposal_id
            or receipt.action
            or receipt.state not in {"review", "diagnosed", "duplicate"}
        ):
            problems["archive_mutation_risk"] += 1
        if source:
            counts[source]["agent_" + receipt.state] += 1
    if decisions or receipts:
        problems["unmatched"] = len(decisions) + len(receipts)
    return counts, problems


def main():
    settings = get_settings()
    if not enabled(settings) or make_url(settings.database_url).database != "license_lab":
        raise RuntimeError("Only run inside the private lab")
    factory = create_session_factory(create_db_engine(settings.database_url))
    with factory() as session:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        with httpx2.Client(base_url=LAB_URL, timeout=20, trust_env=False) as client:
            response = client.get("/inbox")
            response.raise_for_status()
            items = [Receipt.model_validate(row) for row in response.json()["items"]]
        counts, problems = verify(session, items)
        pending = threads_to_classify(session, retry_license=True)
        print(json.dumps({"counts": counts, "pending": len(pending), "issues": problems}))
        return int(bool(pending or problems))


if __name__ == "__main__":
    raise SystemExit(main())
