"""Side-effect-free CLI discovery with explicit initialization and migration commands."""

import json
import os
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from typing import Any

import typer
import yaml

from traderadar import __version__
from traderadar.config import Settings, load_settings
from traderadar.db.database import database_status, upgrade_database
from traderadar.errors import ConfigurationError, TradeRadarError

app = typer.Typer(no_args_is_help=True, help="TradeRadar market analysis foundation.")
db_app = typer.Typer(no_args_is_help=True, help="Inspect and upgrade the local database.")
app.add_typer(db_app, name="db")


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
        typer.echo(json.dumps(payload))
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
