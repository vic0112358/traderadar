# TradeRadar

TradeRadar is an offline-first market-analysis package for US-listed stocks and
ETFs. Milestones 1, revised 2, 3 and 4 are implemented: typed configuration, Typer CLI,
SQLite migrations, security identities, public listings, staged daily-price
caching, persisted basic-eligibility assessments, and offline daily/weekly technical
features. It provides analysis only and does not place broker orders.

Milestone 3 adds shared technical indicators and per-feature readiness.
Options, recommendation tracking and scheduling come later.
[Milestone 4](docs/milestone-4.md) adds core EMA20/EMA50 pullbacks and tactical
volume breakouts, first EMA50 bounces and EMA100/EMA200 bounces.
Shock Recovery (C) is deferred until news and LLM sentiment intelligence.

## Repository

Pushes go to `vic0112358/traderadar`. Set `origin` to the `github-vic0112358`
SSH alias before pushing:

```bash
git remote set-url origin git@github-vic0112358:vic0112358/traderadar.git
```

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
| Feature readiness — Milestone 3 | Whether each indicator has valid inputs and sufficient warm-up |

Basic defaults require latest completed raw close above $10 and 30-session average
volume above 1 million. Confirmed leveraged/inverse ETFs are excluded by default.
Unknown ETF classification is a warning and permits deep history when the other
checks pass. Missing required price/volume observations remain unresolved.

A passing security can still have insufficient long-term history. A recent-only
security can support short-window indicators while EMA200 remains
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

## Technical features — Milestone 3

The shared engine calculates EMA/slopes/distances, RSI/StochRSI, MACD(12,26,9), ATR,
volume/relative volume, CMF, volatility, previous week/month highs/lows, confirmed-pivot
support/resistance and premium/discount/equilibrium from cached completed sessions.
It supports daily and weekly charts, using completed weekly candles aggregated
from cached daily bars. Standalone EMA trend/location metrics are daily-only;
weekly MACD still uses EMA smoothing internally. It reports readiness per feature
and timeframe, preserves versioned snapshots, and recomputes affected
outputs after corrected bars. It operates offline and leaves basic eligibility
unchanged. Run the database upgrade before using these commands:

```bash
uv run traderadar db upgrade
uv run traderadar features compute --symbol AAPL --symbol SPY --timeframe both
uv run traderadar --format json features status --symbol AAPL --timeframe both
# Default selection: active basic PASS securities; daily by default.
uv run traderadar features compute --timeframe both
# Historical materialization, with preceding calculation history retained.
uv run traderadar features compute --symbol AAPL --since 2026-01-01
```

Use `--all-cached` to calculate partial features for other active cached securities.
Prices are split-adjusted without dividend adjustments, matching the selected chart
setting. Weekly candles must cover complete exchange weeks. Default runs save the
latest snapshot; unchanged runs reuse results, while corrections retain audit rows.
A numerical feature may be available but still carry a seed-maturity warning.
Premium/discount zones use a separate 50-bar trailing swing range; local pivot
support/resistance candidates retain five-bar confirmation on each side. The
shaded order-block support zones from LuxAlgo are not implemented.

See [the revised Milestone 3 scope](docs/milestone-3.md) for deliverables,
adjustment/warm-up decisions and acceptance checks.
The [Milestone 3 implementation plan](plans/milestone_3_implementation.md) lists
all indicators, exact calculation conventions, storage behavior and implementation tasks.

## Underlying setup scanner — Milestone 4

```bash
uv run traderadar db upgrade
# Refresh prices explicitly if stale, then compute the new feature version.
uv run traderadar data sync --symbol AAPL --symbol SPY
uv run traderadar features compute --symbol AAPL --symbol SPY --timeframe both
uv run traderadar --format json scan long-call --symbol AAPL --symbol SPY --weekly-context
uv run traderadar scan long-call --profile core --limit 25
```

Default scans use current basic PASS securities and saved current feature
observations. They never fetch data or recompute indicators. Missing, stale or
outdated data yields explained NOT_EVALUABLE assessments. `--profile` selects
core/tactical/all; repeated `--setup` selects exact enabled IDs.

Timing-heavy technical scores have a configured maximum80: SMC20, entry
freshness20, EMA location15, trend10, momentum10 and participation5. News20
remains deferred; coverage and component evidence accompany every score.
Momentum10 is split into StochRSI5, RSI2 and MACD3. Pullback location15
includes EMA10 and Bollinger rejection/follow-through5; breakouts retain their
setup-specific location rules. Recommendations require complete52-week daily
history and drawdown strictly below40% from its highest high. This gate follows
the existing basic/history filters and does not affect universe membership or downloads.
Older or extended rebounds remain developing watch candidates and rank after
fresh reversals. Normalized technical scores are not the full100-point score. Rankings are separate per profile/score contract.
TECHNICAL_CONFIRMATION is not actual call ENTRY READY. Target/invalidation thesis
drafts retain provenance and unknown timing. Offline option/scenario pricing and paper
tracking are available through the shadow research commands described below; the live
bridge remains deferred. Candidate IDs identify stable setup streams, not trades.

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


Freshness-adjusted ranking (FRESHNESS_MULTIPLIER_V1): retain the original
technical score out of80. With default category weights, quality=100 times
nonfreshness earned points/60; ranking=quality times(0.40+0.60 times freshness/20).
Actual category maxima support configured weights. Ranking is unavailable for
incomplete component evidence; phase, confirmation and coverage remain ordering
priorities. This changes ordering, not setup detection or historical observations.
The top20 summary CSV exposes original points, new ranking out of100 and old rank;
component exports retain categories. Ranking values are not success probabilities.

Offline quant tools now include data-quality evidence, immutable scan exports,
underlying outcomes and validation, shadow technical context, imported option
scenarios, paper recommendations and separate portfolio selection. See the
[quant research guide](docs/quant-research.md) for commands, JSON input examples,
identifiers and limitations. These shadow and paper tools preserve the existing
screening baseline; they do not establish predictive edge or live option coverage.
The [implementation program](plans/quant_research_implementation_plan.md) records
the broader research goals and remaining production integrations.


Milestone 5 automatic monitoring is implemented. Qualifying current scans create
seven-calendar-day watches without resetting their original expiry.

```bash
uv run traderadar watch list
uv run traderadar watch update
uv run traderadar watch show 1
uv run traderadar watch alerts
```

See [watch lifecycle and local alerts](docs/milestone-5.md). Technical confirmation
is not option-entry readiness. Updates use cached data; scheduling remains manual.


Milestone 6 adds the [local option observation bridge](docs/robinhood-bridge.md),
separate long-call/PCS contract rankings and multi-year paper observations. Core
calls prefer the farthest viable observed expiry, ideally at least two calendar
years, with a0.60–0.75 delta scoring preference. See [commands and limitations](docs/milestone-6.md).

```bash
uv run traderadar options request --watch-id 1
uv run traderadar options bridge-status
uv run traderadar options import-response --file .traderadar/bridge/responses/response.json
```

The external Claude Desktop/Robinhood MCP producer remains user-managed; TradeRadar
does not install schedules, call the broker or execute orders.


The [early long-dated call gate](docs/long-dated-eligibility.md) now runs after basic
price/stock-volume checks and before deep history and default indicator work. Normal
long-call scans require cached PASS evidence for a call beyond365 days with per-contract
OI>=100; missing/failed evidence is UNKNOWN and skipped. Use `data sync` to populate
the gate, or `options eligibility update/status` for explicit refresh/inspection.
Prior technical-only top20 artifacts are not retroactively option-vetted.
