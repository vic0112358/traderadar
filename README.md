# TradeRadar

TradeRadar is an offline-first market-analysis package. Milestones 1 and 2 supply
typed configuration, a working CLI, migrated security identities, public listings,
and incremental daily market-data caching. Screening, options, and monitoring
are future milestones.
The project provides analysis only and does not place broker orders.

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/).

```bash
# Keep uv's working caches and managed Python installs local to this project.
export UV_CACHE_DIR="$PWD/.traderadar/uv-cache"
export UV_PYTHON_INSTALL_DIR="$PWD/.traderadar/python"
uv sync --locked
uv run traderadar --help
uv run traderadar init
uv run traderadar db status
uv run traderadar db upgrade
uv run traderadar --format json db status
```

Run commands from the project directory. Runtime config, database, logs, cache,
and reports default to `.traderadar/`. Configurable paths must remain within the
selected project root; no runtime state is stored in `~/Library`. Defaults are `.traderadar/config.yaml` and
`.traderadar/traderadar.sqlite3`. Initialization and migration upgrades are
idempotent. An installed wheel includes its own defaults and migrations and can
initialize a fresh directory without this source tree.

Configuration resolves as **defaults < YAML < environment < CLI**. Global
options precede commands:

```bash
uv run traderadar --config .traderadar/config.yaml --format json init
uv run traderadar --database-path .traderadar/example.sqlite3 db upgrade
```

See [configuration](docs/configuration.md), [data model](docs/data-model.md),
[architecture](docs/architecture.md), and [roadmap](docs/roadmap.md). Timestamps use
ISO 8601 `America/New_York` values with explicit EDT/EST numeric offsets.

Development checks match CI:

```bash
uv run ruff check .
uv run mypy src/
uv run pytest
uv build
```

Tests run offline. CI also installs the built wheel into an isolated environment
and runs help, initialization, database status, and migration upgrades from a
fresh temporary directory.

Milestone 2 adds public listing updates and incremental daily market-data caching:

```bash
uv run traderadar db upgrade
uv run traderadar universe update
uv run traderadar data sync
uv run traderadar data sync --symbol AAPL --symbol SPY
uv run traderadar data sync --deep --symbol AAPL
uv run traderadar --format json cache status
```

Normal sync refreshes recent coverage for the broad universe (90 calendar days,
extending to 180 when needed), then requests two-year history for securities
passing basic eligibility. Unknown ETF classification adds a warning and does
not block an otherwise passing security. Cache status reports basic eligibility
separately from history readiness (250 completed sessions by default).
`--deep` requires explicit `--symbol` selection and bypasses eligibility.

See [ingestion and cache behavior](docs/ingestion.md). Repeated runs reuse cached
state and stage-specific refresh logs; failures remain visible and existing
history is retained.
Robinhood option observations and scheduling remain deferred.
