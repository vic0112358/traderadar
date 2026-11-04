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
| `bootstrap_years` | 2 | Initial/reconciliation history (minimum 2) |
| `batch_size` | 50 | Symbols grouped per request (maximum 200) |
| `overlap_days` | 10 | Calendar-day overlap for incremental corrections |
| `retry_attempts` | 3 | Bounded attempts per failed request/symbol |
| `retry_backoff_seconds` | 1 | Initial exponential retry delay |
| `reconciliation_days` | 30 | Interval for deeper history checks |
| `refresh_ttl_seconds` | 3600 | Fresh-success cooldown; failed work retries |

Live commands require `db upgrade` before using an older database. Partial sync
failures return exit code 1 with successful symbols retained in the summary.

Eligibility settings (do not restrict downloads): `min_price` defaults to 10,
`min_average_volume` to 1000000 (30-session average), `min_history_sessions` to
30 (minimum 30), and `exclude_leveraged_inverse_etfs` to true. Unknown ETF leverage
classification is explicit; when exclusion is enabled it cannot be treated as
confirmed unleveraged. The same `TRADERADAR_` environment convention applies.
