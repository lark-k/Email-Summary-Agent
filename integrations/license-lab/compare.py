"""Read-only comparison with saved predictions on the same local mail and frozen workflows."""

import json
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from time import perf_counter

from sqlalchemy import select, text
from sqlalchemy.engine import make_url

from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory
from app.learning.catalog import offered_categories
from app.learning.configs import active_config
from app.learning.restrictions import Restrictions
from app.llm import ClassificationRequest, FakeLLM
from app.models import Classification, LicenseDecision, Thread
from app.pipeline.classify import _message_input, customer_messages
from app.pipeline.workflow_config import Workflows
from app.pipeline.workflows import license_prediction, platform_prediction


def measure(fn, policy, request):
    start = perf_counter()
    result, _ = fn(policy, request, FakeLLM())
    return result, perf_counter() - start


def compare(limit):
    settings = get_settings()
    if (
        make_url(settings.database_url).database != "license_lab"
        or settings.mail_source != "file"
        or settings.classification_url
        not in {
            "http://classifiers:8090",
            "http://classifiers-cuda:8090",
            "http://classifiers-cpu:8090",
        }
    ):
        raise RuntimeError("Only run inside the private lab")
    factory = create_session_factory(create_db_engine(settings.database_url))
    stats, changed, delta = Counter(), Counter(), Counter()
    elapsed = Counter()
    with factory() as session, ThreadPoolExecutor(max_workers=1) as pool:
        session.execute(text("SET TRANSACTION ISOLATION LEVEL REPEATABLE READ, READ ONLY"))
        current = active_config(session)
        policies = Workflows.model_validate(current.snapshot["workflows"])
        if policies != Workflows():
            raise RuntimeError("Expected the two frozen workflows")
        categories = offered_categories(session, current)
        rules = Restrictions.load(session)
        query = (
            select(Classification.thread_id)
            .join(LicenseDecision, LicenseDecision.thread_id == Classification.thread_id)
            .where(
                Classification.effective_config_id == current.id,
                LicenseDecision.effective_config_id == current.id,
                Classification.platform_result.is_not(None),
                LicenseDecision.status != "failed",
            )
            .order_by(Classification.created_at, Classification.thread_id)
            .limit(limit)
        )
        for tid in session.scalars(query).all():
            thread = session.get_one(Thread, tid)
            decision = thread.license_decision
            posts = customer_messages(thread.messages)
            if (
                rules.blocks(thread)
                or decision.details.get("reviewed")
                or not posts
                or posts[-1].id != decision.message_id
                or any(m.bodies_expired_at is not None or m.cleaned_body is None for m in posts)
            ):
                stats["skipped"] += 1
                continue
            request = ClassificationRequest(
                subject=thread.subject,
                thread_key=str(tid),
                categories=categories,
                messages=tuple(_message_input(m) for m in posts),
                processing_config=current.snapshot,
            )
            started = perf_counter()
            future = pool.submit(measure, license_prediction, policies.license, request)
            business, p_time = measure(platform_prediction, policies.platform, request)
            license_result, l_time = future.result()
            if stats["compared"]:
                elapsed.update(platform=p_time, license=l_time, both=perf_counter() - started)
                stats["warm"] += 1
            stats.update(compared=1, posts=len(posts), with_replies=int(len(posts) > 1))
            for name, before, after in [
                ("platform", thread.classification.platform_result, business),
                ("license", decision.details, license_result),
            ]:
                for key in (
                    "code",
                    "reasons",
                    "automatic",
                    "first",
                    "updates",
                    "initial",
                    "low_match",
                ):
                    if before.get(key) != after.get(key):
                        changed[name + "_" + key] += 1
                for key in ("scores", "pairs", "specialists"):
                    if key in before:
                        field = name + "_" + key
                        delta[field] = max(
                            delta[field],
                            max(abs(val - after[key][label]) for label, val in before[key].items()),
                        )
                if name == "platform":
                    delta["fit"] = max(delta["fit"], abs(before["fit"] - after["fit"]))
                else:
                    was_eligible = not before["reasons"] and before["code"] != "unclassified"
                    now_eligible = not after["reasons"] and after["code"] != "unclassified"
                    stats["eligible"] += int(was_eligible)
                    changed_dispatch = was_eligible != now_eligible or (
                        was_eligible and before["code"] != after["code"]
                    )
                    if changed_dispatch:
                        changed["license_dispatch"] += 1
            if stats["compared"] % 25 == 0:
                print("Compared", stats["compared"], "changes", dict(changed), flush=True)
    print(
        json.dumps(
            {
                "counts": dict(stats),
                "changes": dict(changed),
                "max_abs": dict(delta),
                "mean_warm_ms": {k: round(1000 * v / stats["warm"], 2) for k, v in elapsed.items()},
            }
        ),
        flush=True,
    )
    return int(bool(changed) or stats["compared"] < 2)


if __name__ == "__main__":
    raise SystemExit(compare(int(sys.argv[1]) if sys.argv[1:] else 50))
