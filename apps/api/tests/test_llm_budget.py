from datetime import UTC, date, datetime
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import select
from sqlalchemy.orm import Session, sessionmaker

from app.llm import DbTokenBudget, TokenLimitExceeded, TokenUsage
from app.models import LLMUsage

SHANGHAI = ZoneInfo("Asia/Shanghai")


@pytest.fixture
def factory(db_session: Session) -> sessionmaker[Session]:
    """Sessions on the test connection, so commits are rolled back after the test."""
    return sessionmaker(
        bind=db_session.connection(),
        join_transaction_mode="create_savepoint",
        expire_on_commit=False,
    )


def budget(factory: sessionmaker[Session], when: datetime, limit: int = 1000) -> DbTokenBudget:
    return DbTokenBudget(factory, limit, SHANGHAI, now=lambda tz: when.astimezone(tz))


def rows(db_session: Session) -> list[tuple[date, str, str, int, int, int]]:
    query = select(
        LLMUsage.usage_date,
        LLMUsage.provider,
        LLMUsage.model,
        LLMUsage.calls,
        LLMUsage.prompt_tokens,
        LLMUsage.completion_tokens,
    ).order_by(LLMUsage.usage_date, LLMUsage.model)
    return [tuple(row) for row in db_session.execute(query)]  # type: ignore[misc]


def test_calls_add_up_per_day_and_model(
    factory: sessionmaker[Session], db_session: Session
) -> None:
    tracker = budget(factory, datetime(2026, 11, 10, 9, tzinfo=SHANGHAI))

    tracker.record("openai", "deepseek-chat", TokenUsage(prompt_tokens=300, completion_tokens=50))
    tracker.record("openai", "deepseek-chat", TokenUsage(prompt_tokens=200, completion_tokens=30))
    tracker.record("openai", "deepseek-reasoner", TokenUsage(prompt_tokens=10))

    assert rows(db_session) == [
        (date(2026, 11, 10), "openai", "deepseek-chat", 2, 500, 80),
        (date(2026, 11, 10), "openai", "deepseek-reasoner", 1, 10, 0),
    ]
    assert tracker.used(date(2026, 11, 10)) == 590
    assert tracker.used(date(2026, 11, 9)) == 0


def test_day_follows_the_configured_time_zone(
    factory: sessionmaker[Session], db_session: Session
) -> None:
    # 16:30 UTC on the 10th is already the 11th in Shanghai.
    budget(factory, datetime(2026, 11, 10, 16, 30, tzinfo=UTC)).record(
        "openai", "deepseek-chat", TokenUsage(prompt_tokens=1)
    )
    assert rows(db_session)[0][0] == date(2026, 11, 11)


def test_limit_counts_all_models_of_the_day(factory: sessionmaker[Session]) -> None:
    when = datetime(2026, 11, 10, 9, tzinfo=SHANGHAI)
    tracker = budget(factory, when, limit=1000)
    yesterday = budget(factory, datetime(2026, 11, 9, 9, tzinfo=SHANGHAI), limit=1000)
    yesterday.record("openai", "deepseek-chat", TokenUsage(prompt_tokens=5000))

    tracker.record("openai", "deepseek-chat", TokenUsage(prompt_tokens=600))
    tracker.check()
    tracker.record("openai", "deepseek-reasoner", TokenUsage(completion_tokens=400))

    with pytest.raises(TokenLimitExceeded):
        tracker.check()
    # Another process sees the same count.
    with pytest.raises(TokenLimitExceeded):
        budget(factory, when, limit=1000).check()
