# TradeRadar — Technical Architecture and Implementation Plan

**Version:** 1.1  
**Date:** October 11, 2026  
**Project:** `traderadar`  
**Stack:** Python 3.12+, uv, GitHub, SQLite, yfinance, Codex

## 1. Executive summary

TradeRadar is a standalone, reusable Python market-intelligence and options-screening library. It will maintain a broad universe of approximately 5,000–8,000 US-listed stocks and ETFs, cache data and features locally, evaluate technicals, smart-money concepts, fundamentals, valuation and news, and rank opportunities for multiple options strategies. It is **decision support only**: no autonomous trade execution.

The initial strategy modules are:

1. **Long calls:** farthest available viable expiration, preferably at least two calendar years, target delta 0.60–0.75; identify attractive pullback entries, with shock/recovery deferred until news intelligence is available. This long-dated preference supersedes the original medium-dated contract policy.
2. **Put credit spreads (PCS):** approximately 7–35 DTE, short delta 0.15–0.25, with attention to support, implied volatility, liquidity and defined maximum risk.
3. **Shock/reversal radar:** independently detect abnormal selloffs and monitor for recovery; never interpret a sharp drop as an automatic entry.

The package must allow later additions such as CSP, wheel, PMCC, call debit spreads, double calendars and other strategies without duplicating market-data ingestion or feature calculation.

### Design principles

- **Fetch once, reuse everywhere:** providers and storage are strategy-neutral.
- **Calculate once, store historically:** technical features, valuation and catalyst analyses are reusable.
- **Strategies consume features:** they do not fetch data or directly calculate shared indicators.
- **Rank rather than overfilter:** permissive early stages preserve potential candidates.
- **Track the setup lifecycle:** an opportunity persists for a configurable period, initially seven calendar days.
- **Preserve point-in-time integrity:** store timestamps, source, calculation version and the data actually available at the time.
- **Offline-first and free-first:** no paid services required for the initial product; local Ollama is optional.
- **No broker execution:** analysis and alerts only.

## 2. Technology decisions

| Area | Selection |
|---|---|
| Python | 3.12+ |
| Package/environment | `uv`, `.venv`, `pyproject.toml`, committed `uv.lock` |
| Package layout | `src/traderadar/` |
| Version control | Git/GitHub, private repo initially |
| Database | SQLite, SQLAlchemy, Alembic migrations |
| Market data | yfinance initially; Robinhood MCP for live options via a bridge to be designed; abstract provider interfaces |
| Numerics | pandas, NumPy, SciPy |
| Config/models | Pydantic, pydantic-settings, YAML |
| CLI | Typer, Rich |
| News interpretation | Ollama local open-weight LLM, optional |
| Scheduling | Existing user-managed Claude Desktop schedules with Robinhood MCP for live-data collection; local scheduling as needed; integration design deferred |
| Validation | pytest, Ruff, mypy |
| CI | GitHub Actions |
| Future UI | API/dashboard optional, not initial scope |

## 3. High-level architecture

```text
US stock + ETF universe (~5,000–8,000)
            |
            v
Provider adapters (prices, fundamentals, options, news, SEC)
            |
            v
SQLite persistent store + refresh/freshness metadata
            |
            v
Shared feature engine
  - EMA20/50/100/200, slopes, distances, approach velocity
  - RSI, StochRSI, MACD, ATR, volatility, volume
  - EQL/EQH, BOS/CHoCH, sweeps, support
  - fundamental quality, growth, fair-value ensemble
  - news and local LLM catalyst analysis
            |
            v
MarketState + SecuritySnapshot
            |
       +----+-----------------+
       |    |                 |
       v    v                 v
  LongCall  PutCreditSpread   ShockRecovery
       |    |                 |
       +----+-----------------+
            |
            v
Underlying scores + option contract/spread quality
            |
            v
Persistent opportunities + seven-day monitoring
            |
            v
Entry-condition alerts, expiry, invalidation, outcomes
```

## 4. Proposed repository structure (future target)

The tree below is the eventual design, not Milestone 1 scaffolding. Create modules and dependencies only when their milestone needs them. Runtime state defaults to `<project-root>/.traderadar/`; configurable paths must remain beneath the selected project root, never a home-directory application-data folder.

```text
traderadar/
├── README.md
├── AGENTS.md
├── pyproject.toml
├── uv.lock
├── .python-version
├── .gitignore
├── .env.example
├── configs/
│   ├── default.yaml
│   ├── strategies/
│   │   ├── long_call.yaml
│   │   ├── put_credit_spread.yaml
│   │   └── shock_reversal.yaml
│   └── scoring/
│       ├── long_call.yaml
│       └── put_credit_spread.yaml
├── docs/
│   ├── architecture.md
│   ├── roadmap.md
│   ├── data-model.md
│   ├── strategy-contract.md
│   ├── valuation-methodology.md
│   ├── signal-definitions.md
│   └── decisions/
├── src/traderadar/
│   ├── __init__.py
│   ├── cli.py
│   ├── config.py
│   ├── universe/
│   │   ├── listings.py
│   │   └── filters.py
│   ├── providers/
│   │   ├── base.py
│   │   ├── yahoo.py
│   │   ├── sec.py
│   │   └── news.py
│   ├── storage/
│   │   ├── database.py
│   │   ├── models.py
│   │   └── repositories/
│   ├── features/
│   │   ├── ema.py
│   │   ├── momentum.py
│   │   ├── volatility.py
│   │   ├── volume.py
│   │   └── smc.py
│   ├── fundamentals/
│   │   ├── quality.py
│   │   ├── growth.py
│   │   ├── valuation.py
│   │   └── fair_value.py
│   ├── intelligence/
│   │   ├── news.py
│   │   ├── catalysts.py
│   │   └── ollama.py
│   ├── market/
│   │   ├── snapshot.py
│   │   └── state.py
│   ├── options/
│   │   ├── chains.py
│   │   ├── greeks.py
│   │   ├── liquidity.py
│   │   ├── pricing.py
│   │   └── spreads.py
│   ├── strategies/
│   │   ├── base.py
│   │   ├── long_call.py
│   │   ├── put_credit_spread.py
│   │   └── shock_reversal.py
│   ├── scoring/
│   │   └── engine.py
│   ├── opportunities/
│   │   ├── lifecycle.py
│   │   ├── monitor.py
│   │   └── alerts.py
│   ├── research/
│   │   ├── outcomes.py
│   │   └── backtest.py
│   └── orchestration/
│       ├── pipeline.py
│       └── scheduler.py
├── migrations/
├── tests/
│   ├── unit/
│   ├── integration/
│   ├── fixtures/
│   └── regression/
└── .github/workflows/ci.yml
```

## 5. Market universe and ingestion

Maintain a versioned list of US-listed stocks and ETFs with security ID, symbol, exchange, asset type, sector/industry where known, listing status, and ETF leverage/inverse flags. Ticker changes and symbol reuse must not corrupt history. Use exchange listing files or another permitted public listing source; validate coverage and update routinely.

Use yfinance for batched OHLCV retrieval with manageable batch sizes, rate limits, retry/backoff and per-symbol error logging. A single 8,000-symbol request should not be assumed reliable.

```python
import yfinance as yf

data = yf.download(
    tickers=batch,
    period="5d",
    interval="1d",
    group_by="ticker",
    auto_adjust=False,
    threads=True,
)
```

**Staged bootstrap:** retain the broad universe and request 90 calendar days of recent coverage, extending at most to 180 when needed. Evaluate basic eligibility before requesting two-year history for PASS securities. FAIL/UNKNOWN securities retain recent coverage and can be promoted by later refreshes or changed rules; never delete existing deeper history. **Daily refresh:** retrieve overlapping recent data, upsert revisions, and recalculate impacted features. **Periodic reconciliation:** recheck deep history for PASS securities or explicit selected-symbol overrides, including corrections and older gaps. Store raw and adjusted prices with an explicit indicator adjustment policy.

Basic eligibility defaults: latest raw close >$10, average volume >1M over the last 30 completed exchange sessions, and current complete recent observations for active supported stocks/ETFs. Report versioned PASS/FAIL/UNKNOWN assessments with reasons, warnings and input/rule fingerprints. Known failures produce FAIL; otherwise missing required data produces UNKNOWN. Exclude confirmed leveraged/inverse ETFs by default but make configurable; unknown ETF classification adds a warning and permits PASS when other checks pass. Market cap >=$1B is optional for stocks; do not apply stock market cap to ETFs. Do **not** globally require price above EMA50/EMA200: deep pullbacks and shock candidates would disappear.

## 6. Shared technical features

| Family | Outputs |
|---|---|
| Trend | EMA20, EMA50, EMA100, EMA200; 5/10-day normalized slopes; alignment |
| EMA location | `(price - EMA) / EMA * 100`, direction and velocity of distance |
| Momentum | RSI14; StochRSI(14,14,3,3) K/D; MACD(12,26,9) line/signal/histogram; bullish/bearish and zero-line crosses; age |
| Volatility | ATR14, ATR%, realized volatility, gap and daily move / ATR |
| Volume | 20/30-day averages, relative volume, confirmation |
| SMC | confirmed pivots, EQL/EQH, BOS, CHoCH, sweeps, reclaim |
| Regime | trend, market volatility and structural conditions |

EMA incremental formula:

\[
EMA_t = \alpha C_t + (1-\alpha) EMA_{t-1},\quad \alpha=2/(N+1)
\]

Keep EMA slope separate from the slope of **distance to EMA**. The first says whether the moving average rises; the second says whether price is approaching it. Favor a multi-bar normalized linear-regression slope over a noisy single-day change.

StochRSI rules: oversold below 20, bullish K-over-D cross below 20, cross back above 20, overbought above 80, bearish K-under-D cross above 80. Use as timing evidence, not a universal gate.

### SMC

Implement confirmed swing highs/lows, EQL/EQH, bullish/bearish BOS, CHoCH, liquidity sweeps and reclaim. Validate signal timing against Vela's free Smart Money Concepts implementation and accessible reference code where licensing permits. **Do not assume the reference implementation is licensed for direct copying**; document provenance and implement clean-room equivalents when necessary. Pivot confirmation bars cannot be backdated as though the signal was known earlier.

A high-interest bullish sequence is EQL formation → sweep below equal lows → reclaim → StochRSI recovery → bullish CHoCH/BOS. This is a probabilistic setup, not a guarantee.

## 7. MarketState and snapshots

Shared analytics should emit typed, strategy-neutral `SecuritySnapshot` objects including market data, technical features, SMC, fundamentals, valuation, catalyst state and data freshness. A normalized `MarketState` may include trend, trend strength, momentum, volatility, EMA location, structural state and shock status.

```python
# Illustrative schema only
MarketState(
    trend="BULLISH",
    trend_strength=0.82,
    momentum="RECOVERING",
    volatility="ELEVATED",
    location="EMA50_PULLBACK",
    structure="BULLISH",
    liquidity_event="EQL_SWEEP_RECLAIM",
    shock=False,
)
```

Missing inputs must be represented explicitly, not silently converted to neutral or zero. Strategies must be able to state which evidence contributed to each score.

## 8. Fundamentals and valuation core

Create strategy-neutral modules for profitability, ROE/ROIC, earnings quality, revenue/EPS growth, balance-sheet health, leverage, free cash flow, sector comparisons, analyst revisions, and fair-value estimation.

### Initial fair-value ensemble

| Method | Weight |
|---|---:|
| Forward P/E versus own history | 20% |
| Forward P/E versus peers | 15% |
| EV/EBITDA versus own history | 10% |
| EV/EBITDA versus peers | 10% |
| Free-cash-flow valuation | 15% |
| PEG valuation | 10% |
| DCF bear/base/bull | 15% |
| Analyst consensus targets | 5% |

These are initial heuristic weights, not validated empirical weights. Exclude unavailable/inapplicable models and renormalize. Banks, REITs, unprofitable growth companies and other special cases need sector-specific treatment.

**Historical P/E:** compare current forward multiple with the company's historical distribution, with bounded growth/quality adjustments and safeguards against anomalous EPS. Fair value from forward EPS × adjusted multiple.

**Peer multiples:** select comparable industry/sector peers, use robust medians and handle outliers. **FCF yield:** FCF/share divided by justified target FCF yield. **EV/EBITDA:** translate target EV to equity after net debt, preferred equity and minority interests, then divide by diluted shares. **PEG:** use defensible growth estimates and bound target PEG assumptions. **DCF:** return bear/base/bull scenarios and sensitivity to discount/terminal assumptions. **Analyst estimates:** low weight, retain target dispersion and revisions.

Return spot, fair-value estimate and range, discount/premium, methods used, dispersion, confidence and provenance. Classification examples: deeply undervalued, attractive, fairly valued, expensive, low confidence.

**Point-in-time warning:** current Yahoo fundamentals must not be used to claim a historical valuation signal existed years earlier. Use properly dated filings/estimates or mark historical valuation as not backtestable.

## 9. News and local LLM engine

Retrieve from free/public sources such as SEC EDGAR, investor-relations news, public RSS/news feeds and exchange/index announcements where accessible. Respect source terms and rate limits. Deduplicate by URL, title, content hash and event similarity.

The LLM (e.g., local Ollama) should **not require fixed catalyst bins**. It interprets supplied articles and returns a validated schema: materiality, direction (positive/negative/mixed/neutral), impact 0–10, confidence, summary, reasoning, expected horizon, source and publication time. Cache analyses by article hash + model version + prompt version. LLM does not independently browse and must not invent missing facts. Materiality and news favorability are not price forecasts.

## 10. Strategy plugin interface

Strategies must implement a common typed contract, conceptually:

```python
class Strategy:
    def screen(self, snapshots): ...
    def score(self, candidate): ...
    def entry_conditions(self, candidate): ...
    def invalidation_conditions(self, candidate): ...
    def option_requirements(self): ...
```

Implement using `Protocol` or an abstract base class and typed result models. Strategy thresholds/weights belong in YAML configuration. Keep underlying scores and option quality scores separate; there should be **no universal ticker score**.

### Long-call strategy

- Farthest available viable expiration, preferably at least two years; delta preference 0.60–0.75.
- **Setup A:** rising EMA20 pullback in an established uptrend.
- **Setup B:** deeper pullback toward rising EMA50 with stabilization.
- **Setup C:** shock/recovery, deferred beyond Milestone 4 until retrieved news and LLM sentiment/materiality review are available; require independent stabilization/reversal confirmation.
- Preferred EMA20 slope positive over five days; EMA50 over 5–10; rising EMA100/200; distance to EMA20 within ±3%, EMA50 within ±5%; price approaching support from above; StochRSI bullish cross; no unresolved material negative catalyst.
- Do not require every preference as a hard gate.

Initial underlying setup score:

| Factor | Points |
|---|---:|
| EMA proximity/approach | 25 |
| EMA slopes/trend | 20 |
| StochRSI | 20 |
| News/catalysts | 20 |
| Price/volume confirmation (including SMC initially) | 15 |
| **Total** | **100** |

### Put-credit-spread strategy

- Initial 25–45 DTE, short delta 0.15–0.25; configurable width.
- Prefer bullish/neutral underlying, support below short strike, suitable elevated IV, favorable credit versus defined max risk, good bid/ask and OI, and manageable event risk.
- Compute credit, max gain/loss, breakeven, return on risk, Greeks and scenarios.
- Delta is not an exact probability of profit; model-based probabilities need explicit assumptions.

### Shock/reversal strategy

- Runs across broad universe without EMA filters.
- Triggers: daily drop around ≥8%, downside gap around ≥5%, downside move ≥3 ATR, and/or unusual relative volume; tune thresholds by volatility and security type.
- Fetch latest news, determine possible cause, assess temporary/structural/unclear damage, and monitor for stabilization, sweep/reclaim, momentum reversal and structural confirmation.
- A shock creates a **watch candidate**, not an automatic bullish trade.

## 11. Options engine

Reusable components: chain retrieval, contract selection, expiration filtering, Greeks, IV, bid/ask and OI/volume quality, long-option payoff, vertical-spread payoff, break-even, max risk, scenario analysis and contract ranking.

Cache quote snapshots with timestamps. Do not treat stale, crossed or zero quotes as executable prices. IV percentile needs genuine historical IV observations; if unavailable, report missing or a clearly labeled alternative. Do not silently substitute IV rank or historical realized volatility.

The same options core should later support CSP, wheel, PMCC, debit spreads and calendars.

### Claude Desktop / Robinhood MCP bridge — deferred design

The user already runs scheduled Claude Desktop workflows connected to Robinhood MCP to retrieve live data. Plan to reuse that capability for option observations rather than assume TradeRadar must authenticate to Robinhood directly or operate its own MCP client.

A possible workflow is: TradeRadar writes a request file describing recommendations and contracts requiring updates; a scheduled Claude bot reads it, retrieves live data through Robinhood MCP, and updates agreed artifacts; TradeRadar validates and imports the resulting observations into SQLite. This is a candidate integration, not a finalized protocol. Local SQLite remains the canonical analytical history; exchanged files/artifacts serve as the bridge.

Decide later which artifacts are updated, file formats and locations, schedule/cutoff, contract and recommendation identifiers, quote/Greek/IV field availability, and failure/retry behavior. The eventual contract must preserve source and quote timestamps, distinguish collection time from market as-of time, validate inputs, and support idempotent imports without losing history. File publication and consumption must handle partial writes and repeated scheduled runs safely.

The bridge is for data retrieval and analytical updates under the analysis-only scope. It does not authorize broker orders. Do not implement this workflow or require a direct Robinhood connection in Milestone 1; choose the integration after inspecting the user's existing scheduled workflow.

## 12. Persistent database and caching

Use SQLite, SQLAlchemy and Alembic, with WAL mode, transaction-safe idempotent upserts, explicit schema migrations and a coordinated writer.

| Table | Responsibility |
|---|---|
| `securities` | Stable identity, symbol, exchange, type |
| `universe_membership` | Inclusion history |
| `daily_prices` | Raw/adjusted OHLCV and actions |
| `feature_snapshots` | Dated/versioned technical outputs |
| `fundamental_facts` | Time-stamped accounting/estimate facts |
| `valuation_snapshots` | Methods, range, confidence |
| `news_articles` | Source articles and dedup keys |
| `catalyst_analyses` | Cached LLM responses |
| `option_contracts` | Contract identity |
| `option_quotes` | Timestamped quote observations |
| `strategy_runs` | Run metadata and config versions |
| `strategy_signals` | Scores, evidence and candidate classification |
| `opportunities` | Persistent strategy-specific watch records |
| `opportunity_events` | Status transitions and reasons |
| `opportunity_observations` | Score and condition trajectory |
| `alerts` | Notification history/deduplication |
| `outcomes` | Forward returns and realized/simulated outcomes |
| `recommendations` | Immutable recommendation-time evidence, exact contracts and policy versions |
| `paper_trades` | Simulated entries and exits, independent of actual user execution |
| `paper_trade_observations` | Dated per-leg quotes, Greeks, IV, underlying features and performance |
| `recommendation_assessments` | Policy-exit and hold-to-expiry results, metrics and assessment versions |
| `data_refresh_log` | Provider calls, failures and freshness |

Refresh policy (configurable): daily OHLCV after completed bars; fundamentals weekly/after filings; valuation when inputs change; news every 30–60 minutes for active watches; options on demand with short market-hours TTL; signals every scan. Persist raw and derived data rather than overwriting previous observations. Use provider/as-of/fetched-at timestamps and version all calculation methods.

A provider outage must produce stale/missing status, not a fabricated neutral signal. Cache validation should include checksums or row counts, unique constraints and partial-run recovery.

## 13. Stateful seven-day opportunity monitoring

A discovered candidate may be watched automatically or manually, for seven **calendar days by default** (configurable trading sessions alternative). Record ticker, strategy, setup, discovered/expiry timestamps, initial/current/best scores, thesis, entry requirements, invalidation rules, quote freshness and notification history.

Lifecycle:

```text
DISCOVERED -> WATCHING -> DEVELOPING -> ENTRY_READY
                  |           |              |
                  +-----------+--> INVALIDATED
                  +-----------+--> EXPIRED
ENTRY_READY -> TRADE_ENTERED -> POSITION_MONITORING -> CLOSED
```

Entry readiness is **not delayed until day seven**. If conditions are met on day three, alert immediately. On expiry, record that the original setup did not trigger in the configured window; do not label the ticker permanently unattractive.

Example progression (illustrative, not real AVGO data):

```text
AVGO LONG CALL
Day 1: 78 — approaching EMA50; awaiting reversal
Day 2: 82 — EMA50 tested, stabilization beginning
Day 3: 87 — StochRSI bullish crossover
Day 4: 94 — EQL sweep/reclaim and bullish CHoCH
STATUS: ENTRY CONDITIONS MET; option chain still requires review
```

Store daily observations and reasons, not only current scores. One ticker may have simultaneous independent long-call and PCS opportunities. Track initial/current/best score, age, last material change and alerts. Suppress duplicate notifications after restart.

Suggested alert: **“AVGO long-call conditions met after four days of monitoring. Setup score improved from 78 to 94. EMA50 held, momentum crossed bullish, structure confirmed. Review the farthest available viable long-dated contracts.”** Avoid asserting an objectively “ideal” entry.

## 14. Historical outcomes and research

Record every signal, including those never traded, along with data available at signal time, strategy/config version, entry trigger, invalidation and monitoring outcome. Compute 5/10/20-session forward returns, maximum favorable/adverse excursion, and later strategy-specific options P&L with transaction costs and realistic execution assumptions.

Investigate whether EMA20 vs EMA50 pullbacks, EQL sweep/reclaim, StochRSI confirmation, IV levels, market regime, delta/DTE and earnings proximity improve outcomes. Use walk-forward validation, account for multiple testing, and avoid look-ahead and survivorship biases. Do not optimize scoring weights prematurely.

### Longitudinal recommendation assessment

Every actionable, contract-specific recommendation creates a persistent paper-trade record whether or not the user takes the actual trade. Underlying-only watch candidates remain signals until contracts and an entry policy exist. Actual trades, if recorded, are separate linked records and never overwrite simulated results.

**Agreed evaluation policy:** evaluate the paper trade under its recommended exit rules and retain a separate hold-to-expiry benchmark using the same entry and contracts. Continue benchmark observations after the policy trade closes. Watch-window expiry, policy exit and option expiration are distinct events.

At recommendation time, freeze exact contract identities and legs, quantities, underlying price, bid/ask and quote times, available Greeks and IV, volume/open interest, relative volume, technical features, market regime, known event proximity, setup and option-quality scores, supporting evidence, invalidation and exit rules, and strategy/configuration/calculation versions. Preserve source, as-of, fetched-at and knowledge timestamps; later corrections must not silently rewrite the original decision evidence.

Use a versioned, causal entry policy with transaction costs and explicit quote-freshness/liquidity requirements. Recommendations without eligible quotes remain recorded as unpriced; do not fabricate fills or retrospectively select favorable prices. Freeze the eligibility window and assumptions before assessment. Label simulated fills as assumptions rather than evidence of executable orders.

Collect daily observations at a configured exchange-local cutoff, storing ISO 8601 timestamps in `America/New_York` with explicit numeric offsets (`-04:00` for EDT, `-05:00` for EST). Compare instants using timezone-aware datetime values; never compare timestamp text across offset changes. Preserve per-leg bid/ask, IV, delta/gamma/theta/vega, DTE, volume/open interest, underlying OHLC, relative volume, ATR, momentum/trend/support measures, event proximity, position Greeks, marked P&L, drawdown, and exit/invalidation events. Use conservative liquidation-side marks with an optional separately labeled midpoint estimate. Missing or stale observations stay explicit; modeled Greeks or marks require assumptions and calculation versions. Daily updates must be idempotent, restart-safe and retain correction provenance.

Define strike proximity by configurable percentage and/or ATR distance. Record distance to relevant strikes, days near each strike, and touch/breach days using underlying daily high/low. Daily bars cannot establish the number or order of intraday approaches. If a bar crosses both stop and target levels, apply a documented conservative ambiguity policy or mark the outcome ambiguous; never assume the favorable event occurred first.

At policy closure and option expiration, retain net P&L, return on initial debit or defined risk, maximum favorable/adverse excursion, maximum drawdown, time to profitability, observed sessions profitable, target/stop/invalidation timing, strike proximity/touches/breaches, liquidity and data completeness. Distinguish sampled daily excursions from intraday extremes. Long-call strike crossing alone is not profitability; credit-spread short-strike proximity is a risk measure. Terminal payoff, early assignment, exercise, settlement and corporate-action treatment need explicit conventions and quality flags.

Return transparent, strategy-specific assessment dimensions before introducing any composite final score. Version assessment formulas and retain raw measurements so new formulas can be compared without changing historical facts. Report policy-exit and hold-to-expiry results separately, and keep open, unpriced, incomplete and ambiguous records visible.

After an initial 2–3 months, begin exploratory analysis; this is not an automatic optimization gate. Most two-year-or-longer calls will still be open; use completed shorter-horizon assessments and explicitly censored expiry outcomes. Any later AI-assisted recommendation tuning requires sufficient completed outcomes, treatment of open/censored positions, chronological out-of-sample validation, comparison against a frozen baseline, and controls for overlapping recommendations and multiple testing. Persist proposed model/configuration versions and evaluation evidence before adopting changes.

## 15. CLI contract

| Command | Action |
|---|---|
| `traderadar init` | Initialize project-local runtime directories, config and DB (Milestone 1) |
| `traderadar db status` | Report schema revision and initialization state (Milestone 1) |
| `traderadar db upgrade` | Apply packaged Alembic migrations (Milestone 1) |
| `traderadar universe update` | Refresh listings |
| `traderadar data sync` | Update cached OHLCV |
| `traderadar features compute` | Compute indicators |
| `traderadar scan long-call` | Rank long calls |
| `traderadar scan pcs` | Rank put credit spreads |
| `traderadar scan shock` | Detect selloffs |
| `traderadar analyze NVDA` | Unified ticker report |
| `traderadar valuation NVDA` | Fair-value report |
| `traderadar watch add NVDA --strategy long_call --days 7` | Add watch |
| `traderadar watch list` | List active watches |
| `traderadar watch update` | Refresh watch status |
| `traderadar cache status` | Show cache freshness |
| `traderadar report` | Summarize candidates |

Only `init`, `db status`, and `db upgrade` are implemented in Milestone 1; other commands are future contracts. Support `--format json` for automation and future dashboard/API use. Commands should return meaningful exit codes and clear errors.

## 16. uv bootstrap and GitHub workflow

For the initialized Milestone 1 repository:

```bash
uv sync --locked
uv run traderadar --help
uv run traderadar init
uv run traderadar db status
uv run traderadar db upgrade
uv run pytest
uv run ruff check .
uv run mypy src/
uv build
```

Keep Milestone 1 dependencies lean: configuration, CLI, storage and validation only. Add market-data, numerical, HTTP, Ollama, scheduling and plotting dependencies when their features require them. Do not rerun `uv init` over the existing repository. Cron/scheduling integration remains deferred.

Commit `pyproject.toml`, `uv.lock`, `.python-version`, code, docs and tests. Ignore `.venv/`, `.env`, local SQLite databases, downloaded data, logs, secrets and reports. Use feature branches/PRs, optional main protection, and GitHub Actions with `uv sync --locked`, Ruff, mypy and pytest. Separate mocked CI tests from opt-in live provider tests.

## 17. Codex implementation milestones

### Milestone 1 — Repository foundation

Set up uv, `src` layout, config, CLI, SQLite/SQLAlchemy/Alembic, CI, initial docs and tests. Use a lean `securities` identity model only; defer other domain tables. Resolve configuration in order: defaults < YAML < `TRADERADAR_` environment variables < CLI overrides. Default config, database, logs, cache and reports to `<project-root>/.traderadar/`; allow configured subfolders elsewhere beneath the selected project root but reject paths outside it. **Acceptance:** CLI help, idempotent DB init, migrations, JSON output, offline tests and installed-wheel smoke checks work.

Document longitudinal assessment boundaries and timestamp/version conventions; defer its tables and implementation to the milestones that produce recommendations.

### Milestone 2 — Universe, ingestion and cache

Implement listings, yfinance adapter, batches, retries, idempotent OHLCV upserts, freshness and partial failures. **Acceptance:** repeat syncs avoid unnecessary full downloads and recover safely.

Implementation decisions: retain the broad stock/ETF universe and refresh recent coverage for all selected active securities (90 calendar days, extending at most to 180). Request two-year deep history only after basic eligibility PASS; unknown ETF leverage/inverse classification permits PASS with a warning. Explicit `data sync --deep --symbol SYMBOL` bypasses eligibility and requires selected symbols. Use Nasdaq Trader directory snapshots with explicit unverified identity when no stable external identifier is available. Incremental overlap is ten calendar days, deep reconciliation every thirty days, batches of fifty and three attempts with bounded exponential backoff. Recent/deep refresh logs isolate retries, cooldowns and reconciliation; legacy refresh logs count as deep. Use XNYS completed-session dates, exclude incomplete bars, preserve raw OHLCV separately from provider adjusted close/actions, audit price revisions, recover older gaps, and retain existing deeper bars and security IDs.

Report basic eligibility independently from nested history readiness: completed-bar count, coverage start/end, gaps, freshness, deep attempts/successes and the configurable minimum-history requirement (default 250 sessions, separate from the 30-session basic check). READY requires sufficient completed gap-free fresh coverage; report MISSING, INCOMPLETE and STALE explicitly. Successful downloads do not certify two-year IPO coverage or indicator readiness; Milestone 3 supplies exact warm-up requirements. Migration `0003_staged_ingestion` adds refresh stages and versioned eligibility assessments, deduplicating identical facts/rules/session. Cache status remains read-only; sync writes assessments. See `docs/ingestion.md` and the approved `plans/milestone_2_revised_design.md`.

### Milestone 3 — Shared technical engine

Implemented: versioned offline daily/weekly features and snapshots. See `plans/milestone_3_implementation.md` for confirmed formulas, CLI behavior and validation.

Build a provider-independent technical engine over Milestone 2's cached completed-session bars. Keep three separate results: **basic eligibility** (whether normal ingestion authorizes deep history), **history readiness** (general cached coverage), and **feature readiness** (whether each indicator has valid inputs and enough warm-up). Neither a PASS nor the generic 250-session READY flag certifies every indicator. Compute available short-window features for recent-only securities, including FAIL/UNKNOWN securities useful to future shock monitoring; leave longer-window outputs explicitly unavailable when history is insufficient. Features never fetch data, extend history, or apply strategy gates.

**Timeframes:** support daily and weekly charts with independent calculation/readiness/snapshot identities. Aggregate complete weekly OHLCV offline from daily bars; all indicator windows count bars of the selected timeframe. Exclude standalone EMA20/50/100/200 and associated slopes/location/approach/alignment from weekly outputs. Weekly MACD retains its internal EMA smoothing. Report per-feature warm-up without automatic downloads.

**Outputs:** EMA20/50/100/200; normalized 5/10-session EMA slopes; price-to-EMA percentage distance and distance change/approach; RSI14; StochRSI(14,14,3,3) K/D, crosses and event age; MACD(12,26,9) line/signal/histogram, histogram change and signal/zero-line cross ages; ATR14/ATR%, gaps and price moves relative to ATR; 20/30-session volume averages and relative volume; configurable CMF with change/zero-cross events; documented realized volatility. Also calculate previous completed week/month highs/lows, causally confirmed pivot support/resistance, dealing-range premium/discount/equilibrium using independent 50-bar trailing swing anchors, and level distances/interactions. Local pivot support/resistance retains five-bar confirmation on each side. Shared features remain strategy-neutral. Full SMC structure (BOS/CHoCH, order blocks, liquidity and FVG), fundamentals, options and strategy rankings remain in their later milestones. See `plans/milestone_3_implementation.md` for level anchoring and known-at timing contracts.

**Calculation contract:** before implementation, fix and document EMA/RSI/ATR/MACD initialization, smoothing, minimum bars and warm-up requirements per output (including extra slope/crossover bars), StochRSI scale and zero-range behavior, normalized slope formula, relative-volume denominator, volatility annualization, and missing/gapped-session behavior. Do not fill missing prices or replace unavailable features with zero. Preserve basic eligibility based on raw price/volume even if feature calculations use adjusted inputs.

**Price adjustment contract:** choose and version a consistent raw, split-adjusted or provider-total-return-adjusted OHLC policy before implementing indicators. If deriving adjusted OHLC from adjusted-close/raw-close factors, validate and label the derived series, apply factors consistently to all OHLC fields, and do not silently substitute raw bars when factors are missing. Keep volume treatment explicit and separate; adjusted-close factors include dividend effects and cannot automatically serve as split-only volume factors. Original raw prices/actions remain intact. Reference comparison must use the same input policy and seed conventions.

**Persistence and incremental computation:** add migrated, dated/versioned feature snapshots with security/provider, session, feature/calculation/adjustment versions, input fingerprint, computed-at timestamp, values and per-feature readiness/reasons. Unchanged inputs avoid duplicate calculation/snapshots. Append or revision-aware computation must recompute all affected outputs from the earliest changed input with sufficient prior initialization context; recursive EMA/RSI/ATR effects can propagate through every later bar. Corrections to used OHLCV, corporate actions or old gaps also invalidate affected derived inputs; dividend-adjusted close is not used by the selected split-only policy. Preserve superseded snapshots and distinguish session date from when observations/features became available; today's reconstructed history must not be presented as historically known evidence.

**CLI:** implement `traderadar features compute` with optional repeated `--symbol` selection and JSON summaries. It operates offline on cached data, reports computed/reused/unavailable outputs and data-quality reasons, and supports explicit computation on recent-only or basically ineligible symbols. Normal ingestion remains the sole owner of automatic deep-history selection; document any default feature-computation selection without discarding partial-history securities silently.

**Acceptance:** deterministic offline outputs match documented reference calculations with the same seeds and adjustment basis; recent-only/IPO data yields partial features and explicit warm-up failures; unknown ETF classification remains a warning; basic eligibility/history readiness do not change merely because features are missing; repeat runs are idempotent; incremental append and full recomputation agree; revised raw/adjusted bars, split/dividend inputs and repaired gaps produce the correct revised suffix without overwriting prior feature evidence; CLI computation makes no provider calls. See `docs/milestone-3.md` for the revised scope and design decisions to settle.

### Milestone 4 — Strategy interface and long-call scan

Implemented: six core/tactical technical setups, grouped technical scores and immutable observations. See `plans/milestone_4_implementation.md`.

Implement the typed strategy interface and offline underlying screening for **A — EMA20 Pullback** and **B — EMA50 Pullback**, using `plans/long_call_strategy.md` and the detailed scope in `docs/milestone-4.md`. The revised strategy section15 also adds a tactical profile for volume breakouts, first EMA50 bounces and daily EMA100/EMA200 bounces, with separate setup IDs and underlying thesis drafts; see `plans/milestone_4_implementation.md` for causal context, scoring and tests. **C — Shock Recovery is deferred** until public-news retrieval and LLM sentiment/materiality intelligence (Milestone 8) are available; it must not run as a fallback or produce candidates in M4.

Consume current daily cached features, evaluating A/B independently. EMA proximity/approach, slopes/trend, StochRSI event evidence and price/volume context support explained ranking; price above EMA50/200 remains a preference rather than a universal hard gate. Optional weekly context does not require weekly EMAs. Enforce per-feature readiness and snapshot freshness; expose unknown/seed-sensitive evidence.

Produce a distinctly labeled technical-only score with component coverage and explicit missing news/SMC/fundamental/options evidence. Do not claim the complete 100-point setup score, reuse its illustrative score bands, award missing components, or imply actual call ENTRY READY. Finalize component curves and technical state transitions before coding. Persist stable candidate identities and immutable scan-time feature/evidence references, including candidates never traded.

**Acceptance:** A/B candidates ranked from cached features without provider or LLM calls; no C outputs; deterministic, causal and restart-safe evidence; unavailable inputs and incomplete scores explained. Monitoring, actual farthest-expiry/0.60–0.75 delta option selection, fundamentals, full SMC and news remain in their later milestones.

### Milestone 5 — Stateful opportunity monitoring

Implementation specification: [Milestone 5 plan](milestone_5_implementation.md). Automatic qualifying scans create independent seven-calendar-day watches; alerts remain local. M5 uses TECHNICAL_CONFIRMED rather than actual option ENTRY_READY, which requires the later contract/event checks.

Persistent watches, seven-day lifecycle, observations, transitions, alerts and CLI. **Acceptance:** restarts preserve state; entry/expiry/invalidation work without duplicate alerts.

### Milestone 6 — Options core and PCS

Offline implementation and local file bridge are available; see [Milestone6 commands and limits](../docs/milestone-6.md). External Claude Desktop/Robinhood MCP response production remains user-managed. Core selection now prefers the farthest viable observed expiry, ideally at least two calendar years.

Options adapter, contract liquidity, Greeks, vertical payoff and PCS ranking. **Acceptance:** long-call and PCS share features but have distinct scores; max-risk math is tested.

Start longitudinal assessment with the first contract-specific recommendations: persist exact legs and entry assumptions, simulate recommended exits, collect daily observations, and maintain a separate hold-to-expiry benchmark. **Additional acceptance:** restarts preserve tracking; missing quotes remain explicit; deterministic offline fixtures verify entry, marking, exit ambiguity and both assessment outcomes.

Resolve the deferred Claude Desktop / Robinhood MCP bridge design when implementing live option observations. Support validated external observation imports if the file/artifact bridge is selected; do not assume a standalone authenticated Robinhood client is required.

### Milestone 7 — Fundamentals and valuation

Historical multiples, peers, FCF, PEG, DCF scenarios and ensemble with confidence/provenance. **Acceptance:** valuation report with method exclusions and clearly marked missing inputs.

### Milestone 8 — Extended SMC and catalyst intelligence

Priority revision: causal EQL/EQH, BOS/CHoCH and sweep/reclaim move forward into the planned Milestone4 SMC/timing revision (`plans/milestone_4_smc_timing_revision.md`). Order-block/FVG expansion and news interpretation remain here. Existing implemented scores stay unchanged until that revision is validated.

EQL/EQH, BOS/CHoCH, sweeps, public news collection, Ollama interpretation and cache. **Acceptance:** timing regression tests and repeatable catalyst outputs with provenance.

### Milestone 9 — Shock radar and outcomes

Broad-market abnormal-move detection, C — Shock Recovery (after Milestone 8 news/LLM sentiment intelligence), recovery watches, forward outcomes and research dataset. **Acceptance:** shock detector runs independently of uptrend filters and records results.

Analyze recommendation history already collected since Milestones 4/6. Produce strategy-specific performance/risk assessments and chronological research datasets; AI-assisted tuning is conditional on adequate completed data and out-of-sample evidence, not merely elapsed time.

**Execution policy:** complete one milestone at a time; make a small, tested, reviewable commit/PR; avoid scaffolding entire future modules as fake functionality.

## 18. AGENTS.md rules for Codex

- Python 3.12+, uv, `src` layout, type hints, Pydantic models.
- Maintain clear provider/storage/features/strategies boundaries.
- Strategies do not fetch market data or execute SQL.
- Incremental, idempotent data refresh and computation.
- Preserve source, timestamps, calculation version and point-in-time semantics.
- Config-driven thresholds/weights; do not hardcode strategy assumptions into shared features.
- Store ISO 8601 `America/New_York` timestamps with explicit EDT/EST numeric offsets; use timezone-aware comparisons and correct exchange-local market calendars.
- Explicit missing/stale/invalid states; no fabricated prices, Greeks or fair values.
- No broker order placement or autonomous trading.
- Unit tests offline with fixtures/mocks; live integration tests opt-in.
- Favor targeted tests and quick validation for small changes.
- Update architecture docs when public interfaces or decisions change.
- Keep changes scoped; do not implement future milestones unasked.

## 19. Initial Codex handoff prompt

> You are the lead Python engineer for **TradeRadar**, a reusable market analysis and options-screening package. Read this document as the architectural source of truth. The project uses Python 3.12+, uv, `src/traderadar/`, SQLite/SQLAlchemy/Alembic, yfinance behind provider abstractions, Pydantic, Typer, pytest, Ruff, mypy and GitHub Actions.
>
> **Implement Milestone 1 only.** First inspect the repository and preserve existing files. Create the package foundation, `pyproject.toml`, `.python-version`, `.gitignore`, `.env.example`, `AGENTS.md`, configuration loader, working CLI, database initialization, foundational SQLAlchemy models, Alembic setup, initial docs, CI and focused tests. Follow dependency injection, typed errors, idempotence, point-in-time integrity and no-trade-execution principles. Do not build mock implementations of future strategies and call them complete.
>
> Run targeted tests/lint and report files changed, architectural decisions, validation performed, remaining limitations and recommended Milestone 2 tasks. Keep changes small and reviewable.

## 20. Definition of success

The first useful release must:

- Maintain and incrementally update a broad US stock/ETF universe.
- Cache prices and shared features locally, avoiding duplicate provider calls.
- Rank long-call and PCS opportunities independently.
- Preserve a strategy-specific watch for seven days and track why it changes.
- Detect readiness, invalidation and expiry with deduplicated alerts.
- Restart without losing state.
- Produce explainable CLI and JSON reports.
- Preserve every contract-specific recommendation regardless of actual execution, with daily paper-trade tracking, recommended-exit results and a separate hold-to-expiry benchmark.
- Remain usable without Robinhood, paid data or cloud LLM services.

Later releases expand fair value, SMC, local catalyst interpretation, shock/reversal and historical strategy calibration. The package should evolve as **data → features → market state → strategies → options → opportunity lifecycle → outcomes**, not as disconnected scripts.

---

**Suggested repository documentation:** put this full document at `docs/architecture.md`, extract milestones to `docs/roadmap.md`, and use Section 18 as the starting content for `AGENTS.md`. Keep decisions under `docs/decisions/` as the design evolves.

Milestone4 follow-up: LONG_CALL_TIMING_V3 adds a recommendation-only52-week
drawdown gate after previous filters (strictlybelow40%, completehistory required),
StochRSI5/RSI2/MACD3 momentum and Bollinger5 inside pullbacklocation15.
See milestone_4_implementation.md for exact rules; totaltechnical80/news20deferred.


## Planned quant implementation program (October16,2026)

The [quant research implementation program](quant_research_implementation_plan.md)
provides seven detailed execution plans and a shared provenance/rollout contract.
This cross-milestone extension preserves current behavior while planning:

- M2 hardening: classified provider failures, raw observation evidence and explicit
  point-in-time data limitations.
- M5 foundation: underlying signal outcomes and chronological comparisons, brought
  forward from the later research milestone; independent from real/paper option fills.
- M3/M4 follow-up: shadow context for trade geometry, richer timing, market/sector
  comparisons and causal SMC sequences. No automatic weight or gate changes.
- M6: option quote/event provenance, executable-cost assumptions and scenario economics;
  provider/Robinhood bridge selection remains a separate unresolved dependency.
- M5/M6 shortlist layer and M9 learning: correlation-aware selection without altering
  raw ranks, then predictive calibration only after adequate completed evidence.

Existing milestones are not renumbered. Shock Recovery remains deferred until
its news/intelligence prerequisites are available. All proposed commands, tables
and modules in the linked plans are unimplemented unless separately verified.
