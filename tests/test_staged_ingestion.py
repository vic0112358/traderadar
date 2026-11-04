"""Offline contracts for recent gating, independent readiness, and persisted facts."""

from datetime import timedelta

import pytest
from sqlalchemy import select
from test_ingestion import DAY
from test_ingestion import service as base_service

from traderadar.db.models import EligibilityAssessment, RefreshLog, Security, UniverseMembership
from traderadar.providers.contracts import DailyBar, PriceBatch


@pytest.fixture
def service():
    return base_service.__wrapped__()


def provider(svc, calls, *, price=20, volume=2_000_000, ipo_days=None):
    def fetch(symbols, start, end):
        calls.append((list(symbols), start, end))
        lower = max(start, DAY - timedelta(days=ipo_days)) if ipo_days else start
        return PriceBatch(
            bars={
                symbol: [
                    DailyBar(
                        session_date=day,
                        open=price,
                        high=price + 1,
                        low=price - 1,
                        close=price,
                        volume=volume,
                    )
                    for day in svc.calendar.sessions(lower, DAY)
                ]
                for symbol in symbols
            }
        )

    svc.prices.fetch_daily_bars = fetch


@pytest.mark.parametrize("price,volume", [(10, 2_000_000), (20, 1_000_000)])
def test_failing_security_never_requests_deep(service, price, volume):
    svc, _, _ = service
    calls = []
    provider(svc, calls, price=price, volume=volume)
    svc.sync(["AAA"])
    assert len(calls) == 1
    assert calls[0][1] == DAY - timedelta(days=90)
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert row["basic_eligibility"]["status"] == "FAIL"
    assert not row["history_readiness"]["deep_request_attempted"]


def test_passing_gets_recent_then_deep_and_idempotent_assessments(service):
    svc, sessions, _ = service
    calls = []
    provider(svc, calls)
    svc.sync(["AAA"])
    assert [start for _, start, _ in calls] == [DAY - timedelta(days=90), DAY.replace(year=2024)]
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert row["basic_eligibility"]["status"] == "PASS"
    assert row["history_readiness"]["status"] == "READY"
    svc.sync(["AAA"])
    assert len(calls) == 2
    with sessions() as session:
        assert len(list(session.scalars(select(EligibilityAssessment)))) == 1
        assert [log.stage for log in session.scalars(select(RefreshLog))] == ["recent", "deep"]
    svc.min_price = 25
    svc.sync(["AAA"])
    with sessions() as session:
        assert len(list(session.scalars(select(EligibilityAssessment)))) == 2


@pytest.mark.parametrize("leveraged,expected", [(None, "PASS"), (True, "FAIL")])
def test_etf_unknown_is_warning_confirmed_leverage_fails(service, leveraged, expected):
    svc, sessions, _ = service
    with sessions() as session:
        security = session.scalar(select(Security).where(Security.symbol == "AAA"))
        security.asset_type = "ETF"
        membership = session.scalar(
            select(UniverseMembership).where(UniverseMembership.security_id == security.id)
        )
        membership.leveraged = leveraged
    calls = []
    provider(svc, calls)
    svc.sync(["AAA"])
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert row["basic_eligibility"]["status"] == expected
    assert len(calls) == (2 if expected == "PASS" else 1)
    if leveraged is None:
        assert row["basic_eligibility"]["warnings"] == ["unknown_etf_leverage_inverse"]


def test_ipo_passes_basic_but_deep_success_is_not_readiness(service):
    svc, _, _ = service
    calls = []
    provider(svc, calls, ipo_days=50)
    svc.sync(["AAA"])
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert row["basic_eligibility"]["status"] == "PASS"
    assert row["history_readiness"]["deep_request_successful"]
    assert row["history_readiness"]["status"] == "INCOMPLETE"


def test_promotion_and_manual_override(service):
    svc, _, _ = service
    calls = []
    provider(svc, calls, price=5)
    svc.sync(["AAA"])
    svc.sync(["AAA"], force_deep=True)
    assert calls[-1][1] == DAY.replace(year=2024)
    with pytest.raises(ValueError, match="explicit symbol"):
        svc.sync(force_deep=True)
    provider(svc, calls, price=20)
    svc.sync(["AAA"], reconcile=True)
    assert svc.cache_status(["AAA"])["symbols"][0]["basic_eligibility"]["status"] == "PASS"


def test_missing_recent_observations_remain_unknown_with_bounded_extension(service):
    svc, _, _ = service
    calls = []
    provider(svc, calls, ipo_days=10)
    svc.sync(["AAA"])
    assert [start for _, start, _ in calls] == [DAY - timedelta(days=90), DAY - timedelta(days=180)]
    row = svc.cache_status(["AAA"])["symbols"][0]
    assert row["basic_eligibility"]["status"] == "UNKNOWN"
    assert not row["history_readiness"]["deep_request_attempted"]


def test_fresh_legacy_deep_data_reused_without_recent_download(service):
    from test_ingestion import NOW

    from traderadar.db import repository as store

    svc, sessions, _ = service
    calls = []
    provider(svc, calls)
    batch = svc.prices.fetch_daily_bars(["AAA"], DAY.replace(year=2024), DAY + timedelta(days=1))
    with sessions() as session:
        security = session.scalar(select(Security).where(Security.symbol == "AAA"))
        store.upsert_bars(session, security.id, batch.bars["AAA"], svc.provider, NOW)
        store.log_refresh(
            session,
            security.id,
            svc.provider,
            "success",
            NOW,
            requested_start=DAY.replace(year=2024),
        )
    calls.clear()
    assert svc.sync(["AAA"])["skipped"] == ["AAA"]
    assert not calls


def test_manual_deep_recovers_failed_recent_download(service):
    svc, _, _ = service
    calls = []
    provider(svc, calls)
    normal = svc.prices.fetch_daily_bars

    def fetch(symbols, start, end):
        if start > DAY.replace(year=2024):
            return PriceBatch(errors={"AAA": "recent outage"})
        return normal(symbols, start, end)

    svc.prices.fetch_daily_bars = fetch
    result = svc.sync(["AAA"], force_deep=True)
    assert result["failed"] == {}
    assert any(item["stage"] == "deep" for item in result["synced"])
