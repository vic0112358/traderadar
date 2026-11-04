from datetime import UTC, datetime
from zoneinfo import ZoneInfo

import pytest

from traderadar.db.models import Security, serialize_timestamp, timestamp_now


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        (datetime(2026, 7, 1, 16, 30, tzinfo=UTC), "2026-07-01T12:30:00-04:00"),
        (datetime(2026, 1, 1, 17, 30, tzinfo=UTC), "2026-01-01T12:30:00-05:00"),
    ],
)
def test_timestamps_use_new_york_seasonal_offsets(value: datetime, expected: str) -> None:
    assert serialize_timestamp(value) == expected


def test_repeated_dst_hour_remains_unambiguous() -> None:
    zone = ZoneInfo("America/New_York")
    first = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=0)
    second = datetime(2026, 11, 1, 1, 30, tzinfo=zone, fold=1)
    assert serialize_timestamp(first) == "2026-11-01T01:30:00-04:00"
    assert serialize_timestamp(second) == "2026-11-01T01:30:00-05:00"


def test_naive_timestamp_is_rejected() -> None:
    with pytest.raises(ValueError):
        serialize_timestamp(datetime(2026, 7, 1, 12, 30))


def test_security_timestamps_are_validated_and_normalized() -> None:
    security = Security(symbol="AAPL", created_at="2026-07-01T16:30:00+00:00")
    assert security.created_at == "2026-07-01T12:30:00-04:00"
    with pytest.raises(ValueError):
        security.updated_at = "2026-07-01T12:30:00"


def test_current_timestamp_is_aware_and_readable() -> None:
    value = timestamp_now()
    parsed = datetime.fromisoformat(value)
    assert "T" in value
    assert parsed.utcoffset() is not None
    assert parsed.utcoffset() == parsed.astimezone(ZoneInfo("America/New_York")).utcoffset()
