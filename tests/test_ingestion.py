"""Service contracts tested without network or wall-clock sleeps."""

from contextlib import contextmanager
from datetime import datetime, timedelta
from types import SimpleNamespace
from zoneinfo import ZoneInfo

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from traderadar.db.models import Base, DailyPrice, RefreshLog
from traderadar.ingestion import IngestionService
from traderadar.providers.contracts import DailyBar, Listing, PriceBatch

NOW = datetime(2026, 10, 9, 18, tzinfo=ZoneInfo("America/New_York"))
DAY = NOW.date()


@pytest.fixture
def service():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)

    @contextmanager
    def sessions():
        with Session(engine) as session, session.begin():
            yield session

    listing = SimpleNamespace(
        fetch_listings=lambda: [
            Listing(symbol="AAA", exchange="NYSE", asset_type="stock"),
            Listing(symbol="BAD", exchange="NYSE", asset_type="stock"),
        ]
    )
    calls = []

    def fetch(symbols, start, end):
        calls.append((symbols, start, end))
        return PriceBatch(
            bars={
                symbol: [
                    DailyBar(session_date=DAY, open=20, high=21, low=19, close=20, volume=2_000_000)
                ]
                for symbol in symbols
                if symbol != "BAD"
            },
            errors={symbol: "temporary outage" for symbol in symbols if symbol == "BAD"},
        )

    calendar = SimpleNamespace(
        latest_completed_session=lambda now: DAY,
        sessions=lambda start, end: [
            start + timedelta(days=i)
            for i in range((end - start).days + 1)
            if (start + timedelta(days=i)).weekday() < 5
        ],
    )
    svc = IngestionService(
        sessions,
        listing,
        SimpleNamespace(fetch_daily_bars=fetch),
        calendar,
        clock=lambda: NOW,
        sleep=lambda _: None,
    )
    svc.update_universe()
    return svc, sessions, calls


def test_partial_failure_retries_only_failed_symbol_and_retains_success(service):
    svc, sessions, calls = service
    result = svc.sync()
    assert {item["symbol"] for item in result["synced"]} == {"AAA"}
    assert result["failed"] == {"BAD": "temporary outage"}
    assert len(calls) == 4
    assert calls[1][0] == ["BAD"]
    with sessions() as session:
        assert len(list(session.scalars(select(DailyPrice)))) == 1
        assert [log.state for log in session.scalars(select(RefreshLog))] == [
            "success",
            "failed",
            "success",
        ]
    svc.sync()
    assert calls[-1][0] == ["BAD"]
    assert not any("AAA" in call[0] for call in calls[4:])


def test_cooldown_reconciliation_and_unfinished_bar_filter(service):
    svc, _, calls = service
    first = svc.sync(["AAA"])
    assert first["synced"][0]["full_refresh"]
    assert svc.sync(["AAA"])["skipped"] == ["AAA"]
    assert len(calls) == 2
    assert svc.sync(["AAA"], reconcile=True)["synced"]
    svc.clock = lambda: NOW + timedelta(hours=2)
    svc.sync(["AAA"])
    assert calls[-1][1] == DAY - timedelta(days=10)
    assert calls[-1][2] == DAY + timedelta(days=1)


def test_status_reports_short_history_without_prelisting_gap(service):
    svc, _, _ = service
    svc.sync(["AAA"])
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert not row["stale"]
    assert row["gaps"] == []
    assert row["eligibility_reasons"] == ["insufficient_history"]
    assert row["coverage_start"] == DAY.isoformat()


def test_unknown_symbols_and_empty_snapshot_rejected(service):
    svc, _, _ = service
    with pytest.raises(ValueError, match="Unknown"):
        svc.sync(["NOPE"])
    svc.universe.fetch_listings = lambda: []
    with pytest.raises(ValueError, match="empty"):
        svc.update_universe()


def test_aware_clock_required(service):
    svc, _, _ = service
    svc.clock = lambda: datetime(2026, 10, 9)
    with pytest.raises(ValueError, match="timezone-aware"):
        svc.sync()


def test_partial_history_preserved_but_failed_attempt_retries(service):
    svc, sessions, calls = service
    svc.prices.fetch_daily_bars = lambda symbols, start, end: PriceBatch(
        bars={
            "AAA": [
                DailyBar(
                    session_date=DAY - timedelta(days=1),
                    open=20,
                    high=21,
                    low=19,
                    close=20,
                    volume=2_000_000,
                )
            ]
        }
    )
    result = svc.sync(["AAA"])
    assert not result["synced"]
    assert "Incomplete coverage" in result["failed"]["AAA"]
    with sessions() as session:
        assert len(list(session.scalars(select(DailyPrice)))) == 1
    svc.prices.fetch_daily_bars = lambda symbols, start, end: PriceBatch(
        bars={
            "AAA": [
                DailyBar(session_date=DAY, open=20, high=21, low=19, close=20, volume=2_000_000)
            ]
        }
    )
    assert svc.sync(["AAA"])["synced"]


def test_nontrading_session_rejected_and_unfinished_session_ignored(service):
    svc, sessions, _ = service

    def bars(symbols, start, end):
        return PriceBatch(
            bars={
                "AAA": [
                    DailyBar(
                        session_date=DAY - timedelta(days=6),
                        open=20,
                        high=21,
                        low=19,
                        close=20,
                        volume=2_000_000,
                    )
                ]
            }
        )

    svc.prices.fetch_daily_bars = bars
    assert "nontrading" in svc.sync(["AAA"])["failed"]["AAA"]
    with sessions() as session:
        assert not list(session.scalars(select(DailyPrice)))


def test_ambiguous_broad_symbols_are_not_fetched(service):
    from traderadar.db.models import Security

    svc, sessions, calls = service
    with sessions() as session:
        session.add(
            Security(symbol="AAA", exchange="NASDAQ", asset_type="STOCK", listing_status="ACTIVE")
        )
    result = svc.sync()
    assert result["failed"]["AAA"] == "Ambiguous active security identity"
    assert all("AAA" not in symbols for symbols, _, _ in calls)
    assert len(svc.cache_status(["AAA"])["symbols"]) == 2


def test_internal_gap_is_stale_even_with_latest_session(service):
    svc, _, _ = service
    svc.prices.fetch_daily_bars = lambda symbols, start, end: PriceBatch(
        bars={
            "AAA": [
                DailyBar(session_date=day, open=20, high=21, low=19, close=20, volume=2_000_000)
                for day in [DAY - timedelta(days=2), DAY]
            ]
        }
    )
    svc.sync(["AAA"])
    status = svc.cache_status(["AAA"])["symbols"][0]
    assert status["latest_session"] == DAY.isoformat()
    assert status["stale"]
    assert status["gaps"] == [(DAY - timedelta(days=1)).isoformat()]


def test_eligibility_thresholds_configurable(service):
    svc, _, _ = service
    svc.prices.fetch_daily_bars = lambda symbols, start, end: PriceBatch(
        bars={
            "AAA": [
                DailyBar(session_date=day, open=20, high=21, low=19, close=20, volume=2_000_000)
                for day in svc.calendar.sessions(DAY - timedelta(days=45), DAY)
            ]
        }
    )
    svc.sync(["AAA"])
    assert svc.cache_status(["AAA"])["symbols"][0]["eligible"]
    svc.min_price = 20
    svc.min_average_volume = 2_000_000
    svc.min_history_sessions = 100
    assert set(svc.cache_status(["AAA"])["symbols"][0]["eligibility_reasons"]) == {
        "price",
        "volume",
    }
    assert svc.cache_status(["AAA"])["symbols"][0]["history_readiness"]["status"] == "INCOMPLETE"


def test_old_cached_gap_bypasses_ttl_and_expands_overlap_for_immediate_repair(service):
    from sqlalchemy import delete

    svc, sessions, calls = service
    provider_calls = []

    def fetch(symbols, start, end):
        provider_calls.append((start, end))
        days = svc.calendar.sessions(max(start, DAY - timedelta(days=90)), DAY)
        return PriceBatch(
            bars={
                "AAA": [
                    DailyBar(session_date=day, open=20, high=21, low=19, close=20, volume=2_000_000)
                    for day in days
                ]
            }
        )

    svc.prices.fetch_daily_bars = fetch
    assert svc.sync(["AAA"])["synced"]
    missing = DAY - timedelta(days=42)
    assert missing.weekday() < 5
    with sessions() as session:
        session.execute(delete(DailyPrice).where(DailyPrice.date == missing))
    assert svc.cache_status(["AAA"])["symbols"][0]["stale"]
    repaired = svc.sync(["AAA"])
    assert not repaired["skipped"]
    assert repaired["synced"]
    assert provider_calls[-1][0] == missing - timedelta(days=svc.overlap_days)
    assert svc.cache_status(["AAA"])["symbols"][0]["gaps"] == []
