# Milestone 4 Implementation Plan

> **For agentic workers:** Implement task by task using scoped delegation or `superpowers:executing-plans`. Checkboxes track implementation; this plan is implemented; numerical defaults remain uncalibrated.

**Current score contract:** LONG_CALL_TIMING_V3; see the implemented timing revision
for80-point weights and freshness gates. Earlier75-point rules below are historical.

**Source revision:** October 13, 2026, including section15 tactical profiles and scenario-based selection.

**Goal:** Rank core EMA20/EMA50 pullbacks and tactical volume breakouts, first EMA50 bounces and EMA100/EMA200 bounces using local data, with explainable technical scores, thesis drafts and immutable evidence.

**Architecture:** Pure family evaluators consume validated feature observations and a bounded daily-price context. An offline scan service resolves eligibility, current feature dependencies and candidate identities, persists evidence per security, and supplies text/JSON CLI results. No providers, LLMs, option contracts or monitoring engine are invoked.

**Tech stack:** Python 3.12+, Pydantic, SQLAlchemy/Alembic, Typer, existing XNYS calendar and technical engine, pytest. No new runtime dependencies.

**Specs:** [Milestone 4 scope](../docs/milestone-4.md), [long-call strategy](long_call_strategy.md), [architecture](traderadar_architecture_plan.md).

## Global constraints

- Executable setup IDs: CORE_EMA20_PULLBACK, CORE_EMA50_PULLBACK, TACTICAL_VOLUME_BREAKOUT, TACTICAL_EMA50_FIRST_BOUNCE, TACTICAL_EMA100_BOUNCE, TACTICAL_EMA200_BOUNCE. Core A/B labels and section15 A/B labels are different namespaces. Shock/overreaction recovery and event-driven/rumor setups remain deferred until news/LLM intelligence exists.
- Project-local storage only, normally `.traderadar/`; never access `~/Library`.
- Use completed exchange sessions, aware America/New_York timestamps and immutable feature references. Preserve reconstructed-history labels.
- Scan never fetches data or silently computes/upgrades missing feature snapshots. Give actionable `data sync` / `features compute` explanations instead.
- Daily EMAs drive A/B. Optional weekly context never requires weekly EMA outputs.
- Price above EMA50/200, EMA alignment, oversold momentum and preferred proximity are ranking preferences, not universal gates.
- Core call preferences are superseded in Milestone6 by farthest viable expiry (preferably at least two years) /0.60–0.75 delta. Tactical profiles must not inherit mandatory delta/DTE ranges. Actual contracts, scenario P&L and option quality remain Milestone 6. No broker execution, news review, full SMC, valuation, scheduling or watch lifecycle in M4.

## Proposed v1 decisions

The numerical defaults below complete the scope's open scoring/classification decisions. They are initial engineering conventions, not calibrated profitability claims. Put them in validated configuration; changing them changes the strategy fingerprint. Do not reuse the full strategy's illustrative 90/80/70 score bands.

### Inputs and feature dependency contract

For each symbol load current basic eligibility, the expected completed session, current daily feature config/dependency fingerprint (including shared setup-context parameters), and the corresponding saved `FeatureObservation` row. Reuse the fingerprint matching logic from `FeatureService.status`/`features.repository.matching`, not merely the newest computation timestamp. Refactor a reusable observation resolver if necessary, retaining existing CLI behavior.

Required features per core-profile family: close, target EMA20/50, target distance percentage, target slope5, target approach velocity, ATR14 and daily high/low. Current eligibility must be PASS. Invalid/missing core values or stale/outdated/missing daily observations yield NOT_EVALUABLE with reasons; no score/rank. Explicit basically ineligible symbols likewise yield NOT_EVALUABLE, not an override. Unknown symbols are operational errors.

EMA50 slope10, EMA100/200 slopes, ordering/price location, StochRSI, RSI, volume/RVOL, MACD/CMF and range/reference levels are scoring or context inputs. Missing optional evidence lowers available score coverage, not numerical quality. Each feature needs READY/finite inputs; legitimate zero values remain usable. Initialized but seed-sensitive features can contribute with warnings in v1; missing maturity metadata produces a diagnostic warning. Never silently call them mature or discard an otherwise evaluable IPO solely for unavailable EMA200.

For core-profile membership, load the previous ten scheduled daily sessions plus current session of cached OHLCV. Do not fill gaps. If the prior ten completed closes are unavailable/invalid, pullback membership cannot be established: NOT_EVALUABLE with `PULLBACK_CONTEXT_INCOMPLETE`. Use the current split-only analytical basis consistently.

Weekly context is optional via `--weekly-context`. Resolve its own current completed-week dependencies. Missing/stale weekly data is a warning and contributes no score; it never blocks daily evaluation. Record exact optional weekly observation ID when used.

### Core family membership versus preferences

| Rule | A | B |
|---|---:|---:|
| Target | EMA20 | EMA50 |
| Preferred absolute distance | ≤3% | ≤5% |
| Outer classification band | ≤6% | ≤10% |
| Pullback context | Same rule for both: max(previous 10 closes) minus current close ≥0.5 × current ATR14, and at least one previous close was above the **current** target EMA |

The prior-close/current-EMA comparison is explicitly a current-reference pullback proxy, not a claim about historical EMA-side crossings. ATR must be positive for this membership rule; ATR=0 yields NO_SETUP (`NO_MEANINGFUL_PULLBACK`). Outer-band endpoints are inclusive. Failing membership is NO_SETUP, with no actionable rank; proximity preferences inside the band still affect score rather than exclusion.

Target slope≤0 does not remove a member: retain DEVELOPING with a trend warning. Both families can qualify simultaneously and remain independent symbol/family results. No failed A/B condition dispatches C.

### Core technical-only score: 75 points

Reserve **20 news points and 5 SMC points** from the eventual 100-point budget. M4 implements 25 proximity/approach + 20 trend + 20 StochRSI + 10 price/volume = **75 configured points**. The split of the original combined 15-point price/volume/SMC bucket into 10+5 is provisional and explicit. No missing SMC/news points are awarded or redistributed.

Let `clip(x)=max(0,min(1,x))`. Every component records name, value, observations, earned points, maximum, availability, reasons and warnings. A present contrary condition earns zero and remains available; absent/undefined input is unavailable and earns null.

| Component | Max | Exact initial rule |
|---|---:|---|
| Target proximity | 15 | `15*clip(1-abs(distance_pct)/preferred_distance)` |
| Approach | 5 | 5 if current target approach velocity>0, else 0 |
| Side of target | 5 | 5 if current close≥target EMA, else 0 |
| Target slope5 | 8 | 8 if target slope5>0, else 0 |
| EMA50 slope10 | 4 | 4 if >0, else 0; distinct longer-term trend preference, including B |
| EMA100 slope10 | 3 | 3 if >0, else 0 |
| EMA200 slope10 | 3 | 3 if >0, else 0 |
| EMA ordering | 2 | 2 for BULLISH ordering, else 0 |
| Recent StochRSI bullish cross | 10 | Last K/D cross direction ABOVE, age≤5 sessions: 10 if event-time K and D both<20, otherwise 5; valid event series with no qualifying cross: 0 |
| Recent K recovery above20 | 6 | Last K/20 cross direction ABOVE and age≤5: 6, otherwise 0 |
| Current K/D relationship | 4 | 4 if K>D and K<80, else 0 |
| Daily body/location | 4 | 4 if close>open and close≥(high+low)/2, else 0 |
| RVOL20 participation | 6 | `6*clip((RVOL20-0.5)/1.0)`; describe participation rather than automatically calling high volume bullish |

These deliberately simple curves are replaceable versioned defaults. Approach/side/proximity describe different facts within one bounded 25-point bucket. MACD, CMF, RSI and weekly context are explanatory only; do not add further correlated score points. Latest bearish cross and overbought conditions produce explicit warnings rather than an undocumented penalty.

Persist `earned_points` (sum available earned values), `configured_max=75`, `available_max`, `coverage=available_max/75`, and `technical_normalized=100*earned_points/available_max` when available_max>0; otherwise null. Also persist `full_strategy_max=100` and `deferred_max=25`. A missing optional component does not become zero evidence; rank coverage before normalized score to prevent a narrow evidence set looking strongest merely due to normalization.

### Fix the event-time evidence gap

Current `stochrsi_cross_location` describes the **current** oscillator location. It cannot prove that a historical cross occurred below20. Extend the shared momentum engine to persist the most recent K/D cross's event-time K/D, direction, session and location, plus availability state; retain existing fields for compatibility. Extend K/20 event evidence similarly if needed. If no event was observed in a fully initialized contiguous series, persist a known `event=None`, distinct from insufficient/invalid history.

Bump the feature calculation version and preserve old observations. Existing feature snapshots without the new contract are explicitly outdated/unsupported for event scoring until recomputed; scan does not invent event location or silently recompute it. Tests must distinguish today's location from event-time location and preserve causal prefixes after future appends.

### Core states and technical invalidation

- NOT_EVALUABLE: basic eligibility or core/history/dependency checks prevent evaluation.
- NO_SETUP: valid inputs but no meaningful pullback or outside the outer family band.
- DEVELOPING: a family member lacking one or more technical confirmation conditions.
- TECHNICAL_CONFIRMATION: member within preferred band, target slope5>0, a bullish K/D cross within5 sessions, current K>D and K<80, and close≥target EMA. All required confirmation inputs must be known. Score alone cannot cause this state.

Report named satisfied/missing confirmation conditions. B's stabilization is operationalized by the same close/target and momentum confirmation facts, not assumed BOS/CHoCH. A bearish most-recent cross fails the bullish-cross condition. These states are technical screening results, not actual call ENTRY READY.

For family members freeze an illustrative underlying invalidation reference from the minimum low over prior10 sessions plus current session, minus `0.5*ATR14`, requiring complete valid lows. Label `PULLBACK_LOW_MINUS_ATR`, persist calculation inputs and actual price basis. This is a thesis reference, not an option stop or instruction to trade. It does not mutate an earlier observation when later bars change the reference. Missing inputs yield null with a reason. M5 will decide watch transitions; M4 does not implement exits.

### Ranking and candidate identity

Rank only DEVELOPING/TECHNICAL_CONFIRMATION results: confirmation first, then descending coverage, descending technical_normalized, descending earned_points, symbol ascending, setup ID ascending, security ID ascending. Rank independently within each profile/score-contract group; do not claim core and tactical normalized scores are empirically comparable. Keep NO_SETUP/NOT_EVALUABLE in an assessments section with counts/reasons, separate from ranked candidates. `--limit` affects display only, never persistence or evaluation counts.

A candidate ID represents a **security/profile/setup/strategy-configuration stream**, not a fully modeled pullback episode. Generate UUID5 from fixed committed namespace + security ID + profile + setup ID + strategy version + configuration fingerprint. Daily observations share this ID; a later distinct pullback under the same configuration also shares it. Do not pretend this is a unique trade/recommendation ID. M5 can add watch/episode IDs; M6 adds exact contract recommendation IDs.

Use immutable observation identity: candidate ID + signal session + daily feature observation ID + optional weekly observation ID + bounded-price-context fingerprint + eligibility assessment fingerprint + outcome fingerprint. Repeated identical scans reuse rows. Revisions, state changes and configuration changes retain previous evidence. Observed-at is knowledge time; signal session is market time. Reconstructed feature inputs remain reconstructed candidate evidence.

## Section 15 integration: tactical technical setups

The added specification extends the core rules instead of replacing them. The following defaults are proposed deterministic implementation conventions where the source leaves a term qualitative. Keep them configurable, versioned and explicitly uncalibrated.

### Tactical volume breakout

Implement `setups/volume_breakout.py` with the source defaults: enabled=true, resistance_lookback=20, min_relative_volume=1.5, breakout_buffer_pct=0.5, require_stochrsi_rising=true, require_close_above_resistance=true.

- Resistance is the maximum high of the previous20 complete sessions, excluding current; label it PRIOR_20_SESSION_HIGH, distinct from a future-confirmed pivot or order block. Retain dates and provenance; missing any required candle means NOT_EVALUABLE.
- A fresh breakout requires prior close≤that same resistance threshold and current close>resistance×1.005. The current bar is excluded from resistance; do not compare yesterday against a newly recomputed historical threshold without retaining that reference.
- Require RVOL20≥1.5, with the existing previous20 volume denominator. Persist current/baseline volume and the distinction between activity and proven buying flow.
- Rising StochRSI means current K>previous K; both must be valid. This is distinct from K>D. Missing required momentum makes NOT_EVALUABLE, not false.
- A close meeting the above requirements with bullish candle body and close in the top25% of its range is TECHNICAL_CONFIRMATION; otherwise DEVELOPING. Zero-range cannot establish this close-location test. A signal is completed-bar confirmation, not proof tomorrow will not reverse.
- Invalidation reference: breakout resistance, with a configured 0.5×ATR buffer below it; document the close-below-reference condition. Negative news risk remains unassessed, not automatically cleared.

Use a separate TACTICAL_BREAKOUT_V1 technical score capped75: breakout location25 (15×clip(1-excess_pct/3), where excess_pct=100×(close/resistance-1)-buffer_pct; bullish body5; top25%-range close5); daily trend20 using the core trend budget with EMA20 slope5 as the8-point target; momentum20 (K rising10, K>D6, K<80 four points); participation10 (6×clip((RVOL20-1)/1), and volume>previous20 mean four points). No oversold-cross preference is implied for breakouts. Missing optional score components use the same coverage/null policy. Price location and participation are bounded buckets; do not add a second scored breakout-volume bonus.

### Tactical first EMA50 bounce

Implement `setups/ema50_bounce.py`; keep the ordinary core EMA50 pullback independent. The word "first" requires an episode, not just a recent touch counter.

Proposed causal episode rules:

1. EMA50 must be initialized. Three consecutive completed closes≥EMA50×1.05, with EMA50 slope5>0, arm an advance episode at the third close. Store episode origin and known-at dates. Sustained bars above the threshold do not continually reset/rearm it.
2. From the following session, a candle touches the EMA50 band when low≤EMA50×1.005 and high≥EMA50×0.995. Use each candle's own causal EMA50, not today's EMA applied retrospectively.
3. Count touches after the armed advance. Consecutive touching sessions count as one retest cluster; store touching-session count separately. A new cluster begins after at least one non-touching session.
4. First-retest candidate is the first cluster, within60 sessions after arming, evaluated during the cluster or within3 completed sessions of its start. Subsequent clusters do not become "first" merely because older touches fall outside a rolling window.
5. Retire the episode on close<EMA50×0.98 or age>60 sessions. Rearm only after a new qualifying three-close advance occurring after retirement. Do not invent a pre-cache episode or assume no earlier retests when history starts mid-episode.
6. First-touch evidence plus rising EMA50 establishes membership. Bullish body, close≥EMA50, and a valid recovering momentum condition (K rising or recent bullish K/D cross≤5 sessions) establish TECHNICAL_CONFIRMATION; otherwise DEVELOPING. Unknown episode history gives NOT_EVALUABLE.

Shared daily feature outputs: bars_since_ema50_touch, ema50_first_retest, ema50_touch_count (clusters), ema50_touch_session_count, distance_ema50_pct, bounce_confirmation, advance_episode_id, episode origin/known-at, prior_swing_high. Store input/config/version fingerprints. Prior swing high means a confirmed local swing known by the signal session. These fields are strategy-neutral technical context; core EMA50 remains valid for second/later retests.

Score the first-bounce technical member using the core EMA50 75-point component contract, labeled TACTICAL_FIRST_BOUNCE_V1. Do not award extra points solely for being first; firstness is classification evidence. Rank within its profile/score group.

### Tactical EMA100 and EMA200 bounces — included in M4

Add independent `TACTICAL_EMA100_BOUNCE` and `TACTICAL_EMA200_BOUNCE`, enabled by default. These are ordinary deeper support-bounce setups: **first retest is recorded but not mandatory**, unlike TACTICAL_EMA50_FIRST_BOUNCE. No recovery/news-based interpretation is inferred merely because price reaches a long EMA.

Reuse a parameterized bounce evaluator and shared episode context for target periods50/100/200, with independent states per target:

- Require valid daily target EMA, its slope5, ATR and complete target-specific episode/touch context. Rising target slope5 is required for these tactical bounce families, not a global universe filter. Missing EMA200/context excludes only that setup, leaving other families evaluable.
- Use the same proposed advance arming (three closes≥target×1.05), touch band±0.5%, episode timeout60 sessions, retirement close<target×0.98 and causal rearm rules as EMA50. Retests are separate clusters, not individual consecutive touching candles.
- A current retest cluster or a reaction within3 sessions of its start establishes the temporal window. Any cluster may qualify; persist cluster number/first-retest flag. Extended or failed clusters do not remain candidates indefinitely.
- Provisional preferred close distance≤5%, outer classification band≤10% for both long EMAs; boundaries inclusive. Membership requires the target-specific retest window, rising target and outer distance. These bands are configurable initial defaults, not an assertion of identical volatility across EMA periods.
- Bullish candle body, close≥target, valid K rise or bullish K/D cross within5 sessions, and preferred distance establish TECHNICAL_CONFIRMATION; otherwise a valid member is DEVELOPING. Unknown confirmation evidence stays explicit.
- Invalidation reference is the minimum observed retest-cluster low minus0.5×ATR at the signal. Preserve bounds/date/input provenance. Do not move the reference to fit option affordability. Targets use confirmed swing highs/known resistance under the shared thesis rules.

Use distinct TACTICAL_EMA100_BOUNCE_V1 / TACTICAL_EMA200_BOUNCE_V1 score contracts capped75. Reuse proximity25, StochRSI20 and price/volume10 rules with the respective target. Trend20 uses target slope5 eight points, target slope10 four points, each of the two other50/100/200 EMA slope10 preferences three points, and bullish ordering two points. Thus EMA100 references EMA50/200; EMA200 references EMA50/100. Do not score the same target slope10 again as background evidence. Keep score groups explicit.

Shared output names are parameterized: `bars_since_ema{N}_touch`, `ema{N}_first_retest`, `ema{N}_touch_count`, `ema{N}_touch_session_count`, `distance_ema{N}_pct`, `ema{N}_bounce_confirmation`, and `ema{N}_advance_episode` with origin/known-at/cluster dates. Required history is evaluated per EMA and episode; EMA200 seed sensitivity is surfaced under the existing allow-with-warning policy, not fabricated maturity.

A symbol may have independent EMA50/100/200 results simultaneously; do not silently select one target or double-count them as separate trades. Candidate identity includes exact setup/target; later monitoring and portfolio controls handle overlap. All bounce calculations are **daily-only**; optional weekly non-EMA context remains available.

### Shared historical-context computation

Implement `features/setup_context.py` to derive daily retest episodes, per-bar EMA50/100/200 touches, previous K and causal prior swing references from the existing full input history. No provider calls. Integrate with feature compute and fingerprints; bump the calculation version. Episode thresholds belong in a validated shared context config passed consistently from configuration, not divergent feature/strategy constants. Weekly calculation omits all EMA bounce episode fields; no weekly EMA reintroduction.

Preserve WARMUP/UNKNOWN history states and gap resets. Each target EMA begins its observable context only once its own history initializes; do not infer pre-initialization episodes. A newly observed, explicitly armed episode can be evaluated subsequently; an unarmed partial-history segment cannot assert a historical first retest. Repaired gaps, corrected prices and prepended history recompute affected context and preserve old observations. Scan reads saved context only; `features compute` remains the owner of this calculation.

### Thesis drafts and target provenance

Create `models/trade_thesis.py` with a typed `ThesisDraft`: security/profile/setup, signal spot, technical entry trigger, target candidates/selected target, invalidation price/reference, target_date, invalidation_horizon_days, status and missing inputs. Dates/horizons remain null unless supplied by explicit validated strategy configuration or known evidence; do not manufacture expected move timing from a swing high. Mark a complete scenario-ready thesis only when spot, target>spot, valid invalidation<spot and explicit dates/horizons exist.

Targets use known confirmed swing highs or prior-period resistance strictly above signal spot, preserving source ID/known-at/price basis. Prefer confirmed swing highs, then other known reference resistance, deterministic nearest-within-source ordering. Round-number levels may be optional user-configured steps (disabled by default), labeled heuristic. A two-year maximum is CACHED_HISTORY_HIGH, never automatically ALL_TIME_HIGH. No defensible target means target=null with an explanation; an underlying setup can still be worth watching. Freeze targets in observations; changes on later scans retain reasons and prior values. Recovery EMA20 targets remain deferred with the recovery setup.

### Explicit future boundaries from the update

- M5: monitoring lifecycle, target changes/reasons, episode/watch IDs, original/current/best scores and deadlines. No fabricated event states in M4.
- M6: `options/contract_selector.py`, `scenario_pricing.py`, `position_sizing.py`; core preferences versus unconstrained tactical strike/delta/DTE search. Scenario target/invalidation/sideways/delay/IV estimates, dividend/model assumptions, liquidity and fees, and total-premium-loss budgeting. Risk percentages1%/5% are examples, not mandatory limits. Never tighten a chart invalidation merely to fit a dollar budget.
- M8: rumor credibility/source/publication/status and official confirmation plus news/LLM interpretation. Event states RUMORED/VERIFIED_PENDING/CONFIRMED/REJECTED/EXPIRED require evidence and causal timestamps.
- M9: shock/overreaction recovery and catalyst-dependent tactical event execution after their news prerequisites. Large declines remain watch evidence, not automatic entries.

## Files and interfaces

Create:

- `src/traderadar/strategies/contracts.py`: `Profile` (CORE/TACTICAL), `SetupType` (six executable IDs), `ScanState`, `StrategyInput`, `ScoreComponent`, `TechnicalScore`, `CandidateAssessment`, `ScanReport`; typed `Strategy` protocol.
- `src/traderadar/strategies/config.py`: `LongCallConfig` and canonical configuration hashing; include thresholds/weights/version/seed policy. Reuse existing config precedence and project-root checks.
- `src/traderadar/strategies/scoring.py`: pure component calculation and total/coverage/rank-key helpers.
- `src/traderadar/strategies/long_call.py`: `evaluate_long_call(inputs: StrategyInput, config: LongCallConfig) -> list[CandidateAssessment]`, returning enabled core and tactical setup assessments independently.
- `src/traderadar/setups/volume_breakout.py` and `ema_bounce.py`: pure tactical detectors consuming saved shared context; parameterized EMA50/100/200 evaluation with thin named wrappers if useful, no duplicated algorithms or shock/event scaffolding.
- `src/traderadar/models/trade_thesis.py`: typed underlying thesis drafts and target provenance.
- `src/traderadar/features/setup_context.py`: causal retest episodes, prior K and target reference context integrated into shared feature computation.
- `src/traderadar/strategies/repository.py`: stable identities and immutable observation writes/reads.
- `src/traderadar/strategies/service.py`: `LongCallScanService.scan(symbols: Sequence[str] | None = None, *, weekly_context: bool = False, limit: int | None = None) -> ScanReport`.
- `src/traderadar/db/migrations/versions/0005_strategy_observations.py`.

Modify existing momentum/contracts/feature version for causal event evidence; feature observation resolver/service if necessary; DB models/database head; settings/sample+packaged defaults; CLI; documentation and CI wheel smoke. Tests mirror each boundary. No unrelated ingestion refactor.

## Persistence and commands

`strategy_candidates`: candidate_id string PK, security_id FK, profile CORE/TACTICAL check, six-setup ID check, strategy_version, config_fingerprint, created_at; unique security/profile/setup/version/config.

`strategy_observations`: id PK, candidate_id FK, signal_session, daily_feature_id FK, optional weekly_feature_id FK, input_fingerprint, observed_at, state, reconstructed flag, payload JSON. Unique(candidate_id,signal_session,input_fingerprint). Payload freezes eligibility, price context, score components, confirmation/invalidation evidence, unavailable assessments, source versions and references. NOT_EVALUABLE assessments with no daily snapshot are still persistable (nullable daily_feature_id), except unresolved/ambiguous symbol errors. Preserve all rows; no cascading deletion of decision evidence. Add candidate/session/time indexes; compare aware timestamps across EDT/EST.

Planned CLI:

```bash
uv run traderadar db upgrade
uv run traderadar features compute --timeframe both
uv run traderadar scan long-call
uv run traderadar --format json scan long-call --symbol AAPL --symbol SPY
uv run traderadar scan long-call --weekly-context --limit 25
```

Default selection: current active basic PASS securities. Explicit selections include explained failures; unknown/ambiguous symbols do not prevent successful peers. Add `--profile core|tactical|all` (default all) and repeated `--setup` validated against that profile; no --deep, no recovery/event selector, no historical scan/backtest option in M4. Text shows family/state, technical points/max/coverage, target EMA/distance, evidence and warnings. JSON includes ranked candidate groups keyed by profile/score contract, all assessments, operational errors, expected session, strategy version, evaluated/persisted/reused and per-state and per-profile/setup counts. Always distinguish scanner errors from normal NOT_EVALUABLE/NO_SETUP states. Exit0 for a completed scan including explained non-candidates; exit1 for operational errors; exit2 for invalid arguments/configuration. Help/status must not initialize storage.

## Implementation tasks

### Task 1 — Persist causal momentum and setup context

**Files:** momentum/contracts/engine version, features/setup_context.py; `tests/test_feature_calculations.py`, `tests/test_feature_service.py`.

- [x] Add failing fixture: bullish cross below20, later K/D above20; assert the historical event location stays oversold while current location changes.
- [x] Add no-event versus warm-up/invalid tests, equality boundaries, five-session age and append/revision prefix tests.
- [x] Add parameterized EMA50/100/200 episode tests for arming/rearming, first versus second clusters, same-cluster consecutive touches, timeout/breakdown, per-bar EMA, partial history, gaps/revisions, and weekly EMA-context omission. Add prior K/reference-level causal tests.
- [x] Extend the typed payload and bump feature version; retain existing current-location fields and old snapshots.
- [x] Run focused feature tests, Ruff/mypy. Recompute an offline fixture and demonstrate preserved prior-version rows. Commit.

### Task 2 — Strategy contracts and validated configuration

**Files:** strategy contracts/config, settings/defaults; `tests/test_strategy_config.py`.

- [x] Add failing tests for six setup IDs/two profiles, colliding display A/B labels, invalid thresholds/weights, score maxima75/deferred25, configuration hashing and defaults<YAML<env precedence.
- [x] Implement exact defaults above. Validate positive widths, outer≥preferred, nonnegative weights, cross age≥0 and supported feature/price-basis versions.
- [x] Reject unsupported seed policies; v1 is allow-with-warning. Define the fixed UUID namespace in code and pin it in identity tests.
- [x] Run configuration/contract tests and commit.

### Task 3 — Pure core/tactical detectors, scoring and thesis drafts

**Files:** scoring/long_call, setups/volume_breakout.py, setups/ema_bounce.py, models/trade_thesis.py; `tests/test_long_call_scoring.py`, `tests/test_long_call_setups.py`.

- [x] Add golden fixtures for each score component and exact boundary values, missing versus false/zero, normalization and coverage.
- [x] Add membership cases at ±3/5 preferences, ±6/10 outer bands, half-ATR pullback threshold, zero ATR, negative slopes, price below EMA200 and simultaneous A/B results.
- [x] Add confirmation fixtures with stale crosses, latest bearish cross, current versus event-time oversold location, unknown optional momentum and seed-sensitive trend warnings.
- [x] Add breakout fixtures excluding current bar from resistance, prior-known threshold, 0.5% buffer, RVOL1.5 equality, K-rise checks and failed reactions. Test first-bounce independence from ordinary B, ordinary EMA100/200 later-retest acceptance, per-target warm-up isolation, seed warnings, invalidations, simultaneous long-EMA setups and no duplicate target/background scoring, multiple setups/profile namespaces, tactical score boundaries, target provenance, unknown dates and cached-high versus ATH labels.
- [x] Implement evaluate_long_call and deterministic per-profile/score-group rank keys; no storage/provider imports in pure evaluation. Include explained technical invalidation reference.
- [x] Verify input immutability, component totals and full threshold matrix; commit.

### Task 4 — Observation resolution, persistence and scan service

**Files:** repository/service, reusable feature resolver as needed, models/migration/head; `tests/test_strategy_storage.py`, `tests/test_long_call_service.py`.

- [x] Add failing integration tests for missing/outdated/stale/core versus optional features, active/basic eligibility, explicit fail, unknown/ambiguous symbols and incomplete prior10 context.
- [x] Add identity/idempotence, correction/revert audit, feature FK retention, config-change identities, restart and per-security failure recovery tests.
- [x] Add daily-required/weekly-optional tests including weekly missing anchors, no weekly EMA requirement and aware EDT/EST ordering.
- [x] Implement read-only dependency resolution with batched lookups where practical, bounded price context, stable candidate streams including profile/setup/episode context and per-security transactions. Upgrade preserves existing securities/bars/features.
- [x] Verify repeated observations reuse rows and --limit cannot truncate stored evidence. Commit.

### Task 5 — CLI, documentation and acceptance

**Files:** CLI, README, scope/data-model/configuration docs, roadmap, architecture; `tests/test_long_call_cli.py`, CI wheel smoke.

- [x] Add failing tests for help/no-write, empty DB, repeated symbols, JSON null/no-NaN output, --limit validation, partial operational failure, assessments versus ranking and no C selector.
- [x] Patch all providers and LLM entry points to fail if called. Assert scan does not mutate daily bars/eligibility/features or silently initialize/upgrade storage.
- [x] Implement scan commands and clear text output. Explain that score coverage and technical confirmation do not certify news, fundamentals or contracts.
- [x] Run focused tests, then full `uv run pytest`, `uv run ruff check .`, `uv run mypy src/`, `uv build` and installed-wheel migration/CLI smoke.
- [x] Upgrade local DB, explicitly recompute current-version features, scan AAPL/SPY and broad current basic PASS universe. Record count/state/coverage/runtime; repeat unchanged and verify no duplicate observations. Compare representative scores to hand calculations, not claimed profits.
- [x] Mark docs implemented only after validation and commit. No publishing/push required.

## Review focus

1. Missing optional evidence cannot boost rank through normalization alone: coverage-first ranking and explicit component availability tests.
2. Today's oscillator location cannot rewrite an earlier crossover: Task1 event-time fixtures and Task3 scoring assertions.
3. Corrections/config changes cannot overwrite decisions or silently retain stale versions: Task4 identity/FK/dependency tests.
4. Daily/weekly scope and basic eligibility cannot drift into universal EMA gates or shock fallback: Task3/4/5 independent profile/setup, missing-weekly and no-recovery/event tests.
5. A stable stream ID cannot be mistaken for a unique trade/episode: schema/API documentation and Task4 cross-session identity tests.

## Completion criteria

Core and tactical technical scans work from current local features, rank eligible underlying candidates with exact transparent component rules, retain immutable candidate observations, and expose incomplete evidence without fabricating a full strategy score. Repeated runs are deterministic/restart-safe. No actual option recommendation, recovery/event-driven assessment, scenario P&L, position sizing, news sentiment or automated monitoring is delivered by this milestone.

## Plan alignment with the revised source

Section15 adds tactical setups without replacing core A/B. This plan includes its technical breakout/first-bounce additions now and establishes thesis/context interfaces for later options scenarios. It deliberately defers news-dependent recovery/rumors, option pricing, risk sizing and monitoring to their owner milestones. Before coding, review the proposed episode and scoring defaults above; the source video does not calibrate these values.

Scope update: EMA100 and EMA200 daily bounces are included alongside core EMA20/50 and tactical first EMA50 bounce. These longer-period setups do not require firstness or reactivate deferred Shock Recovery.

Implementation: LONG_CALL_TECHNICAL_V1.0.1, shared feature versionTECHNICAL_V1.2.0, migration0005. Full regression checks include real feature-event direction interoperability, finite positive invalidation, coverage/confirmation ranking and dependency+outcome audit identity.

## Implemented revision: expedited SMC and timing

See [the SMC/timing revision](milestone_4_smc_timing_revision.md). Move causal
EQL/EQH, BOS/CHoCH and sweep/reclaim into a follow-on Milestone4 revision,
rather than waiting for news intelligence. Add first-confirmation age, ATR
extension and explicit recovery stages. LONG_CALL_TIMING_V2 now uses80 technical
points; TECHNICAL_V1.3.1 supplies the evidence. The75-point sections above describe
the preserved original contract and are superseded for new scans by the linked
timing revision.


## Revision: 52-week eligibility and diversified technical scoring

**Goal:** Apply a mandatory recommendation gate after existing basic/history filters,
then score qualified pullbacks using RSI, MACD and Bollinger evidence while keeping80 technical points.
**Architecture:** The scan service computes a52-week gate from full cached daily bars;
pure setup evaluators consume its saved evidence. Versioned daily/weekly features provide
causal indicator history; new strategy fingerprints retain all previous observations.
**Tech stack:** Existing Python/Pydantic/SQLAlchemy/calendar engine; no new dependencies.
**Spec:** User-approved rules discussed in this session; timing remains40/80 points.

### Global constraints and review focus

- No changes to universe membership, basic eligibility or staged downloads. The new gate
  runs on tickers already selected by previous filters, before recommendation scoring.
- Use completed-session close and provider split-adjusted/dividend-unadjusted daily highs.
  Trailing52 calendar weeks end at the scan session; require all scheduled sessions in that window.
- Drawdown =100*(high-close)/high; strictly below40% passes; exactly40% and above fails.
  Missing/incomplete/invalid history is UNKNOWN and cannot yield a recommendation.
- Missing indicators stay unknown; known unmet conditions earn zero. No future bars,
  same-time pivots or undated bands may influence past evidence.
- News20 remains deferred. New contract LONG_CALL_TIMING_V3 / TECHNICAL_V1.4.1;
  old75/80-point observations remain immutable.
- Boundary40%, IPO history, missing sessions, recent-event aging, band zero variance,
  and repeated identical scans must have regression coverage.

### Task1: Post-filter52-week gate

Files: `strategies/eligibility.py`, `strategies/service.py`, `strategies/long_call.py`,
`strategies/config.py`; tests in `tests/test_strategy_eligibility.py` and service tests.
Interface: gate accepts full cached bars, expected completed session, market calendar
and configured maximum drawdown. Output PASS/FAIL/UNKNOWN with high/date, close,
drawdown, window boundaries and reasons; persist in eligibility_evidence.drawdown_52w.

- [x] Test high100/close60 fails, close60.01 passes, incomplete history unknown,
  future high ignored, bad latest close unknown and gate applied after earlier filters.
- [x] Add max_52week_drawdown_pct40 setting and gate; FAIL assessments become NO_SETUP,
  UNKNOWN become NOT_EVALUABLE. Neither can enter ranked results.
- [x] Validate corrections change observation evidence; identical scans reuse IDs.

### Task2: Momentum10 split across three indicators

Files: `features/momentum.py`, `strategies/scoring.py`, `strategies/config.py`,
`features/contracts.py`; targeted momentum and setup tests.

- [x] Persist RSI14 current/previous/two-back; MACD histogram current/previous/two-back
  and dated MACDline/signalcross evidence on both daily and weekly charts.
- [x] Core/bounce StochRSI5: recent bullish cross3, K recovery above20 one,
  K>D and K<80 one. Existing crossover location/age grading stays unchanged.
- [x] RSI2: strictly increasing over two consecutive candles one; inclusive40–65 one.
- [x] MACD3: histogram strictly increases for two consecutive candles two, including
  negative histograms; latest bullish signal crossover age0–1 one.
- [x] Breakout Stoch5 preserves its rising-K criteria:2.5 risingK,1.5 K>D,1 K<80.
  RSI/MACD criteria remain shared. Score momentum contributions once, within10.
- [x] Test real feature/scorer interoperability, warmup/missing versus knownfalse,
  RSI boundaries and bearish/old crossover rejection.

### Task3: Bollinger pullback location

Files: `features/bollinger.py`, `features/engine.py`, `strategies/scoring.py`;
`tests/test_bollinger_features.py` and setup tests.

- [x] Calculate20-period close SMA +/-2 population standard deviations, percentB
  and bandwidth on daily/weekly bars; zero-width bands produce unknown ratios.
- [x] Pullback location15: EMA proximity6, approachingEMA2, closeaboveEMA2, BB5.
- [x] BB5: latestclose at/belowmiddle1; touch/pierce datedlowerband and closeinside
  on one of latesttwo completed candles2; subsequent bullish candle closing above
  touch candle high/low midpoint2. Same-candle rejection cannot masquerade as later confirmation.
- [x] Breakouts keep their original15-point location contract; BB is context there,
  avoiding a lower-band bonus unrelated to the breakout setup.
- [x] Tests cover precise population variance, dated band values, age0/1 window,
  strict later follow-through, missing history and prefix replay invariance.

### Task4: Validation and reproducible ranked output

Files: README, configuration/M4 docs, this plan; `.traderadar/` output artifacts.

- [x] Run full pytest, Ruff, strict mypy and package build after integrating agents.
- [x] Recompute saved indicators for all existing basic-PASS symbols, daily and weekly;
  scan with weekly context without provider network requests.
- [x] Preserve the old shortlist; output20 distinct securities ranked by phase,
  confirmation, coverage and normalized score, with raw80-point score and drawdown.
- [x] Save CSV summary plus component breakdown for Excel; explain excluded/unknown
  gate counts and show the new20 in the final response.

Revision validation:318 tests, Ruff, strict mypy, source/wheel build and installed-wheel smoke passed.
Same-data comparison as of October12,2026 assessed1,707 symbols:1,379 pass the52-weekgate,
267 fail and61 lack sufficient valid history.688 qualifying setups across472 symbols;
26 technical confirmations. No scan errors. Top20CSV and componentCSV saved under .traderadar.


Freshness-adjusted ranking (FRESHNESS_MULTIPLIER_V1): retain the original
technical score out of80. With default category weights, quality=100 times
nonfreshness earned points/60; ranking=quality times(0.40+0.60 times freshness/20).
Actual category maxima support configured weights. Ranking is unavailable for
incomplete component evidence; phase, confirmation and coverage remain ordering
priorities. This changes ordering, not setup detection or historical observations.
The top20 summary CSV exposes original points, new ranking out of100 and old rank;
component exports retain categories. Ranking values are not success probabilities.


## Planned research follow-ups

The [quant implementation program](quant_research_implementation_plan.md) now
specifies the next improvements in detail. Data/outcome foundations precede any
claim that richer geometry/timing, relative-strength/regime context or SMC sequences
improve this screener. Those signals begin as versioned shadow outputs; the
current80-point and freshness-multiplier contracts remain frozen controls.
Contract economics belongs to M6, and portfolio selection is a separate output
from individual setup ranking. This section links plans only; it does not enable
new gates, weights, providers, broker actions or scheduled work.
