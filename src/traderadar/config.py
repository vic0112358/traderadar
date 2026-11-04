"""Validated defaults < YAML < environment < explicit arguments configuration."""

import os
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError

from traderadar.errors import ConfigurationError


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_root: Path
    data_dir: Path
    database_path: Path
    timezone: str = "America/New_York"
    busy_timeout_ms: int = Field(default=5000, ge=1, le=120000)


def _read_yaml(path: Path) -> dict[str, Any]:
    try:
        raw = yaml.safe_load(path.read_text(encoding="utf-8"))
        if raw is None:
            return {}
        if not isinstance(raw, dict) or not all(isinstance(k, str) for k in raw):
            raise ConfigurationError("Configuration must be a YAML mapping")
        return raw
    except (OSError, UnicodeError, yaml.YAMLError) as exc:
        raise ConfigurationError(f"Cannot read configuration {path}: {exc}") from exc


def load_settings(
    config_path: Path | None = None,
    *,
    project_root: Path | None = None,
    data_dir: Path | None = None,
    database_path: Path | None = None,
    environ: Mapping[str, str] | None = None,
) -> Settings:
    root = (project_root or Path.cwd()).resolve()
    values: dict[str, Any] = yaml.safe_load(
        files("traderadar").joinpath("defaults/config.yaml").read_text(encoding="utf-8")
    )
    values.update(data_dir=root / ".traderadar")
    path = config_path or root / ".traderadar/config.yaml"
    if config_path is not None or path.exists():
        path = path.resolve()
        if not path.is_relative_to(root):
            raise ConfigurationError(f"config_path must remain inside project root {root}")
        configured = _read_yaml(path)
        try:
            for key in ("data_dir", "database_path"):
                if key in configured:
                    configured[key] = path.parent / Path(configured[key])
        except (TypeError, ValueError) as exc:
            raise ConfigurationError(str(exc)) from exc
        values.update(configured)
    env = os.environ if environ is None else environ
    for key in ("data_dir", "database_path", "timezone", "busy_timeout_ms"):
        if (value := env.get(f"TRADERADAR_{key.upper()}")) is not None:
            values[key] = value
    if data_dir is not None:
        values["data_dir"] = data_dir
    if database_path is not None:
        values["database_path"] = database_path
    values["project_root"] = root
    try:
        for key in ("data_dir", "database_path"):
            if key == "database_path" and key not in values:
                values[key] = Path(values["data_dir"]) / "traderadar.sqlite3"
            candidate = Path(values[key])
            values[key] = (root / candidate).resolve()
            if not values[key].is_relative_to(root):
                raise ConfigurationError(f"{key} must remain inside project root {root}")
        settings = Settings.model_validate(values)
        if settings.timezone != "America/New_York":
            raise ConfigurationError("timezone must be America/New_York")
        return settings
    except (ValidationError, TypeError, ValueError) as exc:
        raise ConfigurationError(str(exc)) from exc
