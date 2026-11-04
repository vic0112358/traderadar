# Milestone 3 Implementation Plan

> **For agentic workers:** Use `superpowers:subagent-driven-development` or `superpowers:executing-plans` to implement this plan task by task. Steps use checkboxes for tracking.

**Goal:** Calculate reproducible technical features from cached daily bars, with explicit per-feature readiness and immutable, revision-aware results.

**Architecture:** A pure technical engine receives validated, ordered bars and returns typed daily feature results. An offline service reads SQLite, computes features, and persists selected dated snapshots without calling data providers or changing basic eligibility. Strategy modules will consume this shared output later.

**Tech Stack:** Python 3.12+, standard-library numerical routines, Pydantic, SQLAlchemy/Alembic, existing Typer CLI and XNYS calendar; pytest fixtures. No new runtime indicator dependency.

**Spec:** [Revised Milestone 3 scope](../docs/milestone-3.md), [architecture plan](traderadar_architecture_plan.md), and the calculation decisions below.

Confirmed preferences: CMF20, five-left/five-right pivots on both timeframes, and dividend adjustment disabled.

Status: implemented and validated.

## Global constraints

- Offline computation only; ingestion remains a separate command.
- All local artifacts remain under the project root, normally `.traderadar/`; never access `~/Library`.
- Session dates are exchange dates. Observation/computation timestamps use timezone-aware America/New_York ISO offsets, including seasonal EDT/EST.
- Basic eligibility, general history readiness, and individual feature readiness remain independent.
- Missing features are null with reasons; never substitute zero or forward-fill prices.
- No strategy scores, recommendations, options/Greeks/IV, fundamentals, full SMC structure/order-block detection, AI optimization, or scheduling in this milestone.

## Daily and weekly timeframe support

Support `1d` daily and `1w` weekly charts, with standalone EMA trend/location features restricted to daily charts. Weekly calculations exclude EMA20/50/100/200, their slopes, distances, distance changes, approach velocity, side crossings, price-versus-EMA facts and EMA ordering. Weekly RSI14 means 14 weekly changes, and MACD(12,26,9) uses weekly bars. MACD retains its internal EMA12/26 and EMA9 signal smoothing; these are not standalone weekly EMA outputs. Calculate weekly indicators from aggregated weekly OHLCV; never sample daily indicators as a substitute.

- Aggregate exchange-local Monday–Sunday weeks from cached daily data: first session open, maximum high, minimum low, last session close, summed volume. Aggregate adjusted daily OHLC consistently; retain separate raw OHLCV context and source-day provenance. No new provider calls.
- Default to completed weeks only. A week is complete after its last scheduled XNYS session closes, including holiday-shortened weeks. Require every expected session and valid inputs for each feature's dependencies. A missing session invalidates the affected weekly inputs, with no fabricated partial candle. Current developing-week values are deferred and must never be mixed into completed-week snapshots.
- A daily-based IPO midweek does not establish a complete first weekly candle. Start weekly calculations with the first fully covered exchange week. Subsequent missing weeks break contiguous weekly segments.
- Snapshot identity, configuration fingerprints, queries and reports include `timeframe` (`1d`/`1w`). Weekly session date denotes its last scheduled trading session; store week start/end separately. Daily and weekly results coexist for each security.
- Readiness, seed maturity, event ages, slopes, candidate ages and lookbacks count selected-timeframe bars. Current two-year history generally supplies only about 104 weeks: emit available weekly features and explicit warm-up states for any unavailable selected feature. Standalone EMA readiness is not assessed for weekly charts. Features must not automatically download longer history; a future ingestion enhancement can enable explicit longer lookbacks.
- Realized-volatility annualization is `sqrt(252)` for daily returns and `sqrt(52)` for weekly returns; persist the annualization convention.
- For weekly bars, gap means this week's first-session open versus the previous completed week's close; volume/RVOL use weekly volumes. Period extrema remain calendar references: PWH/PWL for a weekly observation come from the preceding week. PMH/PML use the preceding completed month relative to that observation's week-end date, calculated directly from daily bars so month boundaries never require splitting a weekly candle approximately. Record calendar-level availability dates; week-end snapshots are known only at week close.
- Weekly local confirmed pivots use five weeks on each side by default and become known five weeks after the pivot. Prior-week/month levels and range anchors retain causal known-at dates. Weekly levels use the same verified split-only basis as current quote context, without dividend-factor conversion.

Planned CLI: add `--timeframe daily|weekly|both` to compute and status, default `daily`; `both` calculates/persists independent results. Historical `--since` filters by each timeframe's completed-bar date and still loads sufficient preceding inputs. Reports distinguish latest daily session, latest completed week, per-timeframe freshness and partial results. Weekly output schemas omit standalone EMA fields; they are excluded by scope, not missing or warming up.

Implementation changes: contracts/config include timeframe; create `features/timeframes.py` and `tests/test_feature_timeframes.py` in Task 1. Test holiday weeks, year boundaries, incomplete current weeks, midweek IPOs, missing daily inputs, OHLCV aggregation, adjusted-price consistency and known-at time. Task 2 remains daily-only and tests that weekly dispatch excludes its outputs; Tasks 3–5 test selected-timeframe window/event counts; Task 4 tests 52-week annualization. Task 6 adds timeframe to schema identity/indexes and tests daily/weekly coexistence plus old daily revisions invalidating the affected weekly suffix. Task 7 validates daily/weekly/both CLI selection and partial weekly histories offline. Engine consumes prepared bars of one timeframe per call; service aggregates and orchestrates both.

## Indicator and metric inventory

Let C/O/H/L denote the validated adjusted daily prices, V the provider-supplied volume, and t a completed exchange session. For daily charts, windows count exchange sessions; for weekly charts, they count completed weekly bars. Calendar-reference levels follow the timeframe contract above. Percentage outputs use percentage points: 2 means 2%, not 0.02.

| Family | Outputs | Calculation / meaning | First possible value in a contiguous valid segment |
|---|---|---|---|
| Price context | Raw and adjusted OHLC, raw/provider volume, latest session, 1-session price return | `100*(C[t]/C[t-1]-1)`; raw quote context retained separately | OHLC: 1 bar; return: 2 |
| EMA | EMA20, EMA50, EMA100, EMA200 | SMA seed over N closes; recurrence `alpha*C+(1-alpha)*prior`, `alpha=2/(N+1)` | N bars |
| EMA slope | 5- and 10-session slope for each EMA | OLS slope over last k EMA values, divided by their mean, multiplied by 100; percent of mean EMA per session | N+k-1 bars |
| EMA location | Signed percentage distance to each EMA | `100*(C-EMA)/EMA` | N bars |
| Distance change | 1-session change and 5/10-session OLS slope of each signed distance | Percentage points per session; separate from EMA slope | N+1 and N+k-1 bars |
| Approach | 1-session approach velocity for each EMA; APPROACHING/RECEDING/UNCHANGED; side and side-cross event | `abs(distance[t-1])-abs(distance[t])`; positive means nearer. Crossing the EMA is reported separately | N+1 bars |
| Trend facts | Price above/below each EMA; full bullish/bearish/mixed EMA ordering | Bullish: EMA20>EMA50>EMA100>EMA200; bearish reverse; ties are MIXED | Individual: N; full ordering: 200 |
| RSI | RSI14 | Wilder average gains/losses; 14-change SMA seed, then smoothing alpha=1/14; scale 0–100 | 15 bars |
| StochRSI | Raw StochRSI14, K3, D3 | `100*(RSI-min14)/(max14-min14)`; K=SMA3(raw); D=SMA3(K) | Raw: 28; K: 30; D: 32 bars |
| MACD | MACD(12,26,9) line, signal and histogram | Line=EMA12(C)-EMA26(C); signal=EMA9(line), SMA-seeded from first 9 valid line values; histogram=line-signal; units are adjusted price | Line: 26; signal/histogram: 34 bars |
| MACD events | Bullish/bearish signal-line crosses, MACD zero-line crosses, event sessions/ages and 1-session histogram change | Bullish: prior line<=signal, current line>signal; bearish reverse. Zero-cross: prior line<=0/current>0 or prior>=0/current<0 | Zero-cross: 27; signal-cross/histogram change: 35 bars |
| Momentum events | K-over-D / K-under-D, cross location; K crossing 20/80; event session and age | Prior `K<=D`, current `K>D` for bullish; reverse for bearish. Location uses current K/D. Threshold events use previous and current K | K/D crosses: 33; threshold events: 31 bars |
| True range / ATR | TR, ATR14, ATR percentage | `max(H-L, abs(H-prior C), abs(L-prior C))`; Wilder ATR seed mean of 14 TRs; `100*ATR/C` | TR: 2; ATR: 15 bars |
| Gap | Signed overnight gap percentage and ATR units | `100*(O[t]/C[t-1]-1)` and `(O[t]-C[t-1])/ATR[t-1]` | Percent: 2; ATR units: 16 bars |
| Daily move | Close-to-close change and intraday body in prior-ATR units; range in prior-ATR units | `(C[t]-C[t-1])/ATR[t-1]`, `(C[t]-O[t])/ATR[t-1]`, `(H[t]-L[t])/ATR[t-1]` | 16 bars |
| Volume | Average volume20 and volume30 | Arithmetic mean over N sessions including current session; volume30 matches the M2 eligibility definition | N bars |
| Money flow | CMF20 (configurable lookback), daily change, zero-cross direction/session/age | `sum(multiplier*V)/sum(V)`; multiplier=`(2*C-H-L)/(H-L)`; dimensionless scale -1 to +1 | Value: 20 bars; change/cross: 21 |
| Relative volume | RVOL20 and RVOL30, plus their baseline averages | `V[t]/mean(V[t-N:t])`, excluding current session to avoid diluting unusual volume | N+1 bars |
| Realized volatility | RV20 and RV60 annualized percent | Sample standard deviation (ddof=1) of N log price returns times `sqrt(252)*100` daily or `sqrt(52)*100` weekly | N+1 bars |
| Data quality | Coverage, segment start, gaps, adjustment warnings, stale status, per-feature input counts and seed maturity | Diagnostic facts, independent of eligibility and trade suitability | As available |

No new Bollinger Bands, ADX, VWAP, beta, benchmark-relative strength, or market-regime classification is required. They can be separate additions once a strategy has a concrete need. Daily candles cannot provide genuine intraday VWAP or the sequence of intraday events.

## Added price-location and support/resistance metrics

This brings a limited, strategy-neutral price-level subset into Milestone 3. It is inspired by the [free LuxAlgo SMC indicator](https://www.tradingview.com/script/CnB3fSph-Smart-Money-Concepts-SMC-LuxAlgo/); exact LuxAlgo algorithm parity is not claimed. Its documentation separately identifies prior-period levels, range zones, and order blocks. Shaded supply/demand boxes in a chart must not automatically be treated as ordinary pivot support/resistance.

| Output | Definition / readiness |
|---|---|
| PWH / PWL | Maximum high / minimum low of the preceding completed Monday–Sunday exchange-local calendar week |
| PMH / PML | Maximum high / minimum low of the preceding completed calendar month |
| Confirmed swing highs/lows | Configurable strict pivots; default 5 sessions on each side; high greater than all 10 surrounding highs, low less than all surrounding lows. Ties do not qualify |
| Dealing-range anchors | Separate 50-bar trailing swing algorithm (50 daily bars or 50 weekly bars), independent of five-bar local pivots; retain origin, confirmation and current-extremum dates; require initialized high>low in current contiguous segment |
| Equilibrium | `(range_high+range_low)/2` |
| Range position | `100*(C-range_low)/(range_high-range_low)`, unclamped; below 0 / above 100 explicitly out of range |
| Discount/premium classification | Below midpoint: DISCOUNT; above: PREMIUM; equality: EQUILIBRIUM; additionally report BELOW_RANGE / ABOVE_RANGE |
| Display zone boundaries | Proposed TradeRadar v1 bands: discount bottom 0–5% of range, equilibrium 47.5–52.5%, premium top 95–100%. These narrow display bands are distinct from the lower/upper-half classification and are not asserted as verified LuxAlgo source formulas |
| Support/resistance candidates | Prior week/month extrema and confirmed pivot prices; retain source, original price/basis, pivot/confirmation date, and age |
| Nearest support/resistance | Nearest candidate strictly below / above current close; exact equality reported separately as AT_LEVEL. No candidate means null |
| Distance to levels | Signed percentage distance and signed distance in current ATR units, plus absolute distance for ranking |
| Level interaction | Current bar contains level (touch), close crosses above/below prior known level (break), and days since last touch/break; daily candles do not determine intraday order |

### Causal period and swing contracts

Previous week/month levels use only the preceding completed period, never a rolling 5/20-session approximation or the current incomplete period. Require all expected XNYS sessions for that period; holidays are not gaps. Missing coverage, a mid-period IPO, or invalid adjusted OHLC makes that period level unavailable. Store period start/end and the session of each extremum; ties select the latest occurrence. The level becomes usable on the first session of the next period.

A 5-left/5-right pivot requires 11 valid sessions and becomes known only after the fifth right-hand session closes. Store both `pivot_session` and `confirmed_session`; never backdate its availability to its visually plotted origin. Changing the pivot width changes configuration fingerprints. No future-confirmed pivot can influence earlier snapshots.

On each session, extend initialized range high/low with current high/low. A separate swing detector examines the candle 50 bars ago against the following 50 bars. A high strictly above those subsequent highs selects bearish leg 0; otherwise a low strictly below those subsequent lows selects bullish leg 1; otherwise retain the leg. Initialize leg at 0; only a leg transition confirms a swing and resets that side's trailing extreme to the earlier candle. Never reset the opposite side to a recent local pivot. Store swing origin and confirmation dates separately from later trailing-extremum dates. Reset state after gaps/invalid prices. Range outputs require both initialized sides and high>low; no arbitrary fallback. Use `feature_range_swing_length=50` independently of `feature_pivot_width=5`. Current bars may extend the range, and those extensions are known at their close.

Use the same verified split-only, dividend-unadjusted OHLC basis as the other features. Levels are already on that price basis; do not convert them using dividend-adjustment factors. Split/action or OHLC revisions can alter reconstructed levels; retain superseded observations.

Maintain candidate levels from confirmed pivots within the latest 252 completed sessions, plus current prior-week/month extrema. Preserve separate source identities even when prices coincide; deterministic ranking uses distance, then most recent confirmation, then source ID. A close crossing is compared against the same candidate known by the previous session, rather than a newly introduced level. Touches are observations, not evidence that support will hold; ATR distances are unavailable with invalid/zero ATR.

BOS/CHoCH, equal-high/low liquidity detection, strong/weak-high labels, order blocks and fair-value gaps remain in the later SMC milestone. The current scope includes calculated price levels/zones, not the entire NFLX overlay. Matching its shaded order-block boxes requires those additional detection and mitigation rules.

## Calculation decisions

### Price and volume basis

User-confirmed chart setting: dividend adjustment disabled. Use split-adjusted, dividend-unadjusted OHLC, labeled `PROVIDER_SPLIT_ONLY_V1`. For the existing Yahoo adapter (`auto_adjust=False`), validate the cached provider OHLC basis against known split/dividend fixtures before implementation; use provider OHLC directly when confirmed split-adjusted. Do not apply splits a second time or multiply OHLC by `adjusted_close/raw_close`, which incorporates dividends. Adjusted close remains stored for provenance and other future uses, not as this engine's price input.

Require finite positive OHLC and valid ordering. Missing adjusted close alone does not block indicators. If the provider basis cannot be established or a split correction is inconsistent, surface an explicit input-quality failure rather than guess an adjustment. Pin a dividend fixture showing the ex-dividend price gap remains and a split fixture showing no artificial split jump. Current-price level equivalents use this same split-only basis without dividend-factor conversion. Matching the chart's adjustment convention does not promise identical data-provider quotes or undocumented TradingView initialization.

Volume stays exactly as supplied by the provider. Never divide volume by the adjusted-close factor: that factor includes dividends. Label averages/RVOL `PROVIDER_VOLUME_V1`; test split observations and surface `VOLUME_ACTION_BASIS_UNVERIFIED` when a split lies in a volume window. Reliable explicit split-only volume normalization is a later version, not a guessed transformation.

### Seeds, readiness, and convergence

EMA first becomes calculable at N closes. RSI/ATR use exactly the seeds in the table. Publish seeded values as READY with `SEED_SENSITIVE` until the residual weight of the initial seed is at most 5%: after seed, require `ceil(log(0.05)/log(1-alpha))` further updates for maturity. Store `seed_updates`, `seed_weight`, and `mature`; do not discard calculable short-history outputs. This tolerance describes initialization dependence, not prediction confidence.

For EMA200 this means the first value at 200 bars and mature status at 500 bars. General history READY at 250 bars therefore does not guarantee mature EMA200. Derived slopes/distances inherit the least mature constituent. MACD line inherits EMA12/26 seed diagnostics; signal/histogram inherit those plus signal EMA9 maturity. MACD does not become mature merely because its signal seed is mature. RSI/StochRSI inherit Wilder seed diagnostics; finite-window volume/volatility have no recursive seed.

RSI with gain>0 and zero loss is 100; loss>0 and zero gain is 0; both zero is 50 with `FLAT_INPUT`. StochRSI with zero RSI range is null with `ZERO_RANGE`, and invalid raw values break K/D smoothing windows. ATR may legitimately be zero; ATR-unit outputs then remain null with `ZERO_DENOMINATOR`. Zero volume is a valid observation; zero RVOL baseline is undefined. Constant log returns legitimately yield zero realized volatility.

Cross events require two consecutive valid feature observations. Equality alone does not trigger a cross. Oversold is strictly below 20; overbought strictly above 80. Record ordinary crosses and the qualifying facts (e.g. both current K and D below 20) separately. Event age counts sessions since the last observed event, with age 0 on the event day; null means none observed since initialization/reset, not that no historical event ever occurred.

### CMF calculation contract

Default to CMF20; configure the lookback to match the user's chart once known. The standard formula is documented in [Fidelity's CMF guide](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide/cmf), which uses 21 as its typical period; 20 here is a proposed TradeRadar default, not a reading of the screenshot settings. Use validated adjusted H/L/C and provider volume, inheriting corporate-action volume warnings. For a valid zero-range candle (H=L=C), set multiplier to 0 with `ZERO_RANGE_NEUTRAL` warning; do not treat missing/invalid data as neutral. A zero window volume sum yields null `ZERO_DENOMINATOR`. Require N contiguous valid OHLCV observations; missing either price or volume breaks this joint-input window. A positive zero-cross requires prior CMF<=0 and current CMF>0; negative is the reverse. Store event dates/ages under the same causal policy as momentum events. This is a volume-weighted price-location measure, not observed institutional cash flows.

### Missing sessions and invalid inputs

Use the existing exchange calendar to identify interior gaps. Start a new contiguous calculation segment after a missing/invalid required input, reseed recursive indicators, and rewarm rolling windows. Do not bridge gaps. Price and volume validity are independent: invalid price-basis observations must not erase otherwise valid volume averages. A stale latest bar can still have numerically valid features; expose freshness separately, and never present it as today's result.

### Provenance and knowledge time

Every result identifies the security ID, provider, session, calculation version, adjustment version, source segment start, input fingerprint and computation timestamp. Preserve source fetched-at observations in provenance. Computed historical values from today's corrected history are labeled reconstructed; they do not establish what was known on a past trading day.

## Interfaces and file ownership

Create `src/traderadar/features/` with:

- `contracts.py`: `FeatureValue`, `FeatureSnapshot`, `FeatureConfig`, and `FeatureBar` typed contracts. FeatureValue includes value, status, reasons, warnings, required/available bars and seed diagnostics. Status: READY, WARMUP, MISSING_INPUT, INVALID_INPUT, UNDEFINED.
- `inputs.py`: adjusted-input validation and independent price/volume segmentation.
- `trend.py`: EMA, regression slopes, distances, approach and ordering.
- `momentum.py`: RSI, StochRSI, MACD(12,26,9) and causal event history; reuse the trend EMA implementation for MACD price and signal series.
- `risk_volume.py`: true range, ATR, price changes, gaps, volume, CMF and RV.
- `levels.py`: completed-period extrema, causal confirmed pivots, dealing-range zones, support/resistance candidates and interaction metrics.
- `engine.py`: `compute_series(bars: Sequence[FeatureBar], config: FeatureConfig) -> list[FeatureSnapshot]`, pure and deterministic.
- `repository.py`: local bar reads and immutable snapshot persistence.
- `service.py`: `FeatureService.compute(symbols: Sequence[str] | None, since: date | None = None) -> FeatureComputeReport`; orchestrates selection, fingerprints, calculation and persistence.

Modify existing `db/models.py`, add migration `0004_feature_snapshots.py`, and extend `config.py`, packaged/sample defaults and `cli.py`. Tests mirror these boundaries. Do not refactor unrelated ingestion code.

## Storage and CLI behavior

Add `feature_snapshots`: id, security_id FK, provider, timeframe, session_date, version, config_fingerprint, input_fingerprint, computed_at and payload JSON. The typed payload contains adjustment version, source segment/observation timestamps, reconstructed flag, values, readiness diagnostics and provenance. Unique identity spans security/provider/timeframe/session/versions/configuration/input fingerprint. Index security/provider/timeframe/session and computed_at. Preserve prior rows; never overwrite a different fingerprint. Latest observation ordering uses aware datetimes, not ISO text ordering across EDT/EST.

Default computation selects current basic PASS active securities (currently 1,710, a changing count), without requiring general history READY. Explicit repeated `--symbol` permits any unambiguous cached security regardless of eligibility. `--all-cached` includes other active cached securities for partial features; reject combining it with `--symbol`. Unknown/ambiguous symbols return clear per-symbol errors.

Planned commands:

```bash
uv run traderadar features compute
uv run traderadar features compute --symbol AAPL --symbol SPY
uv run traderadar features compute --all-cached
uv run traderadar features compute --symbol AAPL --since 2026-01-01
uv run traderadar --format json features status --symbol AAPL
```

Default persistence writes each symbol's latest available completed-session snapshot; daily runs build a longitudinal record. `--since` additionally materializes reconstructed historical snapshots from that session through latest. Always load preceding initialization history; `--since` filters outputs, not calculation inputs. No automatic hundreds-of-thousands-row historical backfill during the default run.

Compute reports include selected/computed/reused/partial/failed counts, expected session, actual latest session, eligibility/history/freshness context and per-symbol results. `features status` reads persisted results without recomputation or providers. JSON uses null, never NaN/Infinity. A provider/cache fingerprint mismatch marks stored features outdated; corrected historical snapshots are retained for audit.

### Revision handling

For v1, favor correctness: read all available history for a selected security and fingerprint its used OHLCV/actions/price-basis/calendar/configuration. Identical fingerprints reuse stored results. Otherwise recompute the full series in memory; persist latest, requested `--since` dates, and all previously materialized dates whose dependency inputs changed. This handles append, revised bars, repaired gaps, prepended history and corporate-action and price-basis changes without an unsafe shortcut. Per-date dependency fingerprints include preceding recursive seed context but exclude later sessions; a future append must not rewrite earlier snapshots.

Optimized recursive checkpoints are deferred. Transactions commit per security; failures do not undo successful securities. Preserve restart idempotence and bounded per-security memory. Record runtime/row counts during broad offline validation without promising a hardware-independent speed threshold.

## Implementation tasks

### Task 1 — Input and result contracts

**Files:** create `features/contracts.py`, `features/inputs.py`, `features/__init__.py`; create `tests/test_feature_inputs.py`; modify configuration/default files.

**Interfaces:** produce FeatureBar/FeatureConfig/FeatureValue/FeatureSnapshot and `prepare_inputs(bars, config)` for the pure engine.

- [x] Add failing fixtures asserting adjusted OHLC consistency, invalid price/basis handling, duplicate/out-of-order date rejection, price/volume independence, XNYS gaps, and split-volume warnings.
- [x] Run `uv run pytest tests/test_feature_inputs.py -q`; confirm expected missing-interface failures.
- [x] Implement contracts, versioned fixed v1 defaults, validation and segmentation. Reject nonfinite data; preserve raw context and explicit missing reasons.
- [x] Run the targeted tests, Ruff and mypy; commit the input contracts.

### Task 2 — Trend indicators

**Files:** create `features/trend.py`, `tests/test_feature_trend.py`.

**Interfaces:** consume prepared inputs; return dated FeatureValue mappings for EMA and all trend/location outputs in the inventory.

- [x] Add failing golden fixtures: constant and linearly rising series, SMA seed, first valid indices, positive normalized slope, changing distance versus EMA slope, EMA side-cross, and EMA200 readiness/maturity at 200/500 bars.
- [x] Run the targeted test file and confirm expected missing-calculation failures.
- [x] Implement EMA, OLS, distances, approach and ordering; undefined denominators remain null; version seed policy.
- [x] Run `uv run pytest tests/test_feature_trend.py -q`; verify reference values with absolute/relative tolerance 1e-8; commit.

### Task 3 — Momentum and event timing

**Files:** create `features/momentum.py`, `tests/test_feature_momentum.py`.

**Interfaces:** consume prepared closes; return dated RSI/StochRSI/MACD FeatureValues plus event facts and ages.

- [x] Add failing fixtures for Wilder RSI, rising/falling/flat prices, first raw/K/D at 28/30/32, first cross comparison at 33, equality boundaries, 20/80 transitions, zero range, and gap-reset event age.
- [x] Add MACD golden fixtures asserting line/signal/histogram identity, first values at 26/34 bars, event comparisons at 27/35, equality boundaries, flat-series zeros, seed maturity inheritance, and full reseeding after gaps.
- [x] Run the targeted test file and confirm expected missing-calculation failures.
- [x] Implement causal events from current/prior observations; never scan future bars or fabricate a crossover from unavailable values.
- [x] Run `uv run pytest tests/test_feature_momentum.py -q`; golden numerical tolerance 1e-8; commit.

### Task 4 — Volatility, ranges and volume

**Files:** create `features/risk_volume.py`, `tests/test_feature_risk_volume.py`.

**Interfaces:** consume independently valid adjusted OHLC and provider volume; return inventory risk/volume outputs.

- [x] Add failing fixtures for TR/ATR seeds, prior-ATR denominators, signed gap/body/move, RV20/RV60 ddof=1, zero ATR, zero volume baseline, RVOL current-bar exclusion and corporate-action warnings.
- [x] Run the targeted test file and confirm expected missing-calculation failures.
- [x] Add CMF fixtures: closes at high/low/midpoint yield +1/-1/0; unequal volume gives correct weighting; first valid value at N; zero-range warning, zero-volume denominator, missing-input reset, configurable lookback and causal zero-cross ages.
- [x] Implement the formulas in the inventory; expose each baseline and validity reason.
- [x] Run `uv run pytest tests/test_feature_risk_volume.py -q`; golden numerical tolerance 1e-8; commit.

### Task 5 — Price levels, range zones and support/resistance

**Files:** create `features/levels.py`, `tests/test_feature_levels.py`; extend FeatureConfig and typed contracts with local pivot width (5), range swing length (50), candidate age (252) and display-band parameters.

**Interfaces:** consume prepared adjusted OHLC, current ATR and exchange sessions; produce dated levels, provenance, range bands, nearest candidates and interactions as defined above.

- [x] Add failing tests for week/month/year boundaries, holiday-shortened weeks, missing period coverage, IPO partial months, tied extrema and exact previous-period selection.
- [x] Add causal pivot tests proving confirmation is delayed five sessions; future append leaves previously calculated anchor/event facts unchanged. Cover tied pivots, missing high/low pair, zero-width range and gap reset.
- [x] Add tests for midpoint and band boundaries, out-of-range prices, nearest-level ranking, duplicate-source preservation, split-only price-basis consistency, ATR zero and interactions with previously known levels.
- [x] Run `uv run pytest tests/test_feature_levels.py -q`; confirm missing-calculation failures.
- [x] Implement period levels, pivots, range and candidate lifecycle using the contracts above; preserve known-at dates in every snapshot.
- [x] Run level tests and targeted Ruff/mypy; commit.

### Task 6 — Compose and persist revision-aware snapshots

**Files:** create `features/engine.py`, `features/repository.py`, `features/service.py`, migration `0004_feature_snapshots.py`; modify models; create `tests/test_feature_engine.py`, `tests/test_feature_storage.py`.

**Interfaces:** expose compute_series and FeatureService.compute as defined above; return typed reports for CLI consumption.

- [x] Add failing integration tests for partial IPO/recent histories, stale features, existing basic FAIL with explicit selection, per-security isolation, snapshot deduplication, restart after failure and preservation of the current database during upgrade.
- [x] Add append-versus-full, old raw/adjusted revision, split/action correction, prepended history and repaired-gap tests; assert numerical agreement and retention of superseded materialized rows. Test EDT/EST-aware observation ordering.
- [x] Run both targeted test files and confirm expected missing-service/schema failures.
- [x] Implement composition, default/explicit/all-cached selection, immutable schema, dependency fingerprints and conservative full-history recomputation. Retain per-feature explanations and reconstructed labels.
- [x] Run engine/storage tests plus existing migration tests; commit.

### Task 7 — Offline CLI, documentation and acceptance

**Files:** modify `cli.py`, README, `docs/milestone-3.md`, `docs/data-model.md`, `docs/configuration.md`, `docs/roadmap.md`; create `tests/test_feature_cli.py` and reference fixtures under `tests/fixtures/features/`.

**Interfaces:** CLI calls FeatureService only; status reads saved snapshots; use existing global format/config options.

- [x] Add failing CLI tests for defaults, repeated symbols, --all-cached conflict, --since initialization context, unknown symbols, empty DB, partial failures, unchanged-run reuse and JSON null serialization. Patch provider entry points to raise if invoked; assert eligibility rows unchanged.
- [x] Run `uv run pytest tests/test_feature_cli.py -q`; confirm expected missing-command failures.
- [x] Implement commands and documented exit codes: 0 for successful computations including explained partial features; 1 for actual selected-symbol/service errors; 2 for invalid CLI arguments.
- [x] Run focused feature tests, then `uv run pytest`, `uv run ruff check .`, `uv run mypy src/`, `uv build`; run installed-wheel CLI/migration smoke consistent with existing CI.
- [x] Run offline compute on AAPL/SPY, then current passing universe. Re-run unchanged and verify reuse/no duplicate rows; record actual coverage, partial-feature counts and runtime. This is numerical validation, not evidence of trading profitability.
- [x] Update documentation to implemented behavior only after checks pass; commit.

## Review focus and completion criteria

1. Corporate actions: Task 1/4/6 tests distinguish price adjustment from volume basis and invalidate altered prices/actions.
2. Short histories and gaps: Tasks 1–6 keep useful features without inventing warm-up values or bridging missing sessions.
3. Recursive corrections: Task 6 matches full recomputation and preserves prior observations, including prepended history.
4. Causal timing: Task 3/5/6 tests prevent future data from changing earlier event identities; reconstructed data remains labeled.
5. Operational isolation: Task 6/7 proves offline execution, eligibility independence, repeatability and per-security failure recovery.

Complete when every inventory output has a typed value/state, offline commands work against existing M2 storage, all materialized corrections retain provenance, and the acceptance checks pass. Recommendations and longitudinal trade-outcome assessment still belong to later milestones.

## Reference conventions

The [Fidelity indicator guide](https://www.fidelity.com/learning-center/trading-investing/technical-analysis/technical-indicator-guide) provides background on standard indicator families. The exact adjustment, initialization, convergence, event and missing-data rules above are TradeRadar v1 design choices; reference fixtures must pin those choices rather than assume another library's defaults match.

Validation: full offline suite, Ruff and strict mypy passed; daily/weekly broad computation covered 1,710 current basic PASS securities without errors. Partial features remain explicitly reported for short histories or undefined inputs.

Corrective implementation: separate 50-bar trailing swing ranges from five-bar local support/resistance candidates. Validate AAPL against the supplied daily screenshot; order-block boxes remain outside this correction. Calculation version changes to preserve prior results.

Correction acceptance: causal leg transitions, trailing extensions, missing/uninitialized anchors and gap resets; local pivot width must not alter dealing-range selection. Compare AAPL daily range high/low and all three bands against chart evidence, preserving old snapshots under their prior calculation versions.
