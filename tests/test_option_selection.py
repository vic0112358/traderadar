"""Deterministic causal selectors, without network fixtures."""

from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine
from sqlalchemy.orm import Session

from traderadar.db.models import Base, Security
from traderadar.options.contracts import NY, OptionAnalytics, OptionContract, OptionQuote
from traderadar.options.models import OptionContractRecord, OptionImportBatch, OptionQuoteRecord
from traderadar.options.repository import OptionsRepository
from traderadar.options.selection import rank_long_calls, rank_pcs

AT = datetime(2024, 2, 29, 10, tzinfo=NY)


@pytest.fixture
def session():
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as s:
        s.add(Security(id=1, symbol="TEST"))
        s.add(OptionImportBatch(id="b", payload_hash="h", payload_json={}))
        s.flush()
        yield s


def add(
    s,
    identity,
    expiry="2026-02-28",
    *,
    right="CALL",
    strike="100",
    delta=0.65,
    bid="9.9",
    ask="10.1",
    age=0,
    size=10,
    analytic_delay=0,
):
    c = OptionContract(
        id=identity,
        created_at=AT,
        security_id=1,
        provider_contract_id=identity,
        right=right,
        expiration=expiry,
        strike=strike,
        multiplier="100",
        exercise_style="AMERICAN",
        settlement="PHYSICAL",
        deliverable_id="100-shares",
        adjustment_version="1",
        standard_deliverable=True,
        valid_from=AT - timedelta(days=1),
    )
    stamp = AT - timedelta(seconds=age)
    q = OptionQuote(
        id="q-" + identity,
        created_at=stamp,
        contract_id=identity,
        batch_id="b",
        source_as_of=stamp,
        fetched_at=stamp,
        known_at=stamp,
        bid=bid,
        ask=ask,
        bid_size=size,
        ask_size=size,
        market_session="OPEN",
        feed_delay_seconds=0,
        underlying_asof=stamp,
    )
    s.add(OptionContractRecord(id=c.id, security_id=1, payload_json=c.model_dump(mode="json")))
    s.add(
        OptionQuoteRecord(
            id=q.id,
            contract_id=c.id,
            batch_id="b",
            known_at=stamp.isoformat(),
            payload_json=q.model_dump(mode="json"),
        )
    )
    if delta is not None:
        OptionsRepository(s).append(
            "analytics",
            OptionAnalytics(
                id="a-" + identity,
                created_at=AT + timedelta(seconds=analytic_delay),
                quote_id=q.id,
                delta=delta,
                greeks_source="PROVIDER",
                model_version="vendor-v1",
            ),
            q.id,
        )
    s.flush()


def test_farthest_viable_leap_anniversary_and_partial_inventory(session):
    add(session, "near", "2025-12-19")
    add(session, "far", "2026-02-28")
    add(session, "illiquid", "2027-01-15", size=0)
    result = rank_long_calls(session, 1, AT)
    assert result["two_year_anniversary"] == "2026-02-28"
    assert result["ranked"][0]["contract_id"] == "far"
    assert result["two_year_viable"]
    assert result["coverage"]["enumeration_complete"] is False
    assert "INSUFFICIENT_SIZE" in result["rejected"][0]["reason_codes"]
    assert result["ranked"][0]["score"] < 100


def test_missing_later_known_stale_and_tactical(session):
    add(session, "missing", delta=None)
    add(session, "future", analytic_delay=1)
    add(session, "stale", age=61)
    add(session, "tactical", "2024-05-01", delta=0.40)
    result = rank_long_calls(session, 1, AT, profile="TACTICAL")
    assert [x["contract_id"] for x in result["ranked"]] == ["tactical"]
    assert len(result["rejected"]) == 3
    with pytest.raises(ValueError, match="aware"):
        rank_long_calls(session, 1, AT.replace(tzinfo=None))


def test_pcs_conservative_decimal_risk_and_synchrony(session):
    add(
        session, "short", "2024-04-01", right="PUT", strike="100", delta=-0.20, bid="2.0", ask="2.2"
    )
    add(session, "long", "2024-04-01", right="PUT", strike="95", delta=-0.10, bid=".9", ask="1.0")
    add(
        session,
        "skew",
        "2024-04-01",
        right="PUT",
        strike="90",
        delta=-0.05,
        bid=".5",
        ask=".6",
        age=31,
    )
    result = rank_pcs(session, 1, AT)
    row = result["ranked"][0]
    assert row["max_profit"] == "100.0"
    assert row["max_loss"] == "400.0"
    assert row["breakeven"] == "99.0"
    assert row["fees"] == "0" and row["quantity"] == 1
    assert any("ASYNCHRONOUS_LEGS" in x["reason_codes"] for x in result["rejected"])
    assert result == rank_pcs(session, 1, AT)


def test_unsupported_analytics_and_bounded_enumeration(session, monkeypatch):
    import traderadar.options.selection as selection
    from traderadar.options.models import OptionEvidence

    add(session, "units")
    row = session.get(OptionEvidence, "a-units")
    row.payload_json = dict(row.payload_json, theta_unit="unknown")
    session.flush()
    assert not rank_long_calls(session, 1, AT)["ranked"]
    add(session, "other")
    monkeypatch.setattr(selection, "MAX_CONTRACTS", 1)
    with pytest.raises(ValueError, match="bounded"):
        rank_long_calls(session, 1, AT)


def test_chain_coverage_causal_inventory(session):
    from traderadar.options.models import OptionEvidence

    add(session, "call")
    session.add(
        OptionEvidence(
            id="coverage",
            kind="chain_coverage",
            reference_id="1",
            payload_json=dict(
                id="coverage",
                security_id=1,
                source_as_of=AT.isoformat(),
                known_at=AT.isoformat(),
                created_at=AT.isoformat(),
                enumeration_complete=True,
                expirations=["2026-02-28"],
                slices=[],
            ),
        )
    )
    session.flush()
    assert rank_long_calls(session, 1, AT)["coverage"]["enumeration_complete"] is True
    row = session.get(OptionEvidence, "coverage")
    row.payload_json = dict(row.payload_json, known_at=(AT + timedelta(seconds=1)).isoformat())
    session.flush()
    assert rank_long_calls(session, 1, AT)["coverage"]["enumeration_complete"] is False


def test_stale_coverage_and_two_year_fallback(session):
    from traderadar.options.models import OptionEvidence

    add(session, "shorter", "2025-12-01", delta=0.40)
    old = AT - timedelta(days=365)
    session.add(
        OptionEvidence(
            id="stale-coverage",
            kind="chain_coverage",
            reference_id="1",
            payload_json=dict(
                id="stale-coverage",
                security_id=1,
                source_as_of=old.isoformat(),
                known_at=old.isoformat(),
                created_at=old.isoformat(),
                enumeration_complete=True,
                expirations=["2025-12-01"],
                slices=[
                    dict(
                        expiration="2025-12-01",
                        right="CALL",
                        complete=True,
                        contract_ids=["shorter"],
                    )
                ],
            ),
        )
    )
    session.flush()
    result = rank_long_calls(session, 1, AT)
    assert result["reason_codes"] == ["LESS_THAN_TWO_YEARS"]
    assert result["preferences"]["delta_band_is_hard_gate"] is False
    assert result["ranked"][0]["contract_id"] == "shorter"
    assert result["coverage"]["status"] == "PARTIAL_OBSERVED"
    assert "STALE_CHAIN_COVERAGE" in result["coverage"]["diagnostics"]
    assert not result["coverage"]["enumeration_complete"]


def test_coverage_order_uses_instants_and_slice_completeness(session):
    from traderadar.options.models import OptionEvidence

    add(session, "call")
    # Lexical order would incorrectly pick the older 14:59 UTC observation.
    for identity, stamp, complete in [
        ("older", "2024-02-29T14:59:50+00:00", True),
        ("newer", AT.isoformat(), False),
    ]:
        session.add(
            OptionEvidence(
                id=identity,
                kind="chain_coverage",
                reference_id="1",
                payload_json=dict(
                    id=identity,
                    security_id=1,
                    source_as_of=stamp,
                    known_at=stamp,
                    created_at=stamp,
                    enumeration_complete=True,
                    expirations=["2026-02-28"],
                    slices=[
                        dict(
                            expiration="2026-02-28",
                            right="CALL",
                            complete=complete,
                            contract_ids=["call"],
                        )
                    ],
                ),
            )
        )
    session.flush()
    coverage = rank_long_calls(session, 1, AT)["coverage"]
    assert coverage["evidence_id"] == "newer"
    assert coverage["enumeration_complete"] is True
    assert coverage["chain_slices_complete"] is False
    assert "INCOMPLETE_CHAIN_SLICES" in coverage["diagnostics"]
