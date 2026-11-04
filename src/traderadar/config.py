"""Validated defaults < YAML < environment < explicit arguments configuration."""

import json
import os
from collections.abc import Mapping
from importlib.resources import files
from pathlib import Path
from typing import Any, Self

import yaml
from pydantic import BaseModel, ConfigDict, Field, ValidationError, model_validator

from traderadar.errors import ConfigurationError
from traderadar.options.long_dated.contracts import LongDatedPolicy
from traderadar.strategies.config import LongCallConfig


class Settings(BaseModel):
    model_config = ConfigDict(extra="forbid")
    project_root: Path
    data_dir: Path
    database_path: Path
    timezone: str = "America/New_York"
    busy_timeout_ms: int = Field(default=5000, ge=1, le=120000)
    bootstrap_years: int = Field(default=2, ge=2, le=20)
    batch_size: int = Field(default=50, ge=1, le=200)
    overlap_days: int = Field(default=10, ge=1, le=60)
    retry_attempts: int = Field(default=3, ge=1, le=5)
    retry_backoff_seconds: float = Field(default=1.0, ge=0, le=60)
    reconciliation_days: int = Field(default=30, ge=1, le=365)
    refresh_ttl_seconds: int = Field(default=3600, ge=0, le=86400)
    min_price: float = Field(default=10, ge=0, allow_inf_nan=False)
    min_average_volume: int = Field(default=1_000_000, ge=0)
    min_history_sessions: int = Field(default=250, ge=30, le=1000)
    recent_window_days: int = Field(default=90, ge=45, le=365)
    recent_extension_days: int = Field(default=180, ge=45, le=730)
    exclude_leveraged_inverse_etfs: bool = True
    feature_cmf_period: int = Field(default=20, ge=2, le=252)
    feature_range_swing_length: int = Field(default=50, ge=10, le=250)
    feature_pivot_width: int = Field(default=5, ge=1, le=50)
    feature_level_max_age: int = Field(default=252, ge=1, le=1000)
    context_advance_close_count: int = Field(default=3, ge=1, le=20)
    context_advance_distance_pct: float = Field(default=5, gt=0, allow_inf_nan=False)
    context_touch_band_pct: float = Field(default=0.5, ge=0, lt=10, allow_inf_nan=False)
    context_episode_timeout_sessions: int = Field(default=60, ge=1, le=1000)
    context_episode_retire_distance_pct: float = Field(default=2, gt=0, lt=100, allow_inf_nan=False)
    context_reaction_sessions: int = Field(default=3, ge=0, le=60)
    smc_equal_tolerance_atr: float = Field(default=0.1, ge=0, le=2, allow_inf_nan=False)
    timing_fresh_sessions: int = Field(default=2, ge=0, le=20)
    timing_max_extension_atr: float = Field(default=1, gt=0, allow_inf_nan=False)
    long_call: LongCallConfig = Field(default_factory=LongCallConfig)
    long_dated_options: LongDatedPolicy = Field(default_factory=LongDatedPolicy)

    @model_validator(mode="after")
    def check_recent_window(self) -> Self:
        if self.recent_extension_days < self.recent_window_days:
            raise ValueError("recent_extension_days must be >= recent_window_days")
        return self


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
    for key in (
        "data_dir",
        "database_path",
        "timezone",
        "busy_timeout_ms",
        "bootstrap_years",
        "batch_size",
        "overlap_days",
        "retry_attempts",
        "retry_backoff_seconds",
        "reconciliation_days",
        "refresh_ttl_seconds",
        "min_price",
        "min_average_volume",
        "min_history_sessions",
        "recent_window_days",
        "recent_extension_days",
        "exclude_leveraged_inverse_etfs",
        "feature_cmf_period",
        "feature_pivot_width",
        "feature_range_swing_length",
        "feature_level_max_age",
        "context_advance_close_count",
        "context_advance_distance_pct",
        "context_touch_band_pct",
        "context_episode_timeout_sessions",
        "context_episode_retire_distance_pct",
        "context_reaction_sessions",
        "smc_equal_tolerance_atr",
        "timing_fresh_sessions",
        "timing_max_extension_atr",
        "long_call",
        "long_dated_options",
    ):
        if (value := env.get(f"TRADERADAR_{key.upper()}")) is not None:
            if key in {"long_call", "long_dated_options"}:
                try:
                    values[key] = json.loads(value)
                except json.JSONDecodeError as exc:
                    raise ConfigurationError(
                        f"TRADERADAR_{key.upper()} must be a JSON object"
                    ) from exc
            else:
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
