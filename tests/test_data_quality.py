from datetime import date
from decimal import Decimal

import pandas as pd
import pytest
from sqlalchemy import create_engine, select
from sqlalchemy.orm import Session

from traderadar.data_quality.contracts import ProviderReceipt, classify_row
from traderadar.data_quality.repository import record_receipt
from traderadar.data_quality.storage import ArtifactStore
from traderadar.db.models import Base, MarketDataQualityEvent, MarketDataReceipt
from traderadar.providers.yahoo import YFinanceProvider


def test_decimal_violation_is_captured_without_repair(tmp_path):
    frame = pd.DataFrame(
        [
            dict(
                Open=Decimal("10.000000000000000001"),
                High=Decimal("10"),
                Low=Decimal("9"),
                Close=Decimal("10"),
                Volume=100,
            )
        ],
        index=pd.to_datetime(["2025-01-02"]),
    )
    provider = YFinanceProvider(cache_dir=tmp_path, downloader=lambda *a, **k: frame)
    batch = provider.fetch_daily_bars(["BRK.B"], date(2025, 1, 2), date(2025, 1, 3))
    assert not batch.bars
    assert batch.receipts[0].symbol_alias == "BRK-B"
    assert batch.receipts[0].payload["rows"][0]["Open"] == "10.000000000000000001"
    assert batch.issues[0].diagnostics["discrepancy"] == "1E-18"
    assert batch.receipts[0].representation == "library_frame"


def test_artifact_confinement_integrity_and_idempotency(tmp_path):
    store = ArtifactStore(tmp_path / ".traderadar" / "diagnostics", project_root=tmp_path)
    with pytest.raises(ValueError):
        store.path("../escaped")
    receipt = ProviderReceipt(
        attempt_id="attempt",
        symbol_requested="X",
        symbol_alias="X",
        requested_start=date(2025, 1, 2),
        requested_end=date(2025, 1, 3),
        received_at="2025-01-03T12:00:00-05:00",
        payload={"rows": []},
    )
    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    with Session(engine) as session:
        first = record_receipt(session, receipt, store)
        assert record_receipt(session, receipt, store).id == first.id
        assert len(list(session.scalars(select(MarketDataReceipt)))) == 1
        assert not list(session.scalars(select(MarketDataQualityEvent)))
        assert store.read(first.artifact_relative_path, first.content_sha256) == {"rows": []}
    with pytest.raises(ValueError):
        ProviderReceipt(**{**receipt.model_dump(), "received_at": "2025-01-03T12:00:00"})


def test_nonfinite_and_empty_transport_receipts(tmp_path):
    assert (
        classify_row(dict(Open="NaN", High="2", Low="1", Close="2", Volume="1"))[0][
            "classification"
        ]
        == "invalid_numeric"
    )

    def fail(*args, **kwargs):
        raise RuntimeError("provider unavailable")

    batch = YFinanceProvider(cache_dir=tmp_path, downloader=fail).fetch_daily_bars(
        ["X"], date(2025, 1, 2), date(2025, 1, 3)
    )
    assert batch.receipts[0].representation == "unavailable"
    assert batch.issues[0].classification == "transport_provider"


def test_upgrade_preserves_legacy_prices_and_nullable_provenance(tmp_path):
    from importlib.resources import files

    from alembic import command
    from alembic.config import Config
    from sqlalchemy import text

    from traderadar.db.database import upgrade_database

    path = tmp_path / "legacy.sqlite3"
    engine = create_engine(f"sqlite:///{path}")
    config = Config()
    config.set_main_option("script_location", str(files("traderadar").joinpath("db/migrations")))
    with engine.begin() as connection:
        config.attributes["connection"] = connection
        command.upgrade(config, "0005_strategy_observations")
        connection.execute(
            text(
                "INSERT INTO securities "
                "(id,symbol,asset_type,listing_status,created_at,updated_at) "
                "VALUES (71,'OLD','STOCK','ACTIVE','2025-01-01T00:00:00-05:00',"
                "'2025-01-01T00:00:00-05:00')"
            )
        )
        connection.execute(
            text(
                "INSERT INTO daily_prices (security_id,date,provider,open,high,low,close,volume,"
                "dividends,splits,fetched_at) VALUES (71,'2025-01-02','yahoo',10,11,9,10,100,0,0,"
                "'2025-01-03T00:00:00-05:00')"
            )
        )
    upgrade_database(path)
    with engine.connect() as connection:
        assert connection.execute(
            text("SELECT security_id,close,receipt_id FROM daily_prices")
        ).one() == (71, 10, None)
        assert connection.execute(text("SELECT count(*) FROM market_data_receipts")).scalar() == 0
    engine.dispose()


def test_offline_replay_is_read_only_and_repeatable(tmp_path):
    from traderadar.data_quality.service import DataQualityService
    from traderadar.db.database import session_scope

    engine = create_engine("sqlite://")
    Base.metadata.create_all(engine)
    artifacts = ArtifactStore(tmp_path / "evidence", project_root=tmp_path)
    receipt = ProviderReceipt(
        attempt_id="offline",
        symbol_requested="X",
        symbol_alias="X",
        requested_start=date(2025, 1, 2),
        requested_end=date(2025, 1, 3),
        received_at="2025-01-03T12:00:00-05:00",
        payload={
            "rows": [
                {
                    "session_date": "2025-01-02",
                    "Open": "10.0001",
                    "High": "10",
                    "Low": "9",
                    "Close": "10",
                    "Volume": "100",
                }
            ]
        },
    )
    with session_scope(engine) as session:
        receipt_id = record_receipt(session, receipt, artifacts).id
    service = DataQualityService(lambda: session_scope(engine), artifacts)
    first = service.replay_receipt(receipt_id)
    assert service.replay_receipt(receipt_id) == first
    assert first["issues"][0]["diagnostics"]["discrepancy"] == "0.0001"
    with Session(engine) as session:
        assert len(list(session.scalars(select(MarketDataReceipt)))) == 1
        assert not list(session.scalars(select(MarketDataQualityEvent)))
