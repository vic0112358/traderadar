"""Offline long-horizon marks preserve gaps and causal analytics across restarts."""

from datetime import datetime, timedelta
from decimal import Decimal

from sqlalchemy.orm import Session
from test_options_offline import AT, contract, quote, strategy_observation

from traderadar.db.database import create_db_engine, upgrade_database
from traderadar.db.models import Security
from traderadar.options.contracts import NY, ContractAssessment, Leg, OptionAnalytics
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


def test_multi_year_daily_coverage_causal_analytics_and_restart(tmp_path):
    db = tmp_path / "long.sqlite"
    upgrade_database(db)
    engine = create_db_engine(db)
    expiry = datetime(2028, 11, 17, 16, tzinfo=NY)
    entry = AT + timedelta(days=3)
    close = entry.replace(hour=16)
    with Session(engine) as session:
        session.add(Security(id=1, symbol="TEST"))
        session.flush()
        c = contract(expiration=expiry.date())
        session.add(
            OptionContractRecord(id=c.id, security_id=1, payload_json=c.model_dump(mode="json"))
        )
        session.add(OptionImportBatch(id="b", payload_hash="fixture", payload_json={}))
        session.flush()
        observation = strategy_observation(session)
        repo = OptionsRepository(session)
        repo.append(
            "assessment",
            ContractAssessment(
                id="a",
                candidate_observation_id=str(observation.id),
                thesis_id=f"strategy-observation:{observation.id}",
                leg_ids=(Leg(contract_id="c", signed_quantity=1),),
                quote_ids=(),
                assessed_at=AT,
                liquidity_status="READY",
                economics_status="SENSITIVITY_ONLY",
            ),
        )
        service = PaperService(session, calendar=Calendar())
        rec = service.recommend("a", AT, target=Decimal(105), invalidation=Decimal(95))
        for at, identity, spot in [
            (entry, "entry", "100"),
            (close, "close", "100"),
            (expiry, "expiry", "120"),
        ]:
            q = quote(
                id=identity,
                source_as_of=at,
                fetched_at=at,
                known_at=at,
                underlying_asof=at,
                underlying_price=spot,
            )
            session.add(
                OptionQuoteRecord(
                    id=q.id,
                    contract_id="c",
                    batch_id="b",
                    known_at=at.isoformat(),
                    payload_json=q.model_dump(mode="json"),
                )
            )
        session.flush()
        for identity, created, delta in [
            ("known", close, 0.65),
            ("future", close + timedelta(days=10), 0.99),
        ]:
            repo.append(
                "analytics",
                OptionAnalytics(
                    id=identity,
                    quote_id="close",
                    created_at=created,
                    greeks_source="PROVIDER",
                    model_version="fixture",
                    iv=0.3,
                    delta=delta,
                    theta=-0.01,
                    vega=0.1,
                ),
            )
        service.mark(close)
        mark = service._rows("mark", rec["id"])[0]
        assert mark["analytics"]["id"] == "known"
        assert mark["analytics"]["units"]["vega"] == "currency/share/volatility-percentage-point"
        assert not service.outcomes(rec["id"])  # No invented OHLC barrier crossing.
        session.commit()
        recid = rec["id"]
    with Session(engine) as session:
        service = PaperService(session, calendar=Calendar())
        service.mark(expiry)
        marks = service._rows("mark", recid)
        assert len(marks) == len(Calendar().sessions(entry.date(), expiry.date())) > 500
        missing = [m for m in marks if m["price"] is None]
        assert len(missing) > 500
        assert all(m["analytics_status"] == "UNKNOWN" and m["analytics"] is None for m in missing)
        assert marks[0]["analytics"]["id"] == "known"
        outcomes = service.outcomes(recid)
        assert {o["track"] for o in outcomes} == {"RECOMMENDED_EXIT", "HOLD_TO_EXPIRY"}
        assert all(o["exit_reason"] == "EXPIRY" for o in outcomes)
        before = (
            len(service._rows("mark")),
            len(service._rows("outcome")),
            len(service._rows("state")),
        )
        service.mark(expiry)
        assert before == (
            len(service._rows("mark")),
            len(service._rows("outcome")),
            len(service._rows("state")),
        )

        service.mark(expiry + timedelta(days=1))
        assert len(service.outcomes(recid)) == 2
        assert len(service._rows("mark", recid)) == len(marks)
