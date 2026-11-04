"""Offline bridge correlation, coverage and atomicity boundaries."""

import json
from datetime import datetime, timedelta

import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from traderadar.db.models import Base, Security
from traderadar.options.bridge import create_request, import_response, status
from traderadar.options.contracts import NY
from traderadar.options.imports import checksum
from traderadar.options.models import OptionEvidence, OptionImportBatch

AT = datetime(2026, 10, 16, 10, tzinfo=NY)


@pytest.fixture
def bridge(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        session.add(Security(id=1, symbol="SPY"))
        session.commit()
        root = tmp_path / ".traderadar" / "bridge"
        request = create_request(session, root, security_ids=[1], now=AT)
        yield session, root, request


def response(root, request, **updates):
    value = dict(
        schema_version="1",
        request_id=request["id"],
        envelope=dict(
            schema_version="1",
            batch_id="batch",
            request_id=request["id"],
            producer="offline fixture",
            produced_at=AT.isoformat(),
            coverage_start=AT.isoformat(),
            coverage_end=AT.isoformat(),
            records=[],
            checksum=checksum([]),
        ),
        coverage=[
            dict(
                security_id=1,
                source_as_of=AT.isoformat(),
                known_at=AT.isoformat(),
                created_at=AT.isoformat(),
                expirations=["2028-12-15"],
                enumeration_complete=False,
                slices=[],
            )
        ],
    )
    value.update(updates)
    path = root / "incoming.json"
    path.write_text(json.dumps(value))
    return path


def test_request_and_response_replay_and_partial_coverage(bridge):
    session, root, request = bridge
    assert create_request(session, root, security_ids=[1, 1], now=AT) == request
    path = response(root, request)
    assert import_response(session, root, path, now=AT)["status"] == "IMPORTED"
    assert import_response(session, root, path, now=AT)["status"] == "NO_OP"
    evidence = session.scalars(select(OptionEvidence)).one()
    assert evidence.kind == "chain_coverage"
    assert evidence.reference_id == "1"
    assert evidence.payload_json["enumeration_complete"] is False
    assert status(root)["receipts"] == 1
    value = json.loads(path.read_text())
    value["coverage"][0]["enumeration_complete"] = True
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="REPLAY_CONFLICT"):
        import_response(session, root, path, now=AT)


@pytest.mark.parametrize("failure", ["future", "scope", "checksum", "ordering"])
def test_reject_before_mutation(bridge, failure):
    session, root, request = bridge
    path = response(root, request)
    value = json.loads(path.read_text())
    if failure == "future":
        value["envelope"]["produced_at"] = (AT + timedelta(seconds=1)).isoformat()
    elif failure == "scope":
        value["coverage"][0]["security_id"] = 2
    elif failure == "checksum":
        value["envelope"]["checksum"] = "bad"
    else:
        value["coverage"][0]["known_at"] = (AT - timedelta(seconds=1)).isoformat()
    path.write_text(json.dumps(value))
    with pytest.raises(ValueError):
        import_response(session, root, path, now=AT)
    assert session.scalars(select(OptionImportBatch)).all() == []
    assert session.scalars(select(OptionEvidence)).all() == []
    assert status(root)["rejections"] == 1
    assert status(root)["responses"] == 1


def test_path_escape_size_and_naive(bridge, tmp_path):
    session, root, request = bridge
    with pytest.raises(ValueError, match="OUTSIDE_BRIDGE"):
        import_response(session, root, tmp_path / "outside.json", now=AT)
    with pytest.raises(ValueError, match="OUTSIDE_PROJECT"):
        status(tmp_path.parent)
    with pytest.raises(ValueError, match="aware"):
        create_request(session, root, security_ids=[1], now=AT.replace(tzinfo=None))
    path = response(root, request)
    with path.open("wb") as stream:
        stream.truncate(10_000_001)
    with pytest.raises(ValueError, match="SIZE_LIMIT"):
        import_response(session, root, path, now=AT)


def test_importer_failure_rolls_back(bridge, monkeypatch):
    session, root, request = bridge
    path = response(root, request)
    from traderadar.options.repository import OptionsRepository

    def broken(*args, **kwargs):
        raise ValueError("coverage write failed")

    monkeypatch.setattr(OptionsRepository, "append", broken)
    with pytest.raises(ValueError, match="coverage write failed"):
        import_response(session, root, path, now=AT)
    assert session.scalars(select(OptionImportBatch)).all() == []
    assert status(root)["receipts"] == 0


def test_real_record_roundtrip_and_future_quote_rejection(bridge):
    from traderadar.options.contracts import OptionContract, OptionQuote
    from traderadar.options.models import OptionQuoteRecord

    session, root, request = bridge
    contract = OptionContract(
        id="contract",
        created_at=AT,
        security_id=1,
        provider_contract_id="provider-c",
        right="CALL",
        expiration="2028-12-15",
        strike="100",
        multiplier="100",
        deliverable_id="100-shares",
        adjustment_version="standard",
        valid_from=AT,
    )
    quote = OptionQuote(
        id="quote",
        created_at=AT,
        contract_id=contract.id,
        batch_id="batch",
        source_as_of=AT,
        fetched_at=AT,
        known_at=AT,
        bid="1",
        ask="2",
    )
    path = response(root, request)
    value = json.loads(path.read_text())
    records = [dict(contract=contract.model_dump(mode="json"), quote=quote.model_dump(mode="json"))]
    value["envelope"].update(records=records, checksum=checksum(records))
    value["coverage"][0]["slices"] = [
        dict(expiration="2028-12-15", right="CALL", complete=False, contract_ids=[contract.id])
    ]
    for ids, reason in [
        ([], "INCOMPLETE_COVERAGE_SLICE"),
        ([contract.id, contract.id], "DUPLICATE_COVERAGE_CONTRACT_ID"),
    ]:
        value["coverage"][0]["slices"][0].update(complete=True, contract_ids=ids)
        path.write_text(json.dumps(value))
        with pytest.raises(ValueError, match=reason):
            import_response(session, root, path, now=AT)
        assert session.get(OptionQuoteRecord, "quote") is None
    value["coverage"][0]["slices"][0].update(complete=False, contract_ids=[contract.id])
    path.write_text(json.dumps(value))
    assert import_response(session, root, path, now=AT)["accepted"] == 1
    assert session.get(OptionQuoteRecord, "quote") is not None
    exact = create_request(session, root, contract_ids=[contract.id], now=AT)
    assert exact["security_ids"] == [1]
    assert exact["securities"][0]["symbol"] == "SPY"
    assert exact["contracts"][0]["provider_contract_id"] == "provider-c"
    assert exact["contracts"][0]["strike"] == "100"
    later = response(root, exact)
    value["request_id"] = exact["id"]
    value["envelope"].update(request_id=exact["id"], batch_id="next")
    records[0]["quote"].update(
        batch_id="next", id="future", known_at=(AT + timedelta(seconds=1)).isoformat()
    )
    value["envelope"].update(records=records, checksum=checksum(records))
    later.write_text(json.dumps(value))
    with pytest.raises(ValueError, match="FUTURE_OBSERVATION"):
        import_response(session, root, later, now=AT)
    assert session.get(OptionQuoteRecord, "future") is None


def test_watch_request_uses_frozen_observation_and_rejects_inactive(bridge):
    from traderadar.db.models import StrategyCandidate, StrategyObservation
    from traderadar.watches.models import Watch

    session, root, _ = bridge
    session.add(
        StrategyCandidate(
            candidate_id="candidate",
            security_id=1,
            profile="CORE",
            setup="CORE_EMA20_PULLBACK",
            strategy_version="v1",
            config_fingerprint="config",
            created_at=AT.isoformat(),
        )
    )
    session.flush()
    for identity in (1, 2):
        session.add(
            StrategyObservation(
                id=identity,
                candidate_id="candidate",
                signal_session=AT.date(),
                input_fingerprint=str(identity),
                observed_at=AT.isoformat(),
                state="DEVELOPING",
                reconstructed=False,
                payload={},
            )
        )
    session.flush()
    watch = Watch(
        id=1,
        candidate_id="candidate",
        original_observation_id=1,
        state="WATCHING",
        payload={
            "discovered_at": AT.isoformat(),
            "expires_at": (AT + timedelta(days=1)).isoformat(),
        },
    )
    session.add(watch)
    session.flush()
    assert create_request(session, root, watch_id=1, now=AT)["observation_id"] == 1
    with pytest.raises(ValueError, match="FROZEN_OBSERVATION"):
        create_request(session, root, watch_id=1, observation_id=2, now=AT)
    with pytest.raises(ValueError, match="ACTIVE_INTERVAL"):
        create_request(session, root, watch_id=1, now=AT + timedelta(days=1))
    with pytest.raises(ValueError, match="ACTIVE_INTERVAL"):
        create_request(session, root, watch_id=1, now=AT - timedelta(seconds=1))
    watch.state = "CLOSED"
    with pytest.raises(ValueError, match="ACTIVE_WATCH"):
        create_request(session, root, watch_id=1, now=AT)


def test_malformed_response_keeps_immutable_rejection_receipt(bridge):
    session, root, _ = bridge
    path = root / "malformed.json"
    path.write_bytes(b"{invalid json")
    with pytest.raises(ValueError):
        import_response(session, root, path, now=AT)
    receipt_path = next((root / "rejections").glob("*.json"))
    first = receipt_path.read_bytes()
    with pytest.raises(ValueError):
        import_response(session, root, path, now=AT + timedelta(seconds=1))
    assert receipt_path.read_bytes() == first
    assert next((root / "responses").glob("*.json")).read_bytes() == path.read_bytes()
    assert status(root)["rejections"] == 1
