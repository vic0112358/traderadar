from datetime import date
from importlib.resources import as_file, files
from pathlib import Path

from alembic import command
from alembic.config import Config
from sqlalchemy import select, text

from traderadar.db.database import create_db_engine, session_scope, upgrade_database
from traderadar.db.models import EligibilityAssessment, RefreshLog, Security
from traderadar.db.repository import (
    get_last_refresh,
    get_last_successful_refresh,
    log_refresh,
    save_eligibility_assessment,
)

NOW = "2026-10-09T20:00:00+00:00"


def test_m2_upgrade_preserves_records_and_classifies_legacy_logs(tmp_path: Path) -> None:
    database = tmp_path / "market.sqlite3"
    engine = create_db_engine(database)
    with as_file(files("traderadar").joinpath("db/migrations")) as migrations:
        config = Config()
        config.set_main_option("script_location", str(migrations))
        with engine.begin() as connection:
            config.attributes["connection"] = connection
            command.upgrade(config, "0002_market_data")
            connection.execute(
                text(
                    "INSERT INTO securities VALUES "
                    "(41, 'AAPL', 'NASDAQ', 'STOCK', 'ACTIVE', :t, :t), "
                    "(42, 'SPY', 'NYSE', 'ETF', 'ACTIVE', :t, :t)"
                ),
                {"t": NOW},
            )
            connection.execute(
                text(
                    "INSERT INTO daily_prices VALUES "
                    "(71, 41, '2026-10-09', 'fake', 20, 21, 19, 20, "
                    "2000000, 20, 0, 0, :t)"
                ),
                {"t": NOW},
            )
            connection.execute(
                text(
                    "INSERT INTO refresh_log VALUES "
                    "(91, 41, 'fake', 'success', '2024-10-09', "
                    "'2026-10-09', :t, NULL, 1, 0, NULL)"
                ),
                {"t": NOW},
            )
    upgrade_database(database)
    upgrade_database(database)
    with engine.connect() as connection:
        assert connection.execute(text("SELECT id, symbol FROM securities ORDER BY id")).all() == [
            (41, "AAPL"),
            (42, "SPY"),
        ]
        assert connection.execute(
            text("SELECT id, security_id, close FROM daily_prices")
        ).one() == (71, 41, 20.0)
        assert connection.execute(text("SELECT id, security_id, stage FROM refresh_log")).one() == (
            91,
            41,
            "deep",
        )
    engine.dispose()


def test_assessments_are_idempotent_and_preserve_changed_snapshots(tmp_path: Path) -> None:
    database = tmp_path / "market.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    with session_scope(engine) as session:
        security = Security(symbol="AAPL")
        session.add(security)
        session.flush()
        args = dict(
            version="basic-v1",
            fingerprint="facts-rules-session-a",
            status="PASS",
            reasons=[],
            warnings=["classification_unknown"],
            assessed_at=NOW,
            expected_session=date(2026, 10, 9),
        )
        first = save_eligibility_assessment(session, security.id, "fake", **args)
        repeated = save_eligibility_assessment(
            session, security.id, "fake", **{**args, "assessed_at": "2026-10-10T20:00:00+00:00"}
        )
        assert first.id == repeated.id
        assert first.assessed_at == "2026-10-09T16:00:00-04:00"
        for changes in (
            {"version": "basic-v2", "fingerprint": "changed-rules"},
            {"status": "FAIL", "reasons": ["price"], "fingerprint": "changed-facts"},
            {"expected_session": date(2026, 10, 12), "fingerprint": "changed-session"},
        ):
            save_eligibility_assessment(session, security.id, "fake", **{**args, **changes})
        rows = list(
            session.scalars(select(EligibilityAssessment).order_by(EligibilityAssessment.id))
        )
        assert len(rows) == 4
        assert rows[0].status == "PASS"
        assert rows[2].reasons == ["price"]
        assert rows[0].warnings == ["classification_unknown"]
    engine.dispose()


def test_refresh_helpers_isolate_stages_and_keep_legacy_default(tmp_path: Path) -> None:
    database = tmp_path / "market.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    with session_scope(engine) as session:
        security = Security(symbol="AAPL")
        session.add(security)
        session.flush()
        deep = log_refresh(session, security.id, "fake", "success", NOW)
        recent = log_refresh(session, security.id, "fake", "failure", NOW, stage="recent")
        assert deep.stage == "deep"
        assert get_last_refresh(session, security.id, "fake") is recent
        assert get_last_refresh(session, security.id, "fake", stage="deep") is deep
        assert get_last_successful_refresh(session, security.id, "fake", stage="recent") is None
        assert get_last_successful_refresh(session, security.id, "fake", stage="deep") is deep
        assert len(list(session.scalars(select(RefreshLog)))) == 2
    engine.dispose()
