import json
from datetime import date, datetime
from pathlib import Path

import pytest
from test_publish_model import candidate, manifest, report

from traderadar.config import Settings
from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import DailyPrice, FeatureObservation, Security, UniverseMembership
from traderadar.features.payload_codec import encode_payload
from traderadar.market.calendar import NYSECalendar
from traderadar.publish.charts import chart_filename
from traderadar.publish.model import DISCLAIMER
from traderadar.publish.service import _scan_provider, publish_scan


def _payload(day: date, ema200_ready: bool) -> dict:
    ema200 = (
        {"value": 100.0, "status": "READY"} if ema200_ready else {"value": 0.0, "status": "WARMUP"}
    )
    return {
        "values": {
            "close": {"value": 101.0, "status": "READY"},
            "ema20": {"value": 100.5, "status": "READY"},
            "ema200": ema200,
        }
    }


def _seed(database: Path) -> None:
    upgrade_database(database)
    engine = create_db_engine(database)
    provider = _scan_provider()
    with session_scope(engine) as session:
        session.add_all(
            [
                Security(symbol="AAA", listing_status="ACTIVE"),
                Security(symbol="BRK.B", listing_status="ACTIVE"),
            ]
        )
        session.flush()
        session.add(
            UniverseMembership(
                security_id=1,
                source="test",
                active=True,
                name="Atlassian Corporation  - Class A Common Stock",
                first_seen_at="2026-10-01",
                last_seen_at="2026-10-15",
            )
        )
        for security_id, ready in ((1, False), (2, True)):
            for day in (date(2026, 10, 14), date(2026, 10, 15)):
                session.add(
                    FeatureObservation(
                        security_id=security_id,
                        provider=provider,
                        timeframe="1d",
                        session_date=day,
                        version="v1",
                        config_fingerprint="cfg",
                        input_fingerprint=f"in-{day}",
                        computed_at=datetime(2026, 10, 15, 22).isoformat() + "-04:00",
                        payload_z=encode_payload(_payload(day, ready)),
                    )
                )
    engine.dispose()


def test_publish_scan_builds_a_complete_local_site(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "cache.db"
    _seed(database)
    settings = Settings(project_root=tmp_path, data_dir=data_dir, database_path=database)
    ranked = {"CORE": [candidate(1, "AAA"), candidate(2, "BRK.B")]}
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan", lambda d, s: (manifest(), report(ranked))
    )

    build = tmp_path / "build"
    result = publish_scan(settings, "scan-1", build, push=False, repo=tmp_path / "unused")

    assert result.commit is None
    assert result.charts == 2
    index = build / "index.html"
    assert index.exists()
    pages = [index]
    for symbol in ("AAA", "BRK.B"):
        link = f"charts/{chart_filename(symbol, 'CORE_EMA20_PULLBACK')}"
        assert f'href="{link}"' in index.read_text()
        assert (build / link).exists()
        pages.append(build / link)
    for page in pages:
        assert DISCLAIMER in page.read_text()

    rows = json.loads((build / "data.json").read_text())["rows"]
    assert [r["symbol"] for r in rows] == ["AAA", "BRK.B"]
    assert [r["company"] for r in rows] == ["Atlassian Corporation", None]
    assert all(r["chart_path"] and (build / r["chart_path"]).exists() for r in rows)
    warmup_page = (build / rows[0]["chart_path"]).read_text()
    assert '"ema200": [null, null]' in warmup_page  # WARMUP is a gap, not a zero line
    ready_page = (build / rows[1]["chart_path"]).read_text()
    assert '"ema200": [100.0, 100.0]' in ready_page


def test_charts_include_sessions_without_saved_snapshots(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    """Default feature runs save only the latest session; charts must still show every bar."""
    data_dir = tmp_path / "data"
    data_dir.mkdir()
    database = data_dir / "cache.db"
    _seed(database)  # saved snapshots only for October 14 and 15
    days = NYSECalendar().sessions(date(2026, 9, 1), date(2026, 10, 15))
    engine = create_db_engine(database)
    with session_scope(engine) as session:
        for i, day in enumerate(days):
            session.add(
                DailyPrice(
                    security_id=1,
                    date=day,
                    provider=_scan_provider(),
                    open=100.0 + i,
                    high=102.0 + i,
                    low=99.0 + i,
                    close=101.0 + i,
                    volume=1000,
                    fetched_at="2026-10-15T22:00:00-04:00",
                )
            )
    engine.dispose()
    settings = Settings(project_root=tmp_path, data_dir=data_dir, database_path=database)
    ranked = {"CORE": [candidate(1, "AAA")]}
    monkeypatch.setattr(
        "traderadar.publish.service.load_scan", lambda d, s: (manifest(), report(ranked))
    )

    build = tmp_path / "build"
    publish_scan(settings, "scan-1", build, push=False, repo=tmp_path / "unused")

    (chart,) = json.loads((build / "data.json").read_text())["charts"].values()
    assert chart["dates"] == [day.isoformat() for day in days]
    assert chart["series"]["close"] == [101.0 + i for i in range(len(days))]
    assert chart["series"]["ema20"][-1] is not None
