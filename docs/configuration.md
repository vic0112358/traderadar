# Configuration

The effective configuration merges, in order:

1. Packaged defaults.
2. Existing YAML selected with `--config`, or `.traderadar/config.yaml` under the
   project root when present. An explicitly selected missing file is an error.
3. `TRADERADAR_` environment variables.
4. Explicit global CLI options.

The current directory is the default project root. Runtime paths default to
`<project-root>/.traderadar/`; configured subfolders may be elsewhere beneath the
selected project root, but cannot leave it. Relative YAML paths resolve against the YAML file's directory; relative
environment and CLI paths resolve against the project root. Configuration validation must
reject paths escaping the project root, including traversal and symlinks.

| YAML key | Environment variable | CLI override | Default |
|---|---|---|---|
| `data_dir` | `TRADERADAR_DATA_DIR` | `--data-dir` | `.traderadar` |
| `database_path` | `TRADERADAR_DATABASE_PATH` | `--database-path` | `.traderadar/traderadar.sqlite3` |
| `busy_timeout_ms` | `TRADERADAR_BUSY_TIMEOUT_MS` | — | `5000` |
| `timezone` | `TRADERADAR_TIMEZONE` | — | `America/New_York` (fixed) |

Example YAML:

```yaml
data_dir: .
database_path: traderadar.sqlite3
busy_timeout_ms: 5000
timezone: America/New_York
```

`traderadar init` creates the runtime directory/configuration and applies database
migrations. Existing user configuration is preserved. Custom `--data-dir` places
the generated configuration in that directory. `db upgrade` applies
packaged Alembic migrations; `db status` reports initialization and revision
state. `--format json` selects machine-readable results. Global options must
precede `init` or `db`.

Persist timestamps as timezone-aware ISO 8601 strings in `America/New_York`:
`2026-07-01T12:00:00-04:00` and `2026-01-01T12:00:00-05:00`. Keep market dates
separate, and compare aware instants rather than offset timestamp strings. See
[the foundation decision](decisions/0001-foundation-boundaries.md).

Set `UV_CACHE_DIR` and `UV_PYTHON_INSTALL_DIR` beneath `.traderadar/` when invoking
uv to keep its cache/download state local too; these are uv settings, not
TradeRadar configuration keys. Cron and other scheduling integration are deferred.

JSON `db status` reports `database_path`, `exists`, `revision`, `head`, and
`up_to_date`. Initialization adds `status: initialized` and `config_path`;
upgrades add `status: upgraded`. Errors report `error` and `error_type` on JSON stdout. Configuration errors return
exit code 2; storage/database errors return exit code 1. Text errors go to stderr.
Successful JSON stdout is intended for automation and contains no text diagnostics.

## Daily ingestion settings

These flat YAML keys also support `TRADERADAR_<UPPERCASE_KEY>` overrides:

| Key | Default | Purpose |
|---|---:|---|
| `bootstrap_years` | 2 | Deep history for PASS/explicitly overridden symbols (minimum 2) |
| `recent_window_days` | 90 | Initial recent calendar-day window (45–365) |
| `recent_extension_days` | 180 | Maximum recent extension (45–730; at least initial window) |
| `min_history_sessions` | 250 | Readiness minimum completed sessions (30–1000), separate from basic checks |
| `batch_size` | 50 | Symbols grouped per request (maximum 200) |
| `overlap_days` | 10 | Calendar-day overlap for incremental corrections |
| `retry_attempts` | 3 | Bounded attempts per failed request/symbol |
| `retry_backoff_seconds` | 1 | Initial exponential retry delay |
| `reconciliation_days` | 30 | Interval for deeper history checks |
| `refresh_ttl_seconds` | 3600 | Fresh-success cooldown; failed work retries |

Live commands require `db upgrade` before using an older database. Partial sync
failures return exit code 1 with successful symbols retained in the summary.

Basic eligibility controls normal deep downloads; recent coverage remains broad.
`min_price` defaults to 10 and `min_average_volume` to 1000000, using the last 30
completed exchange sessions. `exclude_leveraged_inverse_etfs` defaults to true:
confirmed leveraged/inverse ETFs fail, while unknown classification adds a warning
and permits PASS when the price, volume and recent-data checks pass.
`min_history_sessions` controls history readiness independently and does not
raise the basic 30-session requirement. The same `TRADERADAR_` environment
convention applies.

`data sync --deep --symbol SYMBOL` forces deep history for selected symbols,
bypassing basic eligibility; `--deep` without selection is rejected.
`--reconcile` rechecks deep history only for PASS or explicitly overridden symbols.
Refresh TTL, failure retry and reconciliation decisions are stage-aware.

## Technical feature settings

Feature calculations are offline. These keys also accept the corresponding
`TRADERADAR_` environment overrides:

| Key | Default | Purpose |
|---|---:|---|
| `feature_cmf_period` | 20 | CMF lookback in daily or weekly bars (2–252) |
| `feature_range_swing_length` | 50 | Separate trailing dealing-range swing length (10–250 bars) |
| `feature_pivot_width` | 5 | Bars on each side of a confirmed swing (1–50) |
| `feature_level_max_age` | 252 | Pivot candidate lifetime in selected-timeframe bars (1–1000) |

Price calculations use provider split-adjusted OHLC without dividend adjustments.
MACD uses (12,26,9); RSI/ATR use 14; StochRSI uses (14,14,3,3). Standalone
EMA20/50/100/200 and associated trend/location metrics apply only to daily bars.
Weekly MACD retains its internal EMA smoothing. Period levels use completed
calendar weeks/months, rather than rolling approximations.

## Milestone 4 scan configuration

`long_call` is a validated YAML mapping. Example:

```yaml
long_call:
  enabled_setups:
    - CORE_EMA20_PULLBACK
    - CORE_EMA50_PULLBACK
    - TACTICAL_VOLUME_BREAKOUT
    - TACTICAL_EMA50_FIRST_BOUNCE
    - TACTICAL_EMA100_BOUNCE
    - TACTICAL_EMA200_BOUNCE
  min_relative_volume: 1.5
  breakout_buffer_pct: 0.5
  cross_max_age: 5
```

`TRADERADAR_LONG_CALL` accepts a JSON object replacing the YAML mapping; omitted
keys use validated defaults. Unknown keys and unsupported setup/seed policies
are rejected. Core/breakout score bucket weights are configurable but must total
80; 20 points remain deferred for news. Default weights are location15, trend10,
momentum10, participation5, SMC20 and freshness20. Numerical defaults are uncalibrated.
Core and tactical profiles have distinct score contracts and ranking groups.

Shared daily feature context has separate flat YAML/env settings:

| Key | Default | Meaning |
|---|---:|---|
| `context_advance_close_count` | 3 | Consecutive qualifying closes to arm an EMA episode |
| `context_advance_distance_pct` | 5 | Close distance above target EMA for arming |
| `context_touch_band_pct` | 0.5 | EMA band used for candle intersection |
| `context_episode_timeout_sessions` | 60 | Maximum armed episode age |
| `context_episode_retire_distance_pct` | 2 | Close distance below EMA that retires the episode |
| `context_reaction_sessions` | 3 | Reaction window after a touch cluster starts |

Settings are included in feature fingerprints. Recompute features after changing
context configuration; scan never silently recalculates them. Context uses dated
daily EMA50/100/200 and is omitted from weekly calculations. First EMA50 bounce
requires the first cluster; EMA100/200 bounces allow later clusters.

The timing revision adds `smc_equal_tolerance_atr` (0.1),
`timing_fresh_sessions` (2) and `timing_max_extension_atr` (1.0) for saved
feature phases. `long_call.freshness_max_age` and
`long_call.freshness_max_extension_atr` control scanner eligibility; the scanner
reclassifies saved reversal phases when these strategy limits differ.


### Milestone4 diversified scoring and recommendation gate

`long_call.max_52week_drawdown_pct` defaults to40 (positive, at most100).
The complete trailing52-calendar-week daily window must be available and valid.
Drawdown at/above the limit fails recommendation eligibility; incomplete history
is unknown. This does not modify basic eligibility or staged downloads.

Default momentum10 now consists of StochRSI5, RSI2 and MACD3. RSI uses strict
increases over two candles plus inclusive40–65. MACD uses two consecutive histogram
increases plus a bullish signal crossover in the latesttwo candles (age0/1).
Pullback location15 includes EMA proximity6, approach2, aboveEMA2 and BB5.
Bands use20 close observations and2 population standard deviations; no extra
points are awarded from weekly indicators. Breakout location remains independent.


## Early long-dated call gate

`long_dated_options` configures the default pre-history/indicator filter. Defaults:
`min_days:365` (strictly greater), `min_open_interest:100`, strike ratios0.5–1.25,
`max_expiries:4`, inventory TTL604800 seconds, chain TTL86400 seconds and UNKNOWN
retry900 seconds. Override via YAML or JSON `TRADERADAR_LONG_DATED_OPTIONS`.
See [gate behavior and explicit research overrides](long-dated-eligibility.md).
