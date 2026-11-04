# TradeRadar

TradeRadar is an offline-first market-analysis package for US-listed stocks and
ETFs. Milestones 1 and revised 2 are implemented: typed configuration, Typer CLI,
SQLite migrations, security identities, public listings, staged daily-price
caching, and persisted basic-eligibility assessments. It provides analysis only
and does not place broker orders.

Milestone 3 is next: shared technical indicators and per-feature readiness.
Strategy screening, options, recommendation tracking and scheduling come later.

## Setup

Requires Python 3.12+ and [uv](https://docs.astral.sh/uv/). Run from this repository:

```bash
# Keep uv cache and managed Python downloads inside the project too.
export UV_CACHE_DIR="$PWD/.traderadar/uv-cache"
export UV_PYTHON_INSTALL_DIR="$PWD/.traderadar/python"
uv sync --locked
uv run traderadar --help
uv run traderadar init
uv run traderadar --format json db status
```

For an existing database, run `uv run traderadar db upgrade` after updating the
package. Initialization and upgrades preserve existing records and are idempotent.

Runtime configuration and the database default to `.traderadar/config.yaml` and
`.traderadar/traderadar.sqlite3`. Runtime paths must remain inside the selected
project root; no runtime state is stored in `~/Library`. Timestamps are readable
New York ISO 8601 values with seasonal EDT/EST numeric offsets.

Configuration precedence is **defaults < YAML < environment < CLI**. Global
options precede commands. For example:

```bash
uv run traderadar --config .traderadar/config.yaml --format json db status
```

## Staged market-data workflow

```bash
uv run traderadar universe update
uv run traderadar data sync --symbol AAPL --symbol SPY
uv run traderadar --format json cache status --symbol AAPL --symbol SPY
```

Omit `--symbol` to sync the broad universe. A broad run makes many provider requests
and can take substantial time. The universe includes supported common stocks,
recognized ADRs and ETFs; test issues, warrants, preferred shares and other
unsupported instruments are excluded. Price and volume do not prune this list.

Normal sync obtains recent coverage (90 calendar days, extending at most to 180
when needed), assesses basic eligibility, and requests two years of history where
available for passing securities. Failing or unresolved securities retain recent
coverage and are reassessed on later runs. Existing deeper data is never deleted
when eligibility changes. Retries, freshness and reconciliation are stage-aware.

| Result | What it means |
|---|---|
| Basic eligibility | PASS/FAIL/UNKNOWN from recent price, 30-session average volume and security/ETF rules |
| History readiness | MISSING/INCOMPLETE/STALE/READY from coverage, gaps, freshness and a configurable minimum (250 sessions default) |
| Feature readiness — planned in Milestone 3 | Whether each indicator has valid inputs and sufficient warm-up |

Basic defaults require latest completed raw close above $10 and 30-session average
volume above 1 million. Confirmed leveraged/inverse ETFs are excluded by default.
Unknown ETF classification is a warning and permits deep history when the other
checks pass. Missing required price/volume observations remain unresolved.

A passing security can still have insufficient long-term history. A recent-only
security may eventually support short-window indicators while EMA200 remains
unavailable. Neither basic PASS nor history READY is a trade recommendation.

## Manual deep-history override

```bash
# Bypass basic eligibility; reuse sufficiently fresh cached history.
uv run traderadar data sync --deep --symbol SPY
# Also force a live reconciliation of recent and deep history.
uv run traderadar data sync --deep --symbol SPY --reconcile
```

`--deep` requires explicit symbol selection. It bypasses eligibility, while
`--reconcile` forces rechecking cached data. Failures retain prior observations;
price corrections preserve revision history. Robinhood option observations and
cron integration remain deferred.

## Next: Milestone 3

The shared engine will calculate EMA/slopes/distances, RSI/StochRSI, ATR,
volume/relative volume and volatility from cached completed sessions. It will
report readiness per feature, preserve versioned snapshots, and recompute affected
outputs after corrected bars. It will operate offline and leave basic eligibility
unchanged. `features compute` is planned and is not implemented yet.

See [the revised Milestone 3 scope](docs/milestone-3.md) for deliverables,
adjustment/warm-up decisions and acceptance checks.

## Documentation and validation

See [configuration](docs/configuration.md), [data model](docs/data-model.md),
[ingestion](docs/ingestion.md), [architecture](docs/architecture.md), and
[roadmap](docs/roadmap.md).

```bash
uv run ruff check .
uv run mypy src/
uv run pytest
uv build
```

Tests use offline fixtures and mocks. CI also builds the package and exercises its
installed CLI and packaged migrations outside the source tree.
