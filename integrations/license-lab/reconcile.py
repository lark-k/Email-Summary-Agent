"""Apply the current category rules to existing lab decisions without re-dispatching."""

import argparse
import json
from collections import Counter

from sqlalchemy import select, text
from sqlalchemy.engine import make_url
from sqlalchemy.orm import selectinload

from app.core.config import get_settings
from app.core.db import create_db_engine, create_session_factory
from app.learning.catalog import offered_categories
from app.learning.configs import active_config
from app.learning.restrictions import Restrictions
from app.llm import ClassificationRequest, FakeLLM, classify
from app.models import Category, Classification, LicenseDecision, Message, Thread
from app.pipeline.classify import _message_input, customer_messages
from app.pipeline.coordination import (
    LICENSE_CATEGORIES,
    category_code,
    category_confidence,
    coordinate,
    platform_review_flags,
)
from app.pipeline.priority import BoostRules, prioritize_threads
from app.pipeline.workflow_config import Workflows
from app.pipeline.workflows import decision


def reconcile(session, *, apply=False, review_only=False):
    effective = active_config(session)
    if not effective or effective.snapshot["model"]["llm_provider"] != "fake":
        raise RuntimeError("Expected the offline lab configuration")
    workflows = Workflows.model_validate(effective.snapshot["workflows"])
    offered = offered_categories(session, effective)
    categories = {c.code: c.id for c in session.scalars(select(Category))}
    restrictions = Restrictions.load(session)
    query = (
        select(Thread)
        .join(Classification)
        .join(LicenseDecision, LicenseDecision.thread_id == Thread.id)
        .where(
            LicenseDecision.intent.in_(LICENSE_CATEGORIES),
            LicenseDecision.status.in_(("pending", "dispatched")),
        )
        .options(
            selectinload(Thread.classification),
            selectinload(Thread.license_decision),
            selectinload(Thread.messages).selectinload(Message.exclusion),
            selectinload(Thread.messages).selectinload(Message.group_links),
        )
        .order_by(Thread.id)
        .execution_options(populate_existing=True)
    )
    if review_only:
        query = query.where(
            Classification.platform_result["coordinated_code"].astext.is_not(None),
            Classification.platform_result["reasons"] == ["insufficient_evidence"],
            Classification.review_reasons.contains(["low_confidence"]),
        )
    if apply:
        query = query.with_for_update(of=(Thread, Classification))

    changed = []
    counts = {"archive": Counter(), "fixture": Counter()}
    for thread in session.scalars(query):
        row = thread.classification
        license_row = thread.license_decision
        refs = [m.source_ref or "" for m in thread.messages]
        if refs and all(ref.startswith("archive:") for ref in refs):
            stats = counts["archive"]
        elif refs and all(ref.startswith("/fixtures/") for ref in refs):
            stats = counts["fixture"]
        else:
            raise RuntimeError("Unexpected source in the lab")
        stats["eligible"] += 1
        raw = row.platform_result
        posts = customer_messages(thread.messages)
        if (
            restrictions.blocks(thread)
            or "category" in row.locked_fields
            or not raw
            or not posts
            or row.classified_message_id != posts[-1].id
            or license_row.message_id != posts[-1].id
            or row.effective_config_id != effective.id
            or license_row.effective_config_id != effective.id
            or license_row.intent != license_row.details.get("code")
            or any(m.cleaned_body is None or m.bodies_expired_at for m in posts)
        ):
            stats["skipped"] += 1
            continue
        if row.category_id != categories.get(category_code(raw)):
            stats["skipped"] += 1
            continue
        request = ClassificationRequest(
            subject=thread.subject,
            messages=tuple(_message_input(m) for m in posts),
            categories=offered,
            processing_config=effective.snapshot,
        )
        result = coordinate(raw, license_row.details, request, workflows.platform)
        code = category_code(result)
        category_changed = code != category_code(raw)
        if review_only and (category_changed or "coordinated_code" not in result):
            stats["skipped"] += 1
            continue
        flags = platform_review_flags(result, code, row.review_reasons)
        review_changed = flags != row.review_reasons
        if not category_changed and not review_changed:
            stats["already_applied" if "coordinated_code" in raw else "preserved"] += 1
            continue
        stats[code] += 1
        stats["changes"] += 1
        if review_changed:
            stats["review_changes"] += 1
        if not apply:
            continue
        if review_changed:
            row.review_reasons = flags
            row.needs_review = bool(flags)
        if not category_changed:
            continue

        # Only refresh a generated title when it still exactly matches the old one.
        # No API calls, model inference, task creation or updates to License tables.
        before = classify(FakeLLM(), request, decided=decision(raw)).output
        after = classify(FakeLLM(), request, decided=decision(result)).output
        if not before or not after:
            raise RuntimeError("Cannot verify generated summary")
        for field in ("summary_zh", "summary_en"):
            if field not in row.locked_fields and getattr(row, field) == getattr(before, field):
                setattr(row, field, getattr(after, field))
        row.category_id = categories[code]
        row.platform_result = result
        row.confidence = category_confidence(result)
        changed.append(thread.id)
    if changed:
        session.flush()
        prioritize_threads(session, changed, rules=BoostRules(), effective=effective)
    return counts


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="Commit the changes to the lab")
    parser.add_argument(
        "--review-only",
        action="store_true",
        help="Only clear redundant review flags on verified, already coordinated categories",
    )
    args = parser.parse_args()
    settings = get_settings()
    if (
        make_url(settings.database_url).database != "license_lab"
        or settings.mail_source != "file"
        or settings.email_sender != "file"
        or settings.llm_provider != "fake"
        or settings.classification_url != "http://classifiers:8090"
    ):
        raise RuntimeError("Only run inside the isolated file-mode lab")
    factory = create_session_factory(create_db_engine(settings.database_url))
    with factory.begin() as session:
        if not args.apply:
            session.execute(text("SET TRANSACTION READ ONLY"))
        counts = reconcile(session, apply=args.apply, review_only=args.review_only)
    print(json.dumps({"applied": args.apply, **counts}, sort_keys=True))


if __name__ == "__main__":
    main()
