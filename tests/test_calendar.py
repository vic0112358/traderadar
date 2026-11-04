from datetime import UTC, date, datetime

import pytest

from traderadar.market.calendar import NYSECalendar


@pytest.mark.parametrize(
    ("now", "expected"),
    [
        ("2025-07-03T16:59:00+00:00", "2025-07-02"),
        ("2025-07-03T17:00:00+00:00", "2025-07-03"),
        ("2025-07-04T20:00:00+00:00", "2025-07-03"),
        ("2025-07-05T20:00:00+00:00", "2025-07-03"),
        ("2025-03-10T19:59:00+00:00", "2025-03-07"),
        ("2025-03-10T20:00:00+00:00", "2025-03-10"),
    ],
)
def test_completed_session(now, expected):
    calendar = NYSECalendar(clock=lambda: datetime.fromisoformat(now))
    assert calendar.latest_completed_session() == date.fromisoformat(expected)


def test_calendar_rejects_naive_clock():
    with pytest.raises(ValueError):
        NYSECalendar().latest_completed_session(datetime(2025, 1, 1))


def test_sessions_skip_holiday():
    assert NYSECalendar(clock=lambda: datetime.now(UTC)).sessions(
        date(2025, 7, 3), date(2025, 7, 7)
    ) == [date(2025, 7, 3), date(2025, 7, 7)]
