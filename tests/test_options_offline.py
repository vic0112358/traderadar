"""Boundary and independent reference checks for offline options economics."""

import json
from datetime import datetime, timedelta
from decimal import Decimal as D

import pytest
from sqlalchemy.orm import Session

from traderadar.options.contracts import NY, OptionContract, OptionQuote
from traderadar.options.greeks import convert_provider_greeks, iv_percentile
from traderadar.options.imports import checksum, import_file
from traderadar.options.liquidity import assess_liquidity
from traderadar.options.pricing import PricingInputs, price
from traderadar.options.scenarios import scenario_table

AT = datetime(2026, 10, 16, 10, tzinfo=NY)


def contract(**kw):
    return OptionContract(
        **(
            dict(
                id="c",
                security_id=1,
                provider_contract_id="vendor-c",
                right="CALL",
                expiration="2027-10-16",
                strike="100",
                multiplier="100",
                exercise_style="AMERICAN",
                settlement="PHYSICAL",
                deliverable_id="100-shares",
                adjustment_version="STANDARD",
                standard_deliverable=True,
                valid_from=AT - timedelta(days=100),
            )
            | kw
        )
    )


def quote(**kw):
    return OptionQuote(
        **(
            dict(
                id="q",
                contract_id="c",
                batch_id="b",
                source_as_of=AT,
                fetched_at=AT,
                known_at=AT,
                bid="9.9",
                ask="10.1",
                bid_size=10,
                ask_size=10,
                underlying_price="100",
                underlying_asof=AT,
                market_session="OPEN",
                feed_delay_seconds=0,
            )
            | kw
        )
    )


def test_quote_and_liquidity_boundaries():
    assert assess_liquidity(quote(), AT).entry_ready
    assert "STALE" in assess_liquidity(quote(), AT + timedelta(seconds=61)).reasons
    assert "CLOSED_SESSION_SNAPSHOT" in assess_liquidity(quote(market_session="CLOSED"), AT).reasons
    assert "SIZE_UNKNOWN" in assess_liquidity(quote(ask_size=None), AT).reasons
    assert not assess_liquidity(quote(bid="0", ask="0"), AT).entry_ready
    with pytest.raises(ValueError):
        quote(bid="11")
    with pytest.raises(ValueError):
        quote(known_at=AT.replace(tzinfo=None))


def test_american_reference_units_and_unknowns():
    # Black-Scholes zero-dividend European call benchmark S=K=100,r=.05,sigma=.2,T=1:10.45058.
    inputs = PricingInputs(rate=0.05, dividend_yield=0, dividend_schedule_known=True, steps=800)
    assert abs(price(contract(), D(100), 1, 0.2, inputs) - D("10.45058")) < D(".004")
    assert price(contract(), D(100), 1, 0.2, PricingInputs()) is None
    assert (
        price(
            contract(),
            D(100),
            1,
            0.2,
            PricingInputs(
                rate=0.05,
                dividend_yield=0,
                dividend_schedule_known=True,
                discrete_cash_dividends=True,
            ),
        )
        is None
    )
    assert price(contract(standard_deliverable=False), D(110), 0, 0.2, inputs) is None
    assert price(contract(), D(110), 0, None, inputs) == 10
    put = contract(right="PUT")
    assert price(put, D(50), 1, 0.2, inputs) >= 50  # American exercise lower bound.
    assert (
        convert_provider_greeks(-365, 100, theta_per_year=True, vega_per_unit_fraction=True)[
            "theta"
        ]
        == -1
    )
    assert iv_percentile(0.2, [], comparable_definition="ATM30") is None


def test_scenarios_cost_once_and_expiry_separate():
    class Calendar:
        def sessions(self, start, end):
            return [AT.date() + timedelta(days=i) for i in range(1, 60)]

    c = contract(expiration="2026-11-16")
    rows = scenario_table(
        "a",
        c,
        quote(),
        AT,
        [D(110)],
        0.2,
        PricingInputs(rate=0, dividend_yield=0, dividend_schedule_known=True),
        calendar=Calendar(),
    )
    expiry = [r for r in rows if r.horizon == "EXPIRY"][0]
    assert expiry.execution_cost == D("10")
    assert expiry.net_pnl == D("-10")
    assert all(r.probability is None for r in rows)
    assert next(r for r in rows if r.horizon == "SESSION_10").net_pnl != expiry.net_pnl


def test_import_idempotence_and_atomic_rejection(tmp_path):
    from traderadar.db.database import create_db_engine, upgrade_database
    from traderadar.db.models import Security
    from traderadar.options.models import OptionQuoteRecord

    db = tmp_path / "db.sqlite"
    upgrade_database(db)
    engine = create_db_engine(db)
    with Session(engine) as s:
        # Security has defaults but symbol/name are required; construct from table defaults.
        security = Security(id=1, symbol="TEST")
        s.add(security)
        s.commit()
        records = [
            dict(contract=contract().model_dump(mode="json"), quote=quote().model_dump(mode="json"))
        ]
        env = dict(
            schema_version="1",
            batch_id="b",
            request_id=None,
            producer="fixture",
            produced_at=AT.isoformat(),
            coverage_start=AT.isoformat(),
            coverage_end=AT.isoformat(),
            records=records,
            checksum=checksum(records),
        )
        path = tmp_path / "batch.json"
        path.write_text(json.dumps(env))
        result = import_file(s, path, tmp_path / "imports")
        assert result["accepted"] == 1
        s.commit()
        assert import_file(s, path, tmp_path / "imports")["status"] == "NO_OP"
        env["producer"] = "different"
        path.write_text(json.dumps(env))
        with pytest.raises(ValueError, match="BATCH_HASH_CONFLICT"):
            import_file(s, path, tmp_path / "imports")
        assert s.get(OptionQuoteRecord, "q") is not None


def test_paper_next_session_replay_and_independent_expiry(tmp_path):
    from traderadar.db.database import create_db_engine, upgrade_database
    from traderadar.db.models import Security
    from traderadar.options.contracts import ContractAssessment, Leg
    from traderadar.options.models import OptionContractRecord, OptionImportBatch, OptionQuoteRecord
    from traderadar.options.repository import OptionsRepository
    from traderadar.paper.service import PaperService

    class Calendar:
        def sessions(self, start, end):
            return [
                start + timedelta(days=i)
                for i in range((end - start).days + 1)
                if (start + timedelta(days=i)).weekday() < 5
            ]

    db = tmp_path / "paper.sqlite"
    upgrade_database(db)
    with Session(create_db_engine(db)) as s:
        s.add(Security(id=1, symbol="TEST"))
        s.flush()
        c = contract(expiration="2026-10-20")
        s.add(OptionContractRecord(id="c", security_id=1, payload_json=c.model_dump(mode="json")))
        s.add(OptionImportBatch(id="b", payload_hash="fixture", payload_json={}))
        s.flush()
        observation = strategy_observation(s)
        a = ContractAssessment(
            id="a",
            candidate_observation_id=str(observation.id),
            thesis_id=f"strategy-observation:{observation.id}",
            leg_ids=(Leg(contract_id="c", signed_quantity=1),),
            quote_ids=("q",),
            assessed_at=AT,
            liquidity_status="READY",
            economics_status="SENSITIVITY_ONLY",
        )
        OptionsRepository(s).append("assessment", a)
        service = PaperService(s, calendar=Calendar())
        r = service.recommend("a", AT, target=D(105))
        same = service.recommend("a", AT, target=D(105))
        assert r["id"] == same["id"]
        monday = AT + timedelta(days=3)
        times = [
            (AT, "same", "100"),
            (monday, "entry", "100"),
            (monday + timedelta(minutes=1), "target", "110"),
            (monday + timedelta(minutes=2), "exit", "110"),
            (datetime(2026, 10, 20, 16, tzinfo=NY), "settlement", "120"),
        ]
        for at, identity, spot in times:
            q = quote(
                id=identity,
                source_as_of=at,
                fetched_at=at,
                known_at=at,
                underlying_asof=at,
                underlying_price=spot,
            )
            s.add(
                OptionQuoteRecord(
                    id=q.id,
                    contract_id="c",
                    batch_id="b",
                    known_at=at.isoformat(),
                    payload_json=q.model_dump(mode="json"),
                )
            )
        s.flush()
        service.mark(monday + timedelta(minutes=2))
        assert service._rows("fill", r["id"])[0]["observation_ids"] == ["entry"]
        assert service.outcomes(r["id"])[0]["track"] == "RECOMMENDED_EXIT"
        service.mark(datetime(2026, 10, 20, 16, tzinfo=NY))
        assert {o["track"] for o in service.outcomes(r["id"])} == {
            "RECOMMENDED_EXIT",
            "HOLD_TO_EXPIRY",
        }
        service.mark(datetime(2026, 10, 20, 16, tzinfo=NY))
        assert len(service._rows("fill", r["id"])) == 1
        assert len(service.outcomes(r["id"])) == 2


def test_pcs_credit_cost_bounds_and_pairing():
    from traderadar.options.scenarios import pcs_scenario_table
    from traderadar.options.spreads import pcs_max_loss

    class Calendar:
        def sessions(self, start, end):
            return [start + timedelta(days=i) for i in range(60)]

    short = contract(id="s", right="PUT", strike="100", expiration="2026-11-16")
    long = contract(id="l", right="PUT", strike="95", expiration="2026-11-16")
    sq = quote(contract_id="s", bid="3", ask="3.2")
    lq = quote(id="lq", contract_id="l", bid="1", ask="1.2")
    assert pcs_max_loss(short, long, D("1.8")) == 320
    with pytest.raises(ValueError):
        pcs_max_loss(short, long.model_copy(update={"deliverable_id": "other"}), D("1.8"))
    rows = pcs_scenario_table(
        "a",
        short,
        long,
        sq,
        lq,
        AT,
        [D(110), D(90)],
        0.2,
        0.2,
        PricingInputs(rate=0, dividend_yield=0, dividend_schedule_known=True),
        calendar=Calendar(),
    )
    expiry = [r for r in rows if r.horizon == "EXPIRY"]
    assert expiry[0].net_pnl == D(180)
    assert expiry[-1].net_pnl == D(-320)
    assert all(r.probability is None for r in rows)
    with pytest.raises(ValueError, match="ASYNCHRONOUS"):
        pcs_scenario_table(
            "a",
            short,
            long,
            sq,
            lq.model_copy(update={"source_as_of": AT - timedelta(seconds=31)}),
            AT,
            [D(100)],
            0.2,
            0.2,
            PricingInputs(),
        )


def test_pcs_paper_pair_fill_replay_and_assignment_unknown(tmp_path):
    from traderadar.db.database import create_db_engine, upgrade_database
    from traderadar.db.models import Security
    from traderadar.options.contracts import ContractAssessment, Leg
    from traderadar.options.models import OptionContractRecord, OptionImportBatch, OptionQuoteRecord
    from traderadar.options.repository import OptionsRepository
    from traderadar.paper.service import PaperService

    class Calendar:
        def sessions(self, start, end):
            return [
                start + timedelta(days=i)
                for i in range((end - start).days + 1)
                if (start + timedelta(days=i)).weekday() < 5
            ]

    db = tmp_path / "pcs.sqlite"
    upgrade_database(db)
    with Session(create_db_engine(db)) as s:
        s.add(Security(id=1, symbol="TEST"))
        s.flush()
        for c in (
            contract(id="s", right="PUT", strike="100", expiration="2026-10-20"),
            contract(id="l", right="PUT", strike="95", expiration="2026-10-20"),
        ):
            s.add(
                OptionContractRecord(id=c.id, security_id=1, payload_json=c.model_dump(mode="json"))
            )
        s.add(OptionImportBatch(id="b", payload_hash="fixture", payload_json={}))
        s.flush()
        observation = strategy_observation(s)
        a = ContractAssessment(
            id="a",
            candidate_observation_id=str(observation.id),
            thesis_id=f"strategy-observation:{observation.id}",
            leg_ids=(
                Leg(contract_id="s", signed_quantity=-1),
                Leg(contract_id="l", signed_quantity=1),
            ),
            quote_ids=(),
            assessed_at=AT,
            liquidity_status="READY",
            economics_status="SENSITIVITY_ONLY",
        )
        OptionsRepository(s).append("assessment", a)
        service = PaperService(s, calendar=Calendar(), fee_per_contract=D(".5"))
        rec = service.recommend("a", AT, target=D(105))
        monday = AT + timedelta(days=3)
        for minute in range(3):
            for identity, bid, ask in (("s", "3", "3.2"), ("l", "1", "1.2")):
                at = monday + timedelta(minutes=minute)
                q = quote(
                    id=f"{identity}{minute}",
                    contract_id=identity,
                    bid=bid,
                    ask=ask,
                    source_as_of=at,
                    fetched_at=at,
                    known_at=at,
                    underlying_asof=at,
                    underlying_price="100" if minute == 0 else "110",
                )
                s.add(
                    OptionQuoteRecord(
                        id=q.id,
                        contract_id=identity,
                        batch_id="b",
                        known_at=at.isoformat(),
                        payload_json=q.model_dump(mode="json"),
                    )
                )
        s.flush()
        service.mark(monday + timedelta(minutes=2))
        fills = service._rows("fill", rec["id"])
        assert len(fills) == 2
        assert {f["contract_id"] for f in fills} == {"s", "l"}
        out = service.outcomes(rec["id"])[0]
        assert D(out["gross_pnl"]) == D(-40)
        assert D(out["net_pnl"]) == D(
            -42
        )  # Side prices include spreads; only four half-dollar fees.
        assert D(out["max_risk_basis"]) == D(322)
        service.mark(datetime(2026, 10, 20, 16, tzinfo=NY))
        service.mark(datetime(2026, 10, 20, 16, tzinfo=NY))
        assert len(service._rows("fill", rec["id"])) == 2
        hold = [o for o in service.outcomes(rec["id"]) if o["track"] == "HOLD_TO_EXPIRY"][0]
        assert hold["net_pnl"] is None and hold["completeness"] == "UNASSESSABLE"


def test_iv_solver_uses_model_and_rejects_impossible_price():
    from traderadar.options.greeks import solve_iv

    inputs = PricingInputs(rate=0.05, dividend_yield=0, dividend_schedule_known=True)
    value = price(contract(), D(100), 1, 0.2, inputs)
    solved = solve_iv(contract(), D(100), 1, value, inputs)
    assert solved["status"] == "SOLVED"
    assert abs(solved["iv"] - 0.2) < 0.00001
    assert solve_iv(contract(), D(100), 1, D(1000), inputs)["iv"] is None


def strategy_observation(session):
    from traderadar.strategies.repository import save

    observation, _ = save(
        session,
        security_id=1,
        profile="CORE",
        setup="CORE_EMA20_PULLBACK",
        strategy_version="fixture",
        config_fingerprint="fixture",
        signal_session=AT.date(),
        input_fingerprint="fixture",
        observed_at=AT,
        state="TECHNICAL_CONFIRMATION",
        payload={
            "daily_snapshot": {"price": "100"},
            "assessment": {
                "thesis": {
                    "security_id": 1,
                    "profile": "CORE",
                    "setup": "CORE_EMA20_PULLBACK",
                    "signal_spot": 100,
                    "status": "SCENARIO_READY",
                }
            },
        },
    )
    return observation


def test_assess_requires_verified_thesis_and_persists_input_evidence(tmp_path):
    from traderadar.db.database import create_db_engine, upgrade_database
    from traderadar.db.models import Security
    from traderadar.options.contracts import EventObservation, Leg, OptionAnalytics
    from traderadar.options.models import OptionContractRecord, OptionImportBatch, OptionQuoteRecord
    from traderadar.options.repository import OptionsRepository
    from traderadar.options.service import OptionsService

    db = tmp_path / "assess.sqlite"
    upgrade_database(db)
    with Session(create_db_engine(db)) as s:
        s.add(Security(id=1, symbol="TEST"))
        s.flush()
        observation = strategy_observation(s)
        c = contract()
        q = quote()
        s.add(OptionContractRecord(id=c.id, security_id=1, payload_json=c.model_dump(mode="json")))
        s.add(OptionImportBatch(id="b", payload_hash="fixture", payload_json={}))
        s.flush()
        s.add(
            OptionQuoteRecord(
                id=q.id,
                contract_id="c",
                batch_id="b",
                known_at=AT.isoformat(),
                payload_json=q.model_dump(mode="json"),
            )
        )
        s.flush()
        repo = OptionsRepository(s)
        repo.append(
            "analytics",
            OptionAnalytics(
                quote_id="q", iv=0.2, greeks_source="PROVIDER", model_version="fixture"
            ),
            q.id,
        )
        repo.append(
            "event",
            EventObservation(
                security_id=1,
                event_type="EARNINGS",
                date="2027-12-01",
                session_timing="AFTER_CLOSE",
                confidence="CONFIRMED",
                known_at=AT,
                retrieved_at=AT,
            ),
            "1",
        )
        service = OptionsService(s, tmp_path / "imports")
        bad = service.assess(
            observation.candidate_id,
            AT,
            thesis_id="made-up",
            legs=[Leg(contract_id="c", signed_quantity=1)],
        )
        assert "UNVERIFIED_THESIS_REFERENCE" in bad["missing_inputs"]
        result = service.assess(
            observation.candidate_id,
            AT,
            thesis_id=f"strategy-observation:{observation.id}",
            legs=[Leg(contract_id="c", signed_quantity=1)],
            pricing_inputs=PricingInputs(rate=0.05, dividend_yield=0, dividend_schedule_known=True),
        )
        assert result["missing_inputs"] == []
        assert result["economics_status"] == "SENSITIVITY_ONLY"
        provenance = repo.records("pricing_inputs", result["id"])[0]
        assert all(
            r["pricing_inputs_id"] == provenance["id"] for r in service.scenarios(result["id"])
        )
        assert repo.records("frozen_thesis", f"strategy-observation:{observation.id}")[0][
            "snapshot_hash"
        ]
