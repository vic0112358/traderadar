from pathlib import Path

from sqlalchemy import inspect

from traderadar.db.database import create_db_engine, upgrade_database


def test_migration_adds_nullable_payload_z(tmp_path: Path) -> None:
    database = tmp_path / "data" / "database.sqlite3"
    upgrade_database(database)
    engine = create_db_engine(database)
    try:
        columns = {c["name"]: c for c in inspect(engine).get_columns("feature_snapshots")}
        assert "payload" not in columns  # dropped by 0011
        assert "payload_z" in columns
        assert columns["payload_z"]["nullable"] is True
    finally:
        engine.dispose()
