"""Observed option coverage is causal, bounded, and independent of daily volume."""

from datetime import UTC, datetime, timedelta

import pytest
from sqlalchemy import create_engine, func, select
from sqlalchemy.orm import sessionmaker

from traderadar.db.models import Base
from traderadar.options.long_dated import LongDatedEligibilityService, LongDatedPolicy
from traderadar.options.models import OptionEvidence

AT = datetime(2026, 10, 22, 12, tzinfo=UTC)


class Provider:
    def __init__(self, expiries=None, rows=None):
        self.inventory = expiries if expiries is not None else ["2028-10-22"]
        self.rows = (
            rows if rows is not None else [{"strike": 100, "openInterest": 100, "volume": 0}]
        )
        self.inventory_calls = 0
        self.chain_calls = []

    def expirations(self, symbol):
        self.inventory_calls += 1
        if isinstance(self.inventory, Exception):
            raise self.inventory
        return self.inventory

    def calls(self, symbol, expiry):
        self.chain_calls.append(expiry)
        return self.rows[expiry] if isinstance(self.rows, dict) else self.rows


@pytest.fixture
def factory():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    return sessionmaker(engine)


def test_offline_empty_constructor_and_status(factory, tmp_path):
    service = LongDatedEligibilityService(factory, artifact_root=tmp_path / "not-created")
    assert service.provider is None
    assert service.status(1, asof=AT)["status"] == "UNKNOWN"
    assert not (tmp_path / "not-created").exists()
    with factory() as session:
        assert session.scalar(select(func.count()).select_from(OptionEvidence)) == 0


@pytest.mark.parametrize("days,expected", [(365, "FAIL"), (366, "PASS")])
def test_strict_days(factory, days, expected):
    provider = Provider([(AT.date() + timedelta(days=days)).isoformat()])
    service = LongDatedEligibilityService(factory, provider=provider)
    result = service.refresh(1, "TEST", spot=100, now=AT)
    assert result["status"] == expected
    assert len(provider.chain_calls) == (expected == "PASS")
    if expected == "PASS":
        assert not result["preferred_two_year"]


@pytest.mark.parametrize("inventory", [[], RuntimeError("rate limited"), ["bad-date"]])
def test_empty_or_error_unknown(factory, inventory):
    service = LongDatedEligibilityService(factory, provider=Provider(inventory))
    assert service.refresh(1, "TEST", spot=100, now=AT)["status"] == "UNKNOWN"


@pytest.mark.parametrize(
    "oi,expected",
    [(None, "UNKNOWN"), (0, "FAIL"), (99, "FAIL"), (100, "PASS"), (float("nan"), "UNKNOWN")],
)
def test_individual_oi_missing_not_zero(factory, oi, expected):
    provider = Provider(rows=[{"strike": 100, "openInterest": oi, "volume": 0}])
    result = LongDatedEligibilityService(factory, provider=provider).refresh(
        1, "TEST", spot=100, now=AT
    )
    assert result["status"] == expected


@pytest.mark.parametrize("volume,warning", [(None, "VOLUME_UNKNOWN"), (0, "ZERO_DAILY_VOLUME")])
def test_volume_soft_and_two_calendar_years(factory, volume, warning):
    provider = Provider(rows=[{"strike": 100, "openInterest": 100, "volume": volume}])
    result = LongDatedEligibilityService(factory, provider=provider).refresh(
        1, "TEST", spot=100, now=AT
    )
    assert result["status"] == "PASS"
    assert result["preferred_two_year"]
    assert warning in result["warnings"]
    assert result["qualifying_contract"]["volume"] == volume


def test_farthest_thin_then_next_pass_and_truncation(factory):
    expiries = ["2030-01-01", "2029-01-01", "2028-01-01", "2027-11-01", "2027-10-24"]
    rows = {e: [{"strike": 100, "openInterest": 0}] for e in expiries}
    rows[expiries[1]] = [{"strike": 100, "openInterest": 100}]
    provider = Provider(expiries, rows)
    service = LongDatedEligibilityService(factory, provider=provider)
    assert service.refresh(1, "TEST", spot=100, now=AT)["farthest_qualifying_expiry"] == expiries[1]
    assert provider.chain_calls == expiries[:2]
    rows[expiries[1]][0]["openInterest"] = 0
    assert service.refresh(2, "TEST", spot=100, now=AT)["status"] == "UNKNOWN"
    assert len(provider.chain_calls) == 6


def test_ttl_inventory_reuse_restart_causality_and_policy(factory):
    provider = Provider()
    service = LongDatedEligibilityService(factory, provider=provider)
    first = service.refresh(1, "TEST", spot=100, now=AT)
    assert service.status(1, asof=AT - timedelta(seconds=1))["status"] == "UNKNOWN"
    service.refresh(1, "TEST", spot=100, now=AT + timedelta(hours=23))
    assert len(provider.chain_calls) == 1
    assert service.status(1, asof=AT + timedelta(days=1))["status"] == "UNKNOWN"
    service.refresh(1, "TEST", spot=100, now=AT + timedelta(days=1))
    assert len(provider.chain_calls) == 2
    assert provider.inventory_calls == 1
    replay = LongDatedEligibilityService(factory)
    assert replay.status(1, asof=AT)["evidence_id"] == first["evidence_id"]
    changed = LongDatedEligibilityService(factory, policy=LongDatedPolicy(min_open_interest=101))
    assert changed.status(1, asof=AT)["reasons"] == ["POLICY_CHANGED"]
    service.refresh(1, "TEST", spot=100, now=AT + timedelta(days=7))
    assert provider.inventory_calls == 2


def test_unknown_retry_and_date_aging(factory):
    provider = Provider([])
    service = LongDatedEligibilityService(factory, provider=provider)
    service.refresh(1, "TEST", spot=100, now=AT)
    service.refresh(1, "TEST", spot=100, now=AT + timedelta(minutes=14))
    assert provider.inventory_calls == 1
    service.refresh(1, "TEST", spot=100, now=AT + timedelta(minutes=15))
    assert provider.inventory_calls == 2
    provider.inventory = [(AT.date() + timedelta(days=366)).isoformat()]
    service.refresh(2, "TEST", spot=100, now=AT)
    # Expiry ages out of the policy before the chain TTL expires.
    assert service.status(2, asof=AT + timedelta(hours=17))["status"] == "FAIL"


@pytest.mark.parametrize("spot", [None, 0, float("nan"), float("inf"), -1])
def test_missing_invalid_spot_unknown(factory, spot):
    service = LongDatedEligibilityService(factory, provider=Provider())
    assert service.refresh(1, "TEST", spot=spot, now=AT)["status"] == "UNKNOWN"


def test_per_contract_not_aggregate_and_malformed(factory):
    service = LongDatedEligibilityService(
        factory,
        provider=Provider(
            rows=[{"strike": 100, "openInterest": 60}, {"strike": 101, "openInterest": 60}]
        ),
    )
    assert service.refresh(1, "TEST", spot=100, now=AT)["status"] == "FAIL"
    service.provider.rows = [None, {"strike": None, "openInterest": 100}]
    assert service.refresh(1, "TEST", spot=100, now=AT, force=True)["status"] == "UNKNOWN"


def test_policy_validation():
    with pytest.raises(ValueError):
        LongDatedPolicy(min_strike_ratio=2)
    with pytest.raises(ValueError):
        LongDatedPolicy(min_open_interest=0)
    assert LongDatedPolicy().fingerprint == LongDatedPolicy().fingerprint


def test_yahoo_cache_set_before_ticker(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace

    from traderadar.options.long_dated.provider import YahooLongDatedProvider

    events = []
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(
            set_tz_cache_location=lambda path: events.append(("cache", path)),
            Ticker=lambda symbol: events.append(("ticker", symbol)) or SimpleNamespace(options=[]),
        ),
    )
    monkeypatch.chdir(tmp_path)
    provider = YahooLongDatedProvider(tmp_path / "cache")
    assert provider.expirations("TEST") == []
    assert events == [("cache", str(tmp_path / "cache")), ("ticker", "TEST")]


def test_cached_underlying_and_read_time_strike_relevance(factory):
    from traderadar.db.models import DailyPrice, Security

    def insert_price(price, at):
        with factory() as session:
            session.add(
                DailyPrice(
                    security_id=1,
                    date=at.date(),
                    provider="test",
                    open=price,
                    high=price,
                    low=price,
                    close=price,
                    volume=100,
                    fetched_at=at.isoformat(),
                )
            )
            session.commit()

    with factory() as session:
        session.add(Security(id=1, symbol="TEST"))
        session.commit()
    insert_price(100, AT - timedelta(days=1))
    service = LongDatedEligibilityService(factory, provider=Provider())
    assert service.refresh(1, "TEST", now=AT)["status"] == "PASS"
    insert_price(300, AT + timedelta(hours=1))
    assert service.status(1, asof=AT)["status"] == "PASS"
    assert service.status(1, asof=AT + timedelta(hours=2))["status"] == "FAIL"


@pytest.mark.parametrize("rows", [[], [{"strike": 100, "openInterest": None}]])
def test_incomplete_chain_retry_fetches_after_fifteen_minutes(factory, rows):
    provider = Provider(rows=rows)
    service = LongDatedEligibilityService(factory, provider=provider)
    assert service.refresh(1, "TEST", spot=100, now=AT)["status"] == "UNKNOWN"
    provider.rows = [{"strike": 100, "openInterest": 100}]
    assert (
        service.refresh(1, "TEST", spot=100, now=AT + timedelta(minutes=14))["status"] == "UNKNOWN"
    )
    assert len(provider.chain_calls) == 1
    assert service.refresh(1, "TEST", spot=100, now=AT + timedelta(minutes=15))["status"] == "PASS"
    assert len(provider.chain_calls) == 2


def test_new_york_calendar_midnight(factory):
    # UTC has crossed into October 23; New York is still October 22.
    at = datetime(2026, 10, 23, 1, tzinfo=UTC)
    provider = Provider(["2027-10-23"])
    service = LongDatedEligibilityService(factory, provider=provider)
    result = service.refresh(1, "TEST", spot=100, now=at)
    assert result["status"] == "PASS"
    assert result["checked_at"] == "2026-10-22T21:00:00-04:00"
    assert service.status(1, asof=datetime(2026, 10, 23, 4, tzinfo=UTC))["status"] == "FAIL"


def test_provider_rejects_non_project_cache_before_import(tmp_path):
    from traderadar.options.long_dated.provider import YahooLongDatedProvider

    with pytest.raises(ValueError, match="project-local"):
        YahooLongDatedProvider(tmp_path / "Library" / "Caches")


def test_refresh_completion_controls_causal_availability(factory):
    times = [AT]

    class AdvancingProvider(Provider):
        def expirations(self, symbol):
            times[0] += timedelta(seconds=2)
            return super().expirations(symbol)

        def calls(self, symbol, expiry):
            times[0] += timedelta(seconds=3)
            return super().calls(symbol, expiry)

    service = LongDatedEligibilityService(
        factory, provider=AdvancingProvider(), clock=lambda: times[0]
    )
    result = service.refresh(1, "TEST", spot=100)
    assert datetime.fromisoformat(result["checked_at"]) == AT + timedelta(seconds=5)
    assert datetime.fromisoformat(result["inventory_fetched_at"]) == AT + timedelta(seconds=2)
    assert service.status(1, asof=AT + timedelta(seconds=4))["status"] == "UNKNOWN"
    assert service.status(1, asof=AT + timedelta(seconds=5))["status"] == "PASS"


def test_yahoo_reuses_only_current_symbol_ticker_and_normalizes_alias(monkeypatch, tmp_path):
    import sys
    from types import SimpleNamespace

    from traderadar.options.long_dated.provider import YahooLongDatedProvider

    events = []

    def ticker(symbol):
        events.append(("ticker", symbol))
        calls = SimpleNamespace(to_dict=lambda orientation: [{"strike": 100}])
        return SimpleNamespace(
            options=["2028-10-22"], option_chain=lambda expiry: SimpleNamespace(calls=calls)
        )

    monkeypatch.chdir(tmp_path)
    monkeypatch.setitem(
        sys.modules,
        "yfinance",
        SimpleNamespace(
            set_tz_cache_location=lambda path: events.append(("cache", path)), Ticker=ticker
        ),
    )
    provider = YahooLongDatedProvider(tmp_path / "cache")
    assert provider.expirations("BRK.B") == ["2028-10-22"]
    assert provider.calls("BRK-B", "2028-10-22") == [{"strike": 100}]
    assert provider.calls("BRK.B", "2028-10-22") == [{"strike": 100}]
    assert events == [("cache", str(tmp_path / "cache")), ("ticker", "BRK-B")]
    provider.expirations("AAPL")
    provider.expirations("BRK.B")
    assert [event[1] for event in events if event[0] == "ticker"] == ["BRK-B", "AAPL", "BRK-B"]
    assert len(events) == 6
    provider.expirations("BRK.B")
    assert events[-2:] == [("cache", str(tmp_path / "cache")), ("ticker", "BRK-B")]
    provider.calls("BRK.B", "2028-10-22")
    assert len(events) == 8
