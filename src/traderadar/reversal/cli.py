"""Reversal score commands: dataset size and the preregistered out-of-sample report.

The report command goes through ``build_report`` only; it never adopts the score.
"""

from __future__ import annotations

import hashlib
import json
from datetime import date

import typer
from sqlalchemy import Engine
from sqlalchemy.exc import SQLAlchemyError

from traderadar.config import Settings
from traderadar.db.database import create_db_engine, database_status, session_scope
from traderadar.errors import ConfigurationError, DatabaseError, TradeRadarError

reversal_app = typer.Typer(no_args_is_help=True, help="Fitted reversal score evidence.")


def _parse_date(value: str, name: str) -> date:
    try:
        return date.fromisoformat(value)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an ISO date (YYYY-MM-DD)") from exc


def _open_engine(ctx: typer.Context, start: str, end: str) -> tuple[Settings, date, date, Engine]:
    from traderadar.cli import _settings

    first, last = _parse_date(start, "--start"), _parse_date(end, "--end")
    if first > last:
        raise ConfigurationError("--start must not be after --end")
    settings = _settings(ctx.obj)
    if not database_status(settings.database_path)["up_to_date"]:
        raise DatabaseError(
            "Database requires initialization or upgrade; run traderadar db upgrade"
        )
    return settings, first, last, create_db_engine(settings.database_path, settings.busy_timeout_ms)


@reversal_app.command("dataset")
def dataset(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="First session (YYYY-MM-DD)."),
    end: str = typer.Option(..., "--end", help="Last session (YYYY-MM-DD)."),
) -> None:
    """Print the signal-row count for a date range; writes nothing."""
    from traderadar.cli import _emit, _fail
    from traderadar.reversal.dataset import build_dataset

    engine = None
    try:
        _, first, last, engine = _open_engine(ctx, start, end)
        with session_scope(engine) as session:
            rows = build_dataset(session, start=first, end=last)
        _emit(ctx.obj, {"rows": len(rows), "start": first, "end": last})
    except (TradeRadarError, ValueError, OSError, SQLAlchemyError) as exc:
        _fail(ctx.obj, exc)
    finally:
        if engine is not None:
            engine.dispose()


@reversal_app.command("build-table")
def build_table_command(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="First session (YYYY-MM-DD)."),
    end: str = typer.Option(..., "--end", help="Last session (YYYY-MM-DD)."),
) -> None:
    """Materialise signal rows for a date range into reversal_signal_rows."""
    from traderadar.cli import _emit, _fail
    from traderadar.reversal.table import build_table

    engine = None
    try:
        _, first, last, engine = _open_engine(ctx, start, end)
        written = build_table(lambda: session_scope(engine), start=first, end=last)
        _emit(ctx.obj, {"rows": written, "start": first, "end": last})
    except (TradeRadarError, ValueError, OSError, SQLAlchemyError) as exc:
        _fail(ctx.obj, exc)
    finally:
        if engine is not None:
            engine.dispose()


@reversal_app.command("report")
def report(
    ctx: typer.Context,
    start: str = typer.Option(..., "--start", help="First session (YYYY-MM-DD)."),
    end: str = typer.Option(..., "--end", help="Last session (YYYY-MM-DD)."),
    horizon: int = typer.Option(20, "--horizon", help="Forward-return horizon in sessions."),
) -> None:
    """Fit on the train split, register the trial, evaluate the holdout, print the report."""
    from traderadar.cli import _emit, _fail
    from traderadar.reversal.dataset import build_dataset
    from traderadar.reversal.fit import split_dates
    from traderadar.reversal.report import build_report

    engine = None
    try:
        if horizon not in (10, 20):
            raise ConfigurationError("--horizon must be 10 or 20")
        settings, first, last, engine = _open_engine(ctx, start, end)
        with session_scope(engine) as session:
            rows = build_dataset(session, start=first, end=last)
            train, test = split_dates([r.session for r in rows])
            policy = json.dumps(settings.long_call.model_dump(mode="json"), sort_keys=True)
            spec = {
                "hypothesis": f"reversal ridge fit, top-decile {horizon}-session excess return",
                "dataset_manifest": {"coverage": "reconstructed_current_universe"},
                "policy_hash": hashlib.sha256(policy.encode()).hexdigest(),
                "strategy_versions": ["LONG_CALL_TIMING_V4"],
                "folds": [
                    {
                        "train_start": train.entry.isoformat(),
                        "train_end": train.end.isoformat(),
                        "test_start": test.entry.isoformat(),
                        "test_end": test.end.isoformat(),
                    }
                ],
                "holdout_start": test.entry.isoformat(),
                "holdout_end": test.end.isoformat(),
                "outcome_ids": [],
            }
            payload = build_report(session, rows=rows, trial_spec=spec, horizon=horizon)
        if ctx.obj.output_format.value == "json":
            _emit(ctx.obj, payload)
        else:
            typer.echo(json.dumps(payload, indent=2, default=str))
    except (TradeRadarError, ValueError, OSError, SQLAlchemyError) as exc:
        _fail(ctx.obj, exc)
    finally:
        if engine is not None:
            engine.dispose()
