"""Daily token budget of the model service, counted per natural day in the configured time zone.

The budget is checked before each call, so the last call of a day can go over the limit by
its own size; after that every call is refused until the next day.
"""

from abc import ABC, abstractmethod
from collections import defaultdict
from collections.abc import Callable
from datetime import date, datetime
from zoneinfo import ZoneInfo

import structlog
from sqlalchemy import func, select
from sqlalchemy.dialects.postgresql import insert
from sqlalchemy.orm import Session, sessionmaker

from app.core.db import session_scope
from app.llm.base import LLMError, TokenUsage
from app.models import LLMUsage

logger = structlog.get_logger(__name__)


class TokenLimitExceeded(LLMError):
    """Today's token budget is used up; no call is made until the next day."""


class TokenBudget(ABC):
    def __init__(
        self,
        daily_limit: int,
        tz: ZoneInfo,
        *,
        now: Callable[[ZoneInfo], datetime] = datetime.now,
    ) -> None:
        self.daily_limit = daily_limit
        self.tz = tz
        self._now = now

    def today(self) -> date:
        return self._now(self.tz).date()

    def check(self) -> None:
        """Raise `TokenLimitExceeded` when today's budget is used up."""
        day = self.today()
        used = self.used(day)
        if used >= self.daily_limit:
            logger.error(
                "llm_daily_token_limit_reached",
                day=day.isoformat(),
                used=used,
                limit=self.daily_limit,
            )
            raise TokenLimitExceeded(f"daily token limit of {self.daily_limit} reached")

    @abstractmethod
    def used(self, day: date) -> int:
        """Prompt plus completion tokens of `day` across all providers and models."""

    @abstractmethod
    def record(self, provider: str, model: str, usage: TokenUsage) -> None:
        """Count one call with its tokens on today's total."""


class MemoryTokenBudget(TokenBudget):
    """Counts in this process only; for tests and one-off local runs."""

    def __init__(
        self,
        daily_limit: int,
        tz: ZoneInfo,
        *,
        now: Callable[[ZoneInfo], datetime] = datetime.now,
    ) -> None:
        super().__init__(daily_limit, tz, now=now)
        self.calls: dict[tuple[date, str, str], int] = defaultdict(int)
        self.tokens: dict[tuple[date, str, str], int] = defaultdict(int)

    def used(self, day: date) -> int:
        return sum(total for (d, _, _), total in self.tokens.items() if d == day)

    def record(self, provider: str, model: str, usage: TokenUsage) -> None:
        key = (self.today(), provider, model)
        self.calls[key] += 1
        self.tokens[key] += usage.total_tokens


class DbTokenBudget(TokenBudget):
    """Counts in `llm_usage`, shared by the API and worker processes."""

    def __init__(
        self,
        session_factory: sessionmaker[Session],
        daily_limit: int,
        tz: ZoneInfo,
        *,
        now: Callable[[ZoneInfo], datetime] = datetime.now,
    ) -> None:
        super().__init__(daily_limit, tz, now=now)
        self.session_factory = session_factory

    def used(self, day: date) -> int:
        total = func.coalesce(func.sum(LLMUsage.prompt_tokens + LLMUsage.completion_tokens), 0)
        with session_scope(self.session_factory) as session:
            return int(session.scalar(select(total).where(LLMUsage.usage_date == day)) or 0)

    def record(self, provider: str, model: str, usage: TokenUsage) -> None:
        stmt = insert(LLMUsage).values(
            usage_date=self.today(),
            provider=provider,
            model=model,
            calls=1,
            prompt_tokens=usage.prompt_tokens,
            completion_tokens=usage.completion_tokens,
        )
        stmt = stmt.on_conflict_do_update(
            index_elements=[LLMUsage.usage_date, LLMUsage.provider, LLMUsage.model],
            set_={
                "calls": LLMUsage.calls + 1,
                "prompt_tokens": LLMUsage.prompt_tokens + stmt.excluded.prompt_tokens,
                "completion_tokens": LLMUsage.completion_tokens + stmt.excluded.completion_tokens,
                "updated_at": func.now(),
            },
        )
        with session_scope(self.session_factory) as session:
            session.execute(stmt)
