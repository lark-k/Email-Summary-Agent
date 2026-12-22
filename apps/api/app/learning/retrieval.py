"""Full-text retrieval of confirmed examples for one classification.

Only the example-set version recorded on the effective configuration is searched, so a
candidate set does not affect mail until that configuration is activated. Postgres ranks
the text. This module then applies the shared isolation rules: drop the current thread,
the same message identity, and anything too close to a held-out case; keep one copy of
near-duplicate text; cap each category; and prefer the categories of the strongest hits
together with the categories they are easy to confuse with. A shared sender domain can
only reorder hits that already passed the score floor.
"""

import re
from collections import Counter
from collections.abc import Collection, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import structlog
from sqlalchemy import func, select
from sqlalchemy.orm import Session

from app.learning.grouping_v1 import lookup_keys, permanent_signature
from app.learning.isolation import body_fingerprint, duplicate_reason, input_fingerprints
from app.models import (
    AnnotationConfirmation,
    DatasetFingerprint,
    DatasetGroup,
    Example,
    ExampleSetMember,
    Exclusion,
    Message,
    Thread,
)
from app.models.enums import SenderKind

logger = structlog.get_logger(__name__)

METHOD = "fulltext"
DOMAIN_BONUS = 0.02
SEED_RATIO = 0.85
_QUERY_TOKENS = 64
_IDENTITY = ("message_ids", "gmail_threads", "message_keys")
_TOKEN = re.compile(r"^[0-9a-z\u4e00-\u9fff]+$")


@dataclass(frozen=True, slots=True)
class RetrievalPolicy:
    limit: int = 5
    min_score: float = 0.4
    per_category: int = 2
    pool: int = 40

    @classmethod
    def from_snapshot(cls, snapshot: Mapping[str, Any] | None) -> "RetrievalPolicy":
        raw = dict((snapshot or {}).get("retrieval") or {})
        values: dict[str, Any] = {}
        for name in ("limit", "per_category", "pool"):
            if name in raw:
                values[name] = int(raw[name])
        if "min_score" in raw:
            values["min_score"] = float(raw["min_score"])
        policy = cls(**values)
        if policy.pool < policy.limit:
            return RetrievalPolicy(
                limit=policy.limit,
                min_score=policy.min_score,
                per_category=policy.per_category,
                pool=policy.limit,
            )
        return policy


@dataclass(frozen=True, slots=True)
class ScoredExample:
    example_id: int
    thread_id: int
    category: str
    category_name: str
    subject: str | None
    text: str
    note: str | None
    score: float
    fingerprints: dict[str, Any]
    domains: frozenset[str] = frozenset()
    method: str = METHOD


def retrieve_examples(
    session: Session,
    *,
    thread: Thread,
    messages: Sequence[Message],
    version_id: int,
    snapshot: Mapping[str, Any],
    embedder: Any = None,
    exclude_ids: Collection[int] = (),
) -> list[ScoredExample]:
    """Examples to show the model, strongest preferred category first.

    ``exclude_ids`` drops examples already shown in a prompt, so a review check can
    look at a different set.
    """
    # Imported lazily: examples imports annotations, which imports classify.
    from app.learning.examples import eligible_query

    excluded = frozenset(exclude_ids)
    policy = RetrievalPolicy.from_snapshot(snapshot)
    query = _query_text(thread.subject, messages)
    vector_hits = _vector_hits(
        session,
        thread,
        query,
        version_id,
        snapshot,
        policy,
        embedder,
        eligible_query,
        excluded,
    )
    if vector_hits is not None:
        return _selected(session, thread, messages, snapshot, policy, vector_hits, version_id)
    tsquery = _tsquery(session, query)
    if tsquery is None:
        return []
    document = func.to_tsvector(
        "simple",
        func.example_search_text(func.coalesce(Example.subject, "") + " " + Example.text),
    )
    match = func.to_tsquery("simple", tsquery)
    # Fraction of the query's own rank, so a few shared common words stay below the floor.
    raw = func.ts_rank_cd(document, match)
    query_rank = func.ts_rank_cd(func.to_tsvector("simple", func.example_search_text(query)), match)
    score = raw / func.nullif(query_rank, 0)
    rows = session.execute(
        eligible_query()
        .join(ExampleSetMember, ExampleSetMember.example_id == Example.id)
        .add_columns(score.label("score"), AnnotationConfirmation.fingerprints)
        .where(
            ExampleSetMember.example_set_version_id == version_id,
            Example.thread_id != thread.id,
            Example.expired_at.is_(None),
            document.bool_op("@@")(match),
            score >= policy.min_score,
            *([Example.id.not_in(excluded)] if excluded else []),
        )
        .order_by(score.desc(), Example.id)
        .limit(policy.pool)
    ).all()
    if not rows:
        return []
    domains = _domains_by_thread(session, [row[0].thread_id for row in rows])
    names = _category_names(snapshot)
    hits = [
        ScoredExample(
            example_id=example.id,
            thread_id=example.thread_id,
            category=example.category,
            category_name=names.get(example.category, example.category),
            subject=example.subject,
            text=example.text,
            note=_note(example.reason),
            score=min(1.0, float(rank)),
            fingerprints=fingerprints,
            domains=domains.get(example.thread_id, frozenset()),
        )
        for example, rank, fingerprints in rows
    ]
    return _selected(
        session,
        thread,
        messages,
        snapshot,
        policy,
        [hit for hit in hits if hit.example_id not in excluded],
        version_id,
    )


def _selected(
    session: Session,
    thread: Thread,
    messages: Sequence[Message],
    snapshot: Mapping[str, Any],
    policy: RetrievalPolicy,
    hits: Sequence[ScoredExample],
    version_id: int,
) -> list[ScoredExample]:
    chosen = choose_examples(
        hits,
        query_fingerprints=input_fingerprints(thread, thread.messages),
        held_out=_held_out(session, hits),
        distinctions=_distinctions(snapshot),
        query_domains=_domains(messages),
        policy=policy,
    )
    logger.info(
        "examples_retrieved",
        thread_id=thread.id,
        example_set_version_id=version_id,
        method=chosen[0].method if chosen else None,
        considered=len(hits),
        used=len(chosen),
        example_ids=[item.example_id for item in chosen],
    )
    return chosen


def _vector_hits(
    session: Session,
    thread: Thread,
    query: str,
    version_id: int,
    snapshot: Mapping[str, Any],
    policy: RetrievalPolicy,
    embedder: Any,
    eligible_query: Any,
    excluded: frozenset[int],
) -> list[ScoredExample] | None:
    """Ready vectors for this model, or None when full-text search should run instead."""
    if embedder is None or not isinstance(snapshot.get("embedding"), dict):
        return None
    from app.llm.embedding import EmbeddingError, embedding_text_hash

    rows = session.execute(
        select(Example.id, Example.subject, Example.text, Example.embedding_hash)
        .join(ExampleSetMember, ExampleSetMember.example_id == Example.id)
        .where(
            ExampleSetMember.example_set_version_id == version_id,
            Example.thread_id != thread.id,
            Example.embedding_model == embedder.identity,
            Example.embedding.is_not(None),
            Example.embedding_hash.is_not(None),
            Example.expired_at.is_(None),
        )
    ).all()
    current = [
        row.id
        for row in rows
        if row.id not in excluded
        and row.embedding_hash == embedding_text_hash(row.subject, row.text)
    ]
    if not current:
        return None
    try:
        query_vector = embedder.embed([query])[0]
    except EmbeddingError as exc:
        logger.warning("embedding_query_failed", error=type(exc).__name__)
        return None
    distance = Example.embedding.cosine_distance(query_vector)
    similarity = 1 - distance
    found = session.execute(
        eligible_query()
        .join(ExampleSetMember, ExampleSetMember.example_id == Example.id)
        .add_columns(similarity.label("score"), AnnotationConfirmation.fingerprints)
        .where(Example.id.in_(current), similarity >= policy.min_score)
        .order_by(distance.asc(), Example.id)
        .limit(policy.pool)
    ).all()
    domains = _domains_by_thread(session, [row[0].thread_id for row in found])
    names = _category_names(snapshot)
    return [
        ScoredExample(
            example_id=example.id,
            thread_id=example.thread_id,
            category=example.category,
            category_name=names.get(example.category, example.category),
            subject=example.subject,
            text=example.text,
            note=_note(example.reason),
            score=min(1.0, max(0.0, float(rank))),
            fingerprints=fingerprints,
            domains=domains.get(example.thread_id, frozenset()),
            method="vector",
        )
        for example, rank, fingerprints in found
    ]


def choose_examples(
    hits: Sequence[ScoredExample],
    *,
    query_fingerprints: Mapping[str, Any],
    held_out: Sequence[Mapping[str, Any]],
    distinctions: Sequence[Sequence[str]],
    query_domains: frozenset[str],
    policy: RetrievalPolicy,
) -> list[ScoredExample]:
    """Apply isolation, near-duplicate collapsing and category preference to ranked hits."""
    usable = [
        hit
        for hit in hits
        if hit.score >= policy.min_score and not _blocked(hit, query_fingerprints, held_out)
    ]
    if not usable:
        return []
    best = max(hit.score for hit in usable)
    cutoff = max(policy.min_score, best * SEED_RATIO)
    seeds = {hit.category for hit in usable if hit.score >= cutoff}
    preferred = _with_confused(seeds, distinctions)

    def order(hit: ScoredExample) -> tuple[bool, float, int]:
        bonus = DOMAIN_BONUS if hit.domains & query_domains else 0.0
        return (hit.category in preferred, hit.score + bonus, -hit.example_id)

    kept: list[ScoredExample] = []
    counts: Counter[str] = Counter()
    bodies: list[dict[str, Any]] = []
    for hit in sorted(usable, key=order, reverse=True):
        if len(kept) >= policy.limit:
            break
        if counts[hit.category] >= policy.per_category:
            continue
        fingerprint = body_fingerprint(hit.text)
        if fingerprint is not None and _near_kept(fingerprint, bodies):
            continue
        kept.append(hit)
        counts[hit.category] += 1
        if fingerprint is not None:
            bodies.append(fingerprint)
    return kept


def disagreement_score(category: str | None, hits: Sequence[ScoredExample]) -> float | None:
    """Score of the strongest hit whose label differs from `category`, if there is one."""
    if not category or not hits:
        return None
    top = max(hits, key=lambda hit: (hit.score, -hit.example_id))
    if top.category == category:
        return None
    return round(min(1.0, top.score), 4)


def used_record(item: ScoredExample, version_id: int) -> dict[str, Any]:
    """What `classification.examples_used` stores; the example text stays in `example`."""
    return {
        "example_id": item.example_id,
        "example_set_version_id": version_id,
        "method": item.method,
        "score": round(item.score, 4),
        "category": item.category,
        "category_name": item.category_name,
        "subject": item.subject,
    }


def _blocked(
    hit: ScoredExample,
    query_fingerprints: Mapping[str, Any],
    held_out: Sequence[Mapping[str, Any]],
) -> bool:
    if _shares_identity(hit.fingerprints, query_fingerprints):
        return True
    signature = permanent_signature(hit.fingerprints)
    return any(duplicate_reason(signature, dict(other)) for other in held_out)


def _shares_identity(left: Mapping[str, Any], right: Mapping[str, Any]) -> bool:
    return any(set(left.get(key) or ()) & set(right.get(key) or ()) for key in _IDENTITY)


def _near_kept(fingerprint: dict[str, Any], kept: Sequence[dict[str, Any]]) -> bool:
    left = _body_only(fingerprint)
    return any(duplicate_reason(left, _body_only(other)) is not None for other in kept)


def _body_only(fingerprint: dict[str, Any]) -> dict[str, Any]:
    return {"message_ids": [], "gmail_threads": [], "message_keys": [], "bodies": [fingerprint]}


def _with_confused(seeds: set[str], distinctions: Sequence[Sequence[str]]) -> set[str]:
    preferred = set(seeds)
    for group in distinctions:
        codes = set(group)
        if codes & seeds:
            preferred |= codes
    return preferred


def _distinctions(snapshot: Mapping[str, Any]) -> tuple[tuple[str, ...], ...]:
    rules = snapshot.get("pipeline", {}).get("prompt_rules", {}).get("distinctions") or ()
    pairs = []
    for rule in rules:
        codes = tuple(str(code) for code in rule.get("categories") or ())
        if len(codes) >= 2:
            pairs.append(codes)
    return tuple(pairs)


def _category_names(snapshot: Mapping[str, Any]) -> dict[str, str]:
    categories = snapshot.get("pipeline", {}).get("categories") or ()
    return {str(row["code"]): str(row.get("name") or row["code"]) for row in categories}


def _held_out(session: Session, hits: Sequence[ScoredExample]) -> list[dict[str, Any]]:
    keys = {key for hit in hits for key in lookup_keys(permanent_signature(hit.fingerprints))}
    if not keys:
        return []
    return list(
        session.scalars(
            select(DatasetFingerprint.fingerprints)
            .join(DatasetGroup)
            .where(
                DatasetGroup.purpose == "eval", DatasetFingerprint.lookup_keys.overlap(sorted(keys))
            )
        )
    )


def _domains(messages: Sequence[Message]) -> frozenset[str]:
    return frozenset(domain for message in messages if (domain := _domain(message.from_address)))


def _domains_by_thread(session: Session, thread_ids: Sequence[int]) -> dict[int, frozenset[str]]:
    rows = session.execute(
        select(Message.thread_id, Message.from_address)
        .outerjoin(Exclusion, Exclusion.message_id == Message.id)
        .where(
            Message.thread_id.in_(set(thread_ids)),
            Message.sender_kind == SenderKind.CUSTOMER,
            Exclusion.id.is_(None),
        )
    ).all()
    found: dict[int, set[str]] = {}
    for thread_id, address in rows:
        domain = _domain(address)
        if domain:
            found.setdefault(thread_id, set()).add(domain)
    return {thread_id: frozenset(domains) for thread_id, domains in found.items()}


def _domain(address: str | None) -> str | None:
    if not address or "@" not in address:
        return None
    return address.rsplit("@", 1)[1].strip().lower() or None


def _note(reason: object) -> str | None:
    if not isinstance(reason, dict):
        return None
    note = reason.get("note")
    if not isinstance(note, str):
        return None
    cleaned = " ".join(note.split())
    return cleaned[:200] or None


def _query_text(subject: str | None, messages: Sequence[Message]) -> str:
    parts = [subject or ""]
    parts.extend(message.cleaned_body or "" for message in messages)
    return "\n".join(parts)[:8000]


def _tsquery(session: Session, text_value: str) -> str | None:
    spaced = session.scalar(select(func.example_search_text(text_value)))
    if not isinstance(spaced, str) or not spaced:
        return None
    chosen: list[str] = []
    seen: set[str] = set()
    for token in reversed(spaced.split()):
        if token in seen or _TOKEN.fullmatch(token) is None:
            continue
        if token.isascii() and len(token) < 3:
            continue
        seen.add(token)
        chosen.append(token)
        if len(chosen) == _QUERY_TOKENS:
            break
    if not chosen:
        return None
    return " | ".join(reversed(chosen))
