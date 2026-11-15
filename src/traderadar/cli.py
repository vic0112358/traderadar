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
from sqlalchemy.exc import SQLAlchemyError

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
scan_app = typer.Typer(no_args_is_help=True, help="Offline underlying setup screening.")
app.add_typer(scan_app, name="scan")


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
def upgrade(
    ctx: typer.Context,
    revision: str = typer.Option("head", "--revision", help="Target revision (default: head)."),
) -> None:
    """Apply packaged migrations to the configured database."""
    options: Options = ctx.obj
    try:
        settings = _settings(options)
        upgrade_database(settings.database_path, settings.busy_timeout_ms, revision)
        _emit(options, {"status": "upgraded", **database_status(settings.database_path)})
    except TradeRadarError as exc:
        _fail(options, exc)


def _market_service(settings: Settings) -> tuple[Any, Any]:
    """Build live adapters only for explicit market commands."""
    from traderadar.data_quality.storage import ArtifactStore
    from traderadar.ingestion import IngestionService
    from traderadar.market.calendar import NYSECalendar
    from traderadar.options.long_dated.wiring import build_gate
    from traderadar.providers.nasdaq import NasdaqTraderProvider
    from traderadar.providers.yahoo import YFinanceProvider

    if not database_status(settings.database_path)["up_to_date"]:
        raise DatabaseError(
            "Database requires initialization or upgrade; run traderadar db upgrade"
        )
    engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
    provider = YFinanceProvider(
        cache_dir=settings.data_dir / "yfinance-cache", calendar=NYSECalendar()
    )
    provider.artifacts = ArtifactStore(settings.data_dir / "diagnostics", project_root=Path.cwd())
    service = IngestionService(
        lambda: session_scope(engine),
        NasdaqTraderProvider(),
        provider,
        NYSECalendar(),
        option_gate=build_gate(settings, lambda: session_scope(engine)),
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
    generic: bool = False,
) -> None:
    options: Options = ctx.obj
    engine = None
    try:
        service, engine = _market_service(_settings(options))
        if generic:
            service.option_gate = None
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
    screens: Path | None = typer.Option(
        None,
        "--screens",
        help="Select the latest-date tickers union from a Robinhood screens TSV.",
    ),
    reconcile: bool = typer.Option(False, "--reconcile", help="Recheck full bootstrap history."),
    deep: bool = typer.Option(False, "--deep", help="Force deep history for selected symbols."),
    generic: bool = typer.Option(
        False,
        "--generic",
        help="Research/other-strategy history; bypass the long-call option gate.",
    ),
) -> None:
    """Download completed daily bars with incremental caching and per-symbol recovery."""
    if screens is not None and symbol:
        _fail(ctx.obj, ConfigurationError("--screens cannot be combined with --symbol"))
    if screens is not None:
        from traderadar.universe.screens import latest_screen_tickers

        try:
            symbol = latest_screen_tickers(screens)
        except (ValueError, OSError) as exc:
            _fail(ctx.obj, exc)
    if deep and not symbol:
        _fail(ctx.obj, ConfigurationError("--deep requires at least one --symbol"))
    _market_command(ctx, "sync", symbol, reconcile, deep, generic)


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
    option_gate: bool = False,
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
        from traderadar.features.service import FeatureService
        from traderadar.market.calendar import NYSECalendar

        engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
        from traderadar.options.long_dated.wiring import build_gate

        service = FeatureService(
            lambda: session_scope(engine),
            NYSECalendar(),
            config=_technical_config(settings),
            option_gate=build_gate(settings, lambda: session_scope(engine))
            if option_gate
            else None,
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
    option_gate: bool = typer.Option(
        False,
        "--option-gate",
        help="Apply the long-dated listed-option gate to the selection.",
    ),
) -> None:
    """Compute cached-bar indicators; default selection is active basic PASS securities."""
    _feature_command(ctx, "compute", symbol, timeframe, all_cached, since, option_gate)


@features_app.command("status")
def features_status(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol"),
    timeframe: FeatureTimeframe = typer.Option(FeatureTimeframe.DAILY, "--timeframe"),
    option_gate: bool = typer.Option(
        False,
        "--option-gate",
        help="Apply the long-dated listed-option gate to the selection.",
    ),
) -> None:
    """Read saved feature snapshots and report outdated inputs without provider calls."""
    _feature_command(ctx, "status", symbol, timeframe, option_gate=option_gate)


REPACK_REVISIONS = {
    "0010_compressed_payloads",
    "0011_drop_json_payloads",
    "0012_reversal_signal_rows",
}


@features_app.command("repack")
def features_repack(
    ctx: typer.Context,
    batch: int = typer.Option(2000, "--batch", min=1, help="Rows committed per batch."),
    dry_run: bool = typer.Option(False, "--dry-run", help="Report counts; write nothing."),
) -> None:
    """Compress legacy JSON snapshot payloads into payload_z; safe to re-run."""
    options: Options = ctx.obj
    engine = None
    try:
        settings = _settings(options)
        revision = database_status(settings.database_path)["revision"]
        if revision not in REPACK_REVISIONS:
            raise DatabaseError(
                "Database is older than revision 0010_compressed_payloads; "
                "run traderadar db upgrade --revision 0010_compressed_payloads first"
            )
        from traderadar.features.repack import repack_payloads

        engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
        result: dict[str, Any] = dict(
            repack_payloads(lambda: session_scope(engine), batch=batch, dry_run=dry_run)
        )
        if revision != "0010_compressed_payloads":
            result["note"] = "legacy payload column already dropped; nothing to repack"
        _emit(options, result)
    except (TradeRadarError, ValueError, OSError) as exc:
        _fail(options, exc)
    finally:
        if engine is not None:
            engine.dispose()


class ScanProfile(StrEnum):
    CORE = "core"
    TACTICAL = "tactical"
    ALL = "all"


def _technical_config(settings: Settings) -> Any:
    from traderadar.features.contracts import FeatureConfig

    return FeatureConfig(
        cmf_period=settings.feature_cmf_period,
        range_swing_length=settings.feature_range_swing_length,
        pivot_left=settings.feature_pivot_width,
        pivot_right=settings.feature_pivot_width,
        candidate_age=settings.feature_level_max_age,
        advance_close_count=settings.context_advance_close_count,
        advance_distance_pct=settings.context_advance_distance_pct,
        touch_band_pct=settings.context_touch_band_pct,
        episode_timeout_sessions=settings.context_episode_timeout_sessions,
        episode_retire_distance_pct=settings.context_episode_retire_distance_pct,
        reaction_sessions=settings.context_reaction_sessions,
        smc_equal_tolerance_atr=settings.smc_equal_tolerance_atr,
        timing_fresh_sessions=settings.timing_fresh_sessions,
        timing_max_extension_atr=settings.timing_max_extension_atr,
        breakout_buffer_pct=settings.long_call.breakout_buffer_pct,
    )


@scan_app.command("long-call")
def scan_long_call(
    ctx: typer.Context,
    symbol: list[str] | None = typer.Option(None, "--symbol"),
    screens: Path | None = typer.Option(
        None,
        "--screens",
        help="Use the latest-date tickers union from a Robinhood screens TSV as the universe.",
    ),
    option_gate: bool = typer.Option(
        False,
        "--option-gate",
        help="Require long-dated listed-option evidence (open interest, expiry, strikes).",
    ),
    profile: ScanProfile = typer.Option(ScanProfile.ALL, "--profile"),
    setup: list[str] | None = typer.Option(None, "--setup", help="Repeat exact setup IDs."),
    weekly_context: bool = typer.Option(False, "--weekly-context"),
    limit: int | None = typer.Option(None, "--limit", min=1, help="Display limit per score group."),
) -> None:
    """Rank six core/tactical technical setups from current saved features only."""
    options: Options = ctx.obj
    engine = None
    try:
        from traderadar.market.calendar import NYSECalendar
        from traderadar.strategies.contracts import SetupType
        from traderadar.strategies.service import LongCallScanService
        from traderadar.universe.screens import latest_screen_tickers

        if screens is not None and symbol:
            raise ConfigurationError("--screens cannot be combined with --symbol")
        if screens is not None:
            symbol = latest_screen_tickers(screens)
        if setup:
            try:
                choices = [SetupType(value.upper()) for value in setup]
            except ValueError as exc:
                raise ConfigurationError(
                    "Unknown --setup; only the six core/tactical setups exist"
                ) from exc
            if profile != ScanProfile.ALL and any(
                not value.value.startswith(profile.value.upper() + "_") for value in choices
            ):
                raise ConfigurationError("--setup conflicts with --profile")
        settings = _settings(options)
        if setup and any(value not in settings.long_call.enabled_setups for value in choices):
            raise ConfigurationError("--setup is disabled in long_call.enabled_setups")
        if not database_status(settings.database_path)["up_to_date"]:
            raise DatabaseError(
                "Database requires initialization or upgrade; run traderadar db upgrade"
            )
        engine = create_db_engine(settings.database_path, settings.busy_timeout_ms)
        from traderadar.options.long_dated.wiring import build_gate

        service = LongCallScanService(
            lambda: session_scope(engine),
            NYSECalendar(),
            config=settings.long_call,
            option_gate=build_gate(settings, lambda: session_scope(engine))
            if option_gate
            else None,
            feature_config=_technical_config(settings),
            eligibility_settings={
                "min_price": settings.min_price,
                "min_average_volume": settings.min_average_volume,
                "min_history_sessions": settings.min_history_sessions,
                "exclude_leveraged_inverse_etfs": settings.exclude_leveraged_inverse_etfs,
            },
        )
        report = service.scan(
            symbol, weekly_context=weekly_context, limit=limit, profile=profile.value, setups=setup
        )
        payload = report.model_dump(mode="json")
        from traderadar.quant_cli import capture_scan

        manifest = capture_scan(settings, report)
        payload["scan_id"] = manifest.scan_id
        from traderadar.watches.cli import consume_scan

        payload["watches"] = consume_scan(settings, report)
        if options.output_format == OutputFormat.JSON:
            _emit(options, payload)
        else:
            typer.echo(f"Scan ID: {manifest.scan_id}")
            typer.echo(f"Watches: {payload['watches']}")
            typer.echo(
                f"Session: {report.expected_session} | Technical screening; news/options unassessed"
            )
            typer.echo(
                f"Evaluated: {report.evaluated} | Saved: {report.persisted} "
                f"| Reused: {report.reused}"
            )
            for group, candidates in report.ranked_candidates.items():
                typer.echo(f"\n{group}")
                for candidate in candidates:
                    score = candidate.score
                    points = (
                        f"{score.earned_points:.1f}/{score.configured_max:g} "
                        f"coverage {score.coverage:.0%}"
                        if score
                        else "unscored"
                    )
                    typer.echo(
                        f"{candidate.symbol} {candidate.setup.value} "
                        f"{candidate.state.value} {candidate.phase or 'UNKNOWN'} {points}"
                    )
                    from traderadar.strategies.scoring import ranking_score

                    adjusted = ranking_score(score)
                    typer.echo(
                        f"  Ranking score: {adjusted:.1f}/100"
                        if adjusted is not None
                        else "  Ranking score: unavailable (incomplete evidence)"
                    )
                    typer.echo(f"  ID: {candidate.candidate_id}")
                    if candidate.target_period is not None:
                        typer.echo(
                            f"  EMA{candidate.target_period}: {candidate.target_ema} "
                            f"| Distance: {candidate.distance_pct}%"
                        )
                    missing = [key for key, value in candidate.confirmation.items() if not value]
                    if missing:
                        typer.echo("  Missing confirmation: " + ", ".join(missing))
                    if candidate.thesis is not None:
                        target = candidate.thesis.selected_target
                        typer.echo(
                            f"  Target: {target.price if target else 'unknown'} "
                            f"| Invalidation: {candidate.thesis.invalidation_price}"
                        )
                    if candidate.warnings:
                        typer.echo("  Warnings: " + "; ".join(candidate.warnings))
            typer.echo(f"\nAssessment counts: {report.counts}")
            if symbol:
                for assessment in report.assessments:
                    if assessment.state.value in ("NOT_EVALUABLE", "NO_SETUP"):
                        typer.echo(
                            f"{assessment.symbol} {assessment.setup.value} "
                            f"{assessment.state.value}: " + "; ".join(assessment.reasons)
                        )
            for error in report.errors:
                typer.echo(f"Error: {error}", err=True)
        if report.errors:
            raise typer.Exit(code=1)
    except (TradeRadarError, ValueError, OSError, SQLAlchemyError) as exc:
        _fail(options, exc)
    finally:
        if engine is not None:
            engine.dispose()


def _git_root() -> Path:
    import subprocess

    result = subprocess.run(
        ["git", "rev-parse", "--show-toplevel"], capture_output=True, text=True, check=False
    )
    if result.returncode != 0:
        raise ConfigurationError("Not inside a git repository; run traderadar in the repository")
    return Path(result.stdout.strip())


@app.command("publish")
def publish(
    ctx: typer.Context,
    scan_id: str = typer.Option(..., "--scan-id", help="Saved scan to publish."),
    build_dir: Path | None = typer.Option(
        None, "--build-dir", help="Local build directory (default <data_dir>/publish/<scan_id>)."
    ),
    no_push: bool = typer.Option(
        False, "--no-push", help="Render locally only; do not touch gh-pages."
    ),
    label: str | None = typer.Option(
        None, "--label", help="Publish to days/<day>-<label> so several scans can share a day."
    ),
) -> None:
    """Render a saved scan and publish it to the gh-pages branch."""
    options: Options = ctx.obj
    try:
        from traderadar.publish.git import PublishError
        from traderadar.publish.service import publish_scan

        try:
            settings = _settings(options)
            target = build_dir or settings.data_dir / "publish" / scan_id
            result = publish_scan(
                settings, scan_id, target, push=not no_push, repo=_git_root(), label=label
            )
        except PublishError as exc:
            raise OSError(str(exc)) from exc
        _emit(
            options,
            {
                "day": result.day,
                "rows": result.rows,
                "charts": result.charts,
                "commit": result.commit,
                "build_dir": str(result.build_dir),
            },
        )
    except (TradeRadarError, ValueError, OSError, SQLAlchemyError) as exc:
        _fail(options, exc)


# Registration is pure: all storage/provider construction stays inside commands.
from traderadar.quant_cli import register_quant_commands  # noqa: E402

register_quant_commands(app, data_app)

from traderadar.watches.cli import register_watch_commands  # noqa: E402

register_watch_commands(app)

from traderadar.reversal.cli import reversal_app  # noqa: E402

app.add_typer(reversal_app, name="reversal")
