"""Side-effect-free CLI discovery with explicit initialization and migration commands."""

import json
import os
from dataclasses import dataclass
from datetime import date
from enum import StrEnum
from pathlib import Path
from typing import Any

import typer
import yaml

from traderadar import __version__
from traderadar.config import Settings, load_settings
from traderadar.db.database import (
    create_db_engine,
    database_status,
    session_scope,
    upgrade_database,
)
from traderadar.errors import ConfigurationError, DatabaseError, TradeRadarError

app = typer.Typer(no_args_is_help=True, help="TradeRadar market analysis foundation.")
db_app = typer.Typer(no_args_is_help=True, help="Inspect and upgrade the local database.")
app.add_typer(db_app, name="db")
universe_app = typer.Typer(help="Maintain the broad stock and ETF universe.")
data_app = typer.Typer(help="Synchronize cached daily market data.")
cache_app = typer.Typer(help="Inspect market-data coverage and freshness.")
app.add_typer(universe_app, name="universe")
app.add_typer(data_app, name="data")
app.add_typer(cache_app, name="cache")
features_app = typer.Typer(no_args_is_help=True, help="Compute offline daily and weekly features.")
app.add_typer(features_app, name="features")


class OutputFormat(StrEnum):
    TEXT = "text"
    JSON = "json"


@dataclass
class Options:
    config: Path | None
    data_dir: Path | None
    database_path: Path | None
    output_format: OutputFormat


def _version(value: bool) -> None:
    if value:
        typer.echo(__version__)
        raise typer.Exit()


@app.callback()
def main(
    ctx: typer.Context,
    config: Path | None = typer.Option(
        None, "--config", help="Existing YAML configuration file (paths relative to its directory)."
    ),
    data_dir: Path | None = typer.Option(None, "--data-dir", help="Local storage directory."),
    database_path: Path | None = typer.Option(None, "--database-path", help="SQLite file."),
    output_format: OutputFormat = typer.Option(OutputFormat.TEXT, "--format"),
    version: bool = typer.Option(False, "--version", callback=_version, is_eager=True),
) -> None:
    ctx.obj = Options(config, data_dir, database_path, output_format)


def _emit(options: Options, payload: dict[str, Any]) -> None:
    if options.output_format == OutputFormat.JSON:
        typer.echo(json.dumps(payload, default=str))
    else:
        for key, value in payload.items():
            typer.echo(f"{key}: {value}")


def _settings(options: Options) -> Settings:
    return load_settings(
        options.config, data_dir=options.data_dir, database_path=options.database_path
    )


def _fail(options: Options, exc: Exception) -> None:
    payload = {"error": str(exc), "error_type": type(exc).__name__}
    if options.output_format == OutputFormat.JSON:
        _emit(options, payload)
    else:
        typer.echo(f"{type(exc).__name__}: {exc}", err=True)
    raise typer.Exit(code=2 if isinstance(exc, ConfigurationError) else 1)


@app.command()
def init(ctx: typer.Context) -> None:
    """Create local config and migrate the database; preserve existing files and rows."""
    options: Options = ctx.obj
    try:
        settings = _settings(options)
        settings.data_dir.mkdir(parents=True, exist_ok=True)
        config_path = options.config or settings.data_dir / "config.yaml"
        if not config_path.exists():
            # Exclusive creation prevents a concurrent init from overwriting configuration.
            try:
                with config_path.open("x", encoding="utf-8") as handle:
                    yaml.safe_dump(
                        {
                            "data_dir": os.path.relpath(settings.data_dir, config_path.parent),
                            "database_path": os.path.relpath(
                                settings.database_path, config_path.parent
                            ),
                            "timezone": settings.timezone,
                            "busy_timeout_ms": settings.busy_timeout_ms,
                        },
                        handle,
                    )
            except FileExistsError:
                pass
        upgrade_database(settings.database_path, settings.busy_timeout_ms)
        _emit(
            options,
            {
                "status": "initialized",
                "config_path": str(config_path),
                **database_status(settings.database_path),
            },
        )
    except (TradeRadarError, OSError) as exc:
        _fail(options, exc)


@db_app.command("status")
def status(ctx: typer.Context) -> None:
    """Read database migration status without initializing storage."""
    options: Options = ctx.obj
    try:
        _emit(options, database_status(_settings(options).database_path))
    except TradeRadarError as exc:
        _fail(options, exc)


@db_app.command("upgrade")
def upgrade(ctx: typer.Context) -> None:
    """Apply packaged migrations to the configured database."""
    options: Options = ctx.obj
    try:
        settings = _settings(options)
        upgrade_database(settings.database_path, settings.busy_timeout_ms)
        _emit(options, {"status": "upgraded", **database_status(settings.database_path)})
    except TradeRadarError as exc:
        _fail(options, exc)


def _market_service(settings: Settings) -> tuple[Any, Any]:
    """Build live adapters only for explicit market commands."""
    from traderadar.ingestion import IngestionService
    from traderadar.market.calendar import NYSECalendar
    from traderadar.providers.nasdaq import NasdaqTraderProvider
    from traderadar.providers.yahoo import YFinanceProvider

    if not database_status(settings.database_path)["up_to_date"]:
        raise DatabaseError(
            "Database requires initialization or upgrade; run traderadar db upgrade"
        )
    engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
    service = IngestionService(
        lambda: session_scope(engine),
        NasdaqTraderProvider(),
        YFinanceProvider(cache_dir=settings.data_dir / "yfinance-cache"),
        NYSECalendar(),
        bootstrap_years=settings.bootstrap_years,
        batch_size=settings.batch_size,
        overlap_days=settings.overlap_days,
        retry_attempts=settings.retry_attempts,
        retry_backoff_seconds=settings.retry_backoff_seconds,
        reconciliation_days=settings.reconciliation_days,
        refresh_ttl_seconds=settings.refresh_ttl_seconds,
        min_price=settings.min_price,
        min_average_volume=settings.min_average_volume,
        min_history_sessions=settings.min_history_sessions,
        recent_window_days=settings.recent_window_days,
        recent_extension_days=settings.recent_extension_days,
        exclude_leveraged_inverse_etfs=settings.exclude_leveraged_inverse_etfs,
    )
    return service, engine


def _market_command(
    ctx: typer.Context,
    operation: str,
    symbols: list[str] | None = None,
    reconcile: bool = False,
    force_deep: bool = False,
) -> None:
    options: Options = ctx.obj
    engine = None
    try:
        service, engine = _market_service(_settings(options))
        if operation == "universe":
            result = service.update_universe()
        elif operation == "sync":
            kwargs: dict[str, Any] = {"symbols": symbols, "reconcile": reconcile}
            if force_deep:
                kwargs["force_deep"] = True
            result = service.sync(**kwargs)
        else:
            result = service.cache_status(symbols=symbols)
        _emit(options, result)
        if result.get("failed", 0):
            raise typer.Exit(code=1)
    except (TradeRadarError, ValueError, OSError) as exc:
        _fail(options, exc)
    finally:
        if engine is not None:
            engine.dispose()


@universe_app.command("update")
def universe_update(ctx: typer.Context) -> None:
    """Fetch validated public listing snapshots without pruning by price or volume."""
    _market_command(ctx, "universe")


@data_app.command("sync")
def data_sync(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol", help="Repeat to select symbols."),
    reconcile: bool = typer.Option(False, "--reconcile", help="Recheck full bootstrap history."),
    deep: bool = typer.Option(False, "--deep", help="Force deep history for selected symbols."),
) -> None:
    """Download completed daily bars with incremental caching and per-symbol recovery."""
    if deep and not symbol:
        _fail(ctx.obj, ConfigurationError("--deep requires at least one --symbol"))
    _market_command(ctx, "sync", symbol, reconcile, deep)


@cache_app.command("status")
def cache_status(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol"),
) -> None:
    """Report coverage and freshness from cached data without provider downloads."""
    _market_command(ctx, "cache", symbol)


class FeatureTimeframe(StrEnum):
    DAILY = "daily"
    WEEKLY = "weekly"
    BOTH = "both"


def _feature_command(
    ctx: typer.Context,
    operation: str,
    symbols: list[str] | None,
    timeframe: FeatureTimeframe,
    all_cached: bool = False,
    since: str | None = None,
) -> None:
    options: Options = ctx.obj
    engine = None
    try:
        if all_cached and symbols:
            raise ConfigurationError("--all-cached cannot be combined with --symbol")
        try:
            since_date = date.fromisoformat(since) if since is not None else None
        except ValueError as exc:
            raise ConfigurationError("--since must be an ISO date (YYYY-MM-DD)") from exc
        settings = _settings(options)
        if not database_status(settings.database_path)["up_to_date"]:
            raise DatabaseError(
                "Database requires initialization or upgrade; run traderadar db upgrade"
            )
        from traderadar.features.contracts import FeatureConfig
        from traderadar.features.service import FeatureService
        from traderadar.market.calendar import NYSECalendar

        engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
        service = FeatureService(
            lambda: session_scope(engine),
            NYSECalendar(),
            config=FeatureConfig(
                cmf_period=settings.feature_cmf_period,
                range_swing_length=settings.feature_range_swing_length,
                pivot_left=settings.feature_pivot_width,
                pivot_right=settings.feature_pivot_width,
                candidate_age=settings.feature_level_max_age,
            ),
            eligibility_settings={
                "min_price": settings.min_price,
                "min_average_volume": settings.min_average_volume,
                "min_history_sessions": settings.min_history_sessions,
                "exclude_leveraged_inverse_etfs": settings.exclude_leveraged_inverse_etfs,
            },
        )
        if operation == "compute":
            result = service.compute(
                symbols, all_cached=all_cached, since=since_date, timeframe=timeframe.value
            )
        else:
            result = service.status(symbols, timeframe=timeframe.value)
        _emit(options, result)
        if result.get("failed", 0):
            raise typer.Exit(code=1)
    except (TradeRadarError, ValueError, OSError) as exc:
        _fail(options, exc)
    finally:
        if engine is not None:
            engine.dispose()


@features_app.command("compute")
def features_compute(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol"),
    timeframe: FeatureTimeframe = typer.Option(FeatureTimeframe.DAILY, "--timeframe"),
    all_cached: bool = typer.Option(False, "--all-cached"),
    since: str | None = typer.Option(None, "--since", help="Materialize history from YYYY-MM-DD."),
) -> None:
    """Compute cached-bar indicators; default selection is active basic PASS securities."""
    _feature_command(ctx, "compute", symbol, timeframe, all_cached, since)


@features_app.command("status")
def features_status(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol"),
    timeframe: FeatureTimeframe = typer.Option(FeatureTimeframe.DAILY, "--timeframe"),
) -> None:
    """Read saved feature snapshots and report outdated inputs without provider calls."""
    _feature_command(ctx, "status", symbol, timeframe)
