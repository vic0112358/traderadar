"""Engine setup, transactional sessions and application-managed Alembic upgrades."""

import sqlite3
from collections.abc import Iterator
from contextlib import contextmanager
from importlib import import_module
from importlib.resources import as_file, files
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.util.exc import CommandError
from sqlalchemy import Engine, create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.exc import SQLAlchemyError
from sqlalchemy.orm import Session

from traderadar.errors import DatabaseError

HEAD_REVISION = "0012_reversal_signal_rows"


def create_db_engine(database_path: Path, busy_timeout_ms: int = 5000) -> Engine:
    engine = create_engine(URL.create("sqlite", database=str(database_path)))

    @event.listens_for(engine, "connect")
    def configure_connection(connection: Any, _record: Any) -> None:
        cursor = connection.cursor()
        try:
            cursor.execute("PRAGMA foreign_keys=ON")
            cursor.execute(f"PRAGMA busy_timeout={int(busy_timeout_ms)}")
            cursor.execute("PRAGMA journal_mode=WAL")
        finally:
            cursor.close()

    return engine


@contextmanager
def session_scope(engine: Engine) -> Iterator[Session]:
    with Session(engine) as session:
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise


def upgrade_database(
    database_path: Path, busy_timeout_ms: int = 5000, revision: str = "head"
) -> None:
    # Register extension tables without circular imports from the core model module.
    for module in (
        "traderadar.outcomes.models",
        "traderadar.validation.models",
        "traderadar.options.models",
        "traderadar.paper.models",
        "traderadar.watches.models",
    ):
        import_module(module)
    engine = create_db_engine(database_path, busy_timeout_ms)
    try:
        database_path.parent.mkdir(parents=True, exist_ok=True)
        with as_file(files("traderadar").joinpath("db/migrations")) as migrations:
            config = Config()
            config.set_main_option("script_location", str(migrations))
            with engine.begin() as connection:
                config.attributes["connection"] = connection
                command.upgrade(config, revision)
    except (SQLAlchemyError, OSError, CommandError, RuntimeError) as exc:
        raise DatabaseError(f"Database upgrade failed: {exc}") from exc
    finally:
        engine.dispose()


def database_status(database_path: Path) -> dict[str, Any]:
    """Inspect through SQLite mode=ro; never create a missing DB or change pragmas."""
    result: dict[str, Any] = {
        "database_path": str(database_path),
        "exists": database_path.is_file(),
        "revision": None,
        "head": HEAD_REVISION,
        "up_to_date": False,
    }
    if not result["exists"]:
        return result
    try:
        with sqlite3.connect(f"{database_path.resolve().as_uri()}?mode=ro", uri=True) as db:
            has_version = db.execute(
                "SELECT 1 FROM sqlite_master WHERE type='table' AND name='alembic_version'"
            ).fetchone()
            if has_version:
                row = db.execute("SELECT version_num FROM alembic_version").fetchone()
                result["revision"] = row[0] if row else None
        result["up_to_date"] = result["revision"] == HEAD_REVISION
        return result
    except sqlite3.Error as exc:
        raise DatabaseError(f"Cannot inspect database: {exc}") from exc
