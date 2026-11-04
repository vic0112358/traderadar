# TradeRadar

TradeRadar is an offline-first market-analysis package. Milestone 1 supplies typed
configuration, a working CLI, and migrated SQLite storage for security identities.
Market-data ingestion, screening, options, and monitoring are future milestones.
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
