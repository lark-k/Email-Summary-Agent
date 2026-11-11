"""Digest periods: half-open windows of local business days, stored and queried in UTC."""

from datetime import UTC, date, datetime, time, timedelta
from zoneinfo import ZoneInfo


def day_start(day: date, tz: ZoneInfo) -> datetime:
    """Local midnight at the start of `day`, in UTC."""
    return datetime.combine(day, time(), tzinfo=tz).astimezone(UTC)


def daily_window(day: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """`[00:00, 24:00)` of the local business day `day`."""
    return day_start(day, tz), day_start(day + timedelta(days=1), tz)


def weekly_window(week_start: date, tz: ZoneInfo) -> tuple[datetime, datetime]:
    """Monday 00:00 to the next Monday 00:00, local time."""
    if week_start.weekday() != 0:
        raise ValueError(f"a week starts on a Monday, not {week_start:%A}")
    return day_start(week_start, tz), day_start(week_start + timedelta(days=7), tz)


def business_date(moment: datetime, tz: ZoneInfo) -> date:
    return moment.astimezone(tz).date()


def previous_business_day(now: datetime, tz: ZoneInfo) -> date:
    """The day a daily digest sent at `now` covers."""
    return business_date(now, tz) - timedelta(days=1)


def previous_week_start(now: datetime, tz: ZoneInfo) -> date:
    """The Monday of the week before the one containing `now`, which a weekly digest covers."""
    today = business_date(now, tz)
    return today - timedelta(days=today.weekday() + 7)
