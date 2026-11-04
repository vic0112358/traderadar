"""NYSE sessions determined from the exchange calendar, including early closes."""

from collections.abc import Callable
from datetime import UTC, date, datetime
from typing import Any, Protocol, cast
from zoneinfo import ZoneInfo


class MarketCalendar(Protocol):
    def latest_completed_session(self, now: datetime | None = None) -> date: ...
    def sessions(self, start: date, end: date) -> list[date]: ...


class NYSECalendar:
    def __init__(
        self, *, clock: Callable[[], datetime] | None = None, calendar: Any = None
    ) -> None:
        self.clock = clock or (lambda: datetime.now(UTC))
        self._calendar = calendar

    @property
    def calendar(self) -> Any:
        if self._calendar is None:
            import exchange_calendars as xcals  # type: ignore[import-untyped]

            self._calendar = xcals.get_calendar("XNYS")
        return self._calendar

    def latest_completed_session(self, now: datetime | None = None) -> date:
        now = now or self.clock()
        if now.tzinfo is None or now.utcoffset() is None:
            raise ValueError("Clock must return a timezone-aware datetime")
        session = self.calendar.date_to_session(
            now.astimezone(ZoneInfo("America/New_York")).date(), direction="previous"
        )
        if self.calendar.session_close(session).to_pydatetime() > now:
            session = self.calendar.previous_session(session)
        return cast(date, session.date())

    def sessions(self, start: date, end: date) -> list[date]:
        if end < start:
            return []
        return [session.date() for session in self.calendar.sessions_in_range(start, end)]
