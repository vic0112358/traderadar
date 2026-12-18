# TradeRadar — Detailed Long Call Selection Criteria

**Specification date:** October 13, 2026  
**Strategy:** Buying calls with the **farthest available viable expiration, preferably at least two calendar years**, with liquidity and delta checks. This supersedes the original120–150 DTE preference.

> Find a fundamentally sound stock in a healthy bullish trend, ideally undergoing a controlled pullback toward rising support, showing early reversal confirmation, with a reasonably valued call option.

## Current implementation boundary

Milestone 4 implements **A — EMA20 Pullback** and **B — EMA50 Pullback** as offline
underlying screening. **C — Shock Recovery is deferred** until retrieved news and
LLM sentiment/materiality review are available. The full pipeline and 100-point
score below describe the eventual strategy; news, fundamentals, full SMC, option
selection and monitoring are not prerequisites to shipping the clearly labeled
technical-only M4 scanner. See [Milestone 4 scope](../docs/milestone-4.md).

## 1. Selection pipeline

1. Screen approximately **5,000–8,000 US-listed stocks and ETFs** for basic liquidity and data quality.
2. Compute shared technical features: EMA20/50/100/200, slopes, EMA proximity and approach velocity, RSI, StochRSI, ATR, volume, and market structure.
3. Classify setups: **EMA20 pullback**, **EMA50 pullback**, or **shock/recovery**.
4. Review SMC confirmation, fundamentals, fair value, news, and catalysts.
5. Rank the underlying using a **100-point setup score**.
6. For promising underlyings, evaluate **farthest-expiry calls, preferably at least two years, with delta 0.60–0.75** and a separate option-quality score.
7. Mark **ENTRY READY** when confirmation and risk conditions are met; otherwise monitor for seven calendar days by default.

## 2. Universe and liquidity filters

| Parameter | Initial criterion | Treatment |
|---|---|---|
| Security | US-listed stocks and ETFs | Required |
| Price | > $10 | Initial filter |
| 30-day average share volume | > 1 million | Initial filter; configurable, including ETF-specific exceptions |
| Market cap | ≥ $1 billion for stocks | Optional |
| Leveraged/inverse ETFs | Excluded | Configurable |
| Historical data | Enough for EMA200 and other indicators | Required |
| Price above EMA50 | Preferred, **not required** | Ranking feature |
| Price above EMA200 | Preferred, **not required** | Ranking feature |

**Do not hard-filter price above EMA50/EMA200.** Doing so would exclude deeper pullbacks and shock/recovery opportunities prematurely.

## 3. EMA trend and pullback criteria

| Indicator | Preferred condition |
|---|---|
| EMA20 slope | Positive over ~5 sessions |
| EMA50 slope | Positive over ~5–10 sessions |
| EMA100 and EMA200 slopes | Positive preferred |
| Price vs EMA200 | Above preferred for ordinary bullish setups |
| EMA alignment | EMA20 > EMA50 > EMA100 > EMA200 preferred |
| Price vs EMA20 | Approaching rising EMA20 from above |
| Price vs EMA50 | Approaching rising EMA50 from above |

**Preferred proximity:** EMA20 within **±3%**; EMA50 within **±5%**. These are ranking preferences, not universal hard filters.

```text
ema_distance_pct = (close - ema) / ema * 100
```

Measure **approach velocity** as the change in distance to the relevant EMA over recent sessions. Distinguish an EMA's positive slope from price moving toward or away from that EMA.

## 4. Stochastic RSI — entry timing

Use **StochRSI (14, 14, 3, 3)**, and track RSI14, %K, %D, crossover direction, and sessions since crossover.

| Signal | Interpretation |
|---|---|
| %K and %D below 20 | Oversold/watch |
| %K crosses above %D while both below 20 | Strong preferred bullish reversal signal |
| %K crosses above 20 | Momentum recovery confirmation |
| %K rising between 20 and 80 | Bullish momentum development |
| Above 80 | Potential extension; caution |
| Bearish crossover above 80 | Momentum deterioration warning |

**Preferred sequence:** pullback to a rising EMA → oversold StochRSI → bullish crossover. Momentum confirmation is a timing feature, not a mandatory exclusion rule.

## 5. Smart Money Concepts (SMC)

Implement or derive:

- Equal lows (**EQL**) and equal highs (**EQH**).
- Swing/internal highs and lows.
- Bullish/bearish **Break of Structure (BOS)**.
- **Change of Character (CHoCH)**.
- Liquidity sweeps and subsequent reclaims.
- Optionally order blocks, fair-value gaps, and premium/discount zones.

**Preferred bullish sequence:**

```text
EQL → downside liquidity sweep → reclaim → bullish StochRSI cross → bullish CHoCH/BOS
```

Not every candidate requires every SMC event. Confirmed pivots require future bars; ensure historical signals are timestamped when they actually became knowable, avoiding look-ahead bias. Validate signal behavior against reference charts before claiming indicator parity.

## 6. Fundamental quality and valuation

Assess profitability, revenue and EPS growth, ROE/ROIC, free cash flow, leverage, earnings quality, and revisions where available.

### Fair-value ensemble — provisional method weights

| Method | Weight |
|---|---:|
| Forward P/E vs own history | 20% |
| Forward P/E vs peers | 15% |
| EV/EBITDA vs own history | 10% |
| EV/EBITDA vs peers | 10% |
| FCF valuation | 15% |
| PEG valuation | 10% |
| DCF bear/base/bull | 15% |
| Analyst consensus | 5% |

Output a central fair value, low/high range, implied upside/downside, model dispersion, and confidence. Omit inappropriate/unavailable methods and renormalize. Use sector-specific methods where warranted (e.g., banks and REITs).

**Keep valuation and fundamental quality as independent assessments initially.** The original 100-point underlying score has not yet assigned separate fundamental/valuation weights. For historical research, use only inputs that were actually available at the time.

## 7. News and catalysts

Use retrieved public-source news and a local LLM to assess:

- Materiality and whether the event is genuinely new.
- Positive/negative/mixed/neutral direction.
- Impact score **0–10**, confidence, reasoning, and expected horizon.
- Material risks such as guidance cuts, dilution, lawsuits, regulatory developments, or adverse earnings.

Do not force events into a predefined catalyst taxonomy. Cache article provenance and model outputs. Material negative news requires review; a positive catalyst does not guarantee price appreciation.

## 8. Underlying long-call setup score (100 points)

| Component | Maximum points |
|---|---:|
| EMA proximity and approach | **25** |
| EMA slopes and trend | **20** |
| StochRSI | **20** |
| News and catalysts | **20** |
| Price, volume, and SMC confirmation | **15** |
| **Total** | **100** |

SMC is initially included under price/volume confirmation to avoid exceeding 100 points. Avoid double-counting correlated evidence. Weights are provisional and should be tested against subsequent outcomes.

### Suggested score interpretation (not backtested)

| Score | Interpretation |
|---|---|
| 90–100 | Excellent setup; review for entry |
| 80–89 | Strong candidate; monitor |
| 70–79 | Developing candidate |
| 60–69 | Weak or early setup |
| Below 60 | Low priority |

## 9. Option contract selection

| Parameter | Preferred criteria |
|---|---|
| Contract | Long call |
| Days to expiration | **Farthest viable expiry; preferably at least two years** |
| Delta | **0.60–0.75** |
| Bid/ask spread | Tight relative to premium |
| Open interest | Sufficient for reliable execution |
| Contract volume | Active trading preferred |
| Implied volatility | Reasonable relative to available history |
| Theta | Acceptable time decay |
| Breakeven | Plausible given expected stock move |
| Earnings | Account explicitly for upcoming announcements |
| Maximum loss | Entire premium paid |

Produce an **Option Quality Score separate from the Underlying Setup Score**. An attractive stock setup can still produce an unattractive call purchase if IV is expensive, spreads are wide, or the breakeven is implausible.

Exact bid/ask, OI, IV-percentile, and profit-target thresholds have **not** been finalized. Missing IV history should be flagged, not fabricated.

## 10. Entry confirmation and seven-day monitoring

Persist the original thesis, initial/current/best scores, missing conditions, invalidation criteria, and every observation. Monitor for **seven calendar days by default**, configurable.

**Illustrative progression (not historical market data):**

| Day | Score | Status |
|---|---:|---|
| 1 | 78 | Watching EMA50 pullback |
| 2 | 82 | EMA50 reached |
| 3 | 87 | Bullish StochRSI crossover |
| 4 | 94 | Bullish CHoCH confirmed; entry review |

Trigger an alert as soon as entry conditions are met, even before the seventh day. If support fails, news changes the thesis, or the setup becomes overextended, invalidate or downgrade it. Expiration means the original watch window ended, not necessarily that the security is fundamentally poor.

Suggested alert wording:

> **Entry conditions met.** The setup has been monitored for four days; momentum and structural confirmation have improved. Review the current option chain, execution costs, and risk before trading.

Avoid claiming any entry is guaranteed or objectively “ideal.”

## 11. Three long-call setup families

| Family | Characteristics | Preferred trigger |
|---|---|---|
| **A — EMA20 Pullback** | Healthy uptrend, shallow retracement to rising EMA20 | Support holds and momentum turns upward |
| **B — EMA50 Pullback** | Deeper correction to rising EMA50, stabilization | StochRSI reversal and bullish structure |
| **C — Shock Recovery** | Abnormal drop, possible valuation opportunity, uncertain trend | News reviewed, stabilization and reversal confirmed |

Shock/recovery detection must operate independently of bullish EMA trend filters. Large price drops are not inherently bargains.

## 12. Trade plan and exit management

Every candidate should include:

1. Entry trigger and evidence.
2. Underlying technical thesis invalidation level.
3. Contract-specific premium, breakeven, Greeks, liquidity, and maximum loss.
4. Profit-taking or scaling scenarios.
5. Time-based exit conditions before theta becomes excessive.
6. Adverse-catalyst and changing-market-regime exits.

**Exact numerical exit rules have not yet been finalized.** Avoid treating arbitrary option P&L stops as substitutes for the underlying thesis.

## 13. Implementation checklist

- [ ] US stock/ETF, price >$10, adequate volume and data history.
- [ ] EMA20 and EMA50 slopes positive or documented exception.
- [ ] EMA100/200 preferably rising.
- [ ] Near EMA20 ±3% or EMA50 ±5%, or separately classified shock setup.
- [ ] Price approaching support rather than accelerating away.
- [ ] StochRSI bullish/recovering.
- [ ] SMC structure, sweep/reclaim, CHoCH/BOS assessed.
- [ ] Fundamental quality and growth assessed.
- [ ] Fair-value range and confidence estimated.
- [ ] Material news/catalyst risk reviewed.
- [ ] Underlying setup score recorded and explained.
- [ ] Farthest viable expiry (preferably at least two years),0.60–0.75 delta call contracts examined.
- [ ] IV, bid/ask, OI, volume, theta, and breakeven evaluated.
- [ ] Entry and invalidation conditions specified.
- [ ] If not ready, seven-day monitoring watch created.
- [ ] Score, data provenance, and later outcomes saved for research.

## 14. Open decisions

- Precise options liquidity thresholds (OI, spread percentage, contract volume).
- How valuation and fundamental quality should influence final ranking without distorting the existing 100-point setup score.
- Numerical entry, position-sizing, profit-taking, and exit rules.
- Historical calibration of weights, score bands, and monitoring triggers.
- How to handle stale/unavailable options and fundamental data.

**Summary:** TradeRadar's long-call scanner seeks high-quality bullish setups at favorable technical entry locations, with momentum/structure confirmation, reasonable underlying valuation, and an appropriately priced long-dated call at the farthest viable available expiry. The scanner ranks and monitors opportunities; it does not automatically place trades.

---

# 15. Additional Long-Call Setups and Scenario-Based Option Selection

**Source:** [YouTube strategy walkthrough](https://www.youtube.com/watch?v=gq_vKAwUj-E&t=740s)

**Implementation status:** Proposed enhancements to the TradeRadar long-call strategy.

## 15.1 Design Principles

TradeRadar must support two independent long-call profiles:

| Profile | Core Long Call | Tactical Long Call |
|---|---|---|
| Objective | Multiweek/monthly bullish move | Short-term technical or event-driven move |
| DTE | Farthest viable expiry, preferably at least two years | Based on expected move timing |
| Delta | 0.60–0.75 preferred | No mandatory delta range |
| Strike | Usually ITM | ITM, ATM, or OTM |
| Entry | EMA pullback/reversal | Breakout, bounce, recovery, catalyst |
| Selection | Technical + option quality | Scenario P&L + risk budget + liquidity |

Both profiles must reuse the same market data, technical indicators, fundamental valuation, news intelligence, and opportunity-monitoring infrastructure.

Do not replace the existing long-call rules. Implement tactical trading as a configurable extension.

## 15.2 Setup A — Volume Breakout

**Objective:** Identify stocks breaking above established resistance with increased buying activity.

### Detection criteria

- Price closes above a confirmed resistance level.
- Breakout volume exceeds recent average volume.
- Relative volume (RVOL) increases.
- StochRSI is rising, preferably without being extremely overbought.
- Price action confirms the breakout rather than immediately reversing.

### Suggested configurable parameters

```yaml
volume_breakout:
  enabled: true
  resistance_lookback: 20
  min_relative_volume: 1.5
  breakout_buffer_pct: 0.5
  require_stochrsi_rising: true
  require_close_above_resistance: true
```

These thresholds are initial implementation defaults, not values specified in the video or empirically validated.

### Profit targets

Calculate candidate targets using:

- Previous swing highs.
- Established resistance levels.
- All-time highs where appropriate.
- Psychological round-number resistance.

### Invalidation

- Price closes back below breakout support.
- Breakout fails on strong selling volume.
- Material negative catalyst invalidates the thesis.

Avoid using resistance levels that were not known at the time of the signal.

## 15.3 Setup B — First EMA50 Bounce

**Objective:** Detect the first meaningful pullback to EMA50 following an established bullish advance.

### Additional criteria

- EMA50 is rising.
- Stock previously traded meaningfully above EMA50.
- Price approaches or touches EMA50.
- This is the first meaningful retest following the prior advance.
- StochRSI is low or recovering.
- Bullish price reaction develops near EMA50.

### New features

- `bars_since_ema50_touch`
- `ema50_first_retest`
- `ema50_touch_count`
- `distance_ema50_pct`
- `bounce_confirmation`
- `prior_swing_high`

### Target

Prefer previous swing highs or all-time highs when the chart supports those targets.

### Invalidation

Loss of EMA50 support or the relevant structural swing low.

Do not assume every first EMA50 retest produces a bounce.

## 15.4 Setup C — Overreaction Recovery

**Objective:** Find stocks experiencing an unusually large decline where selling pressure may be exhausting and a technical recovery becomes plausible.

### Detection criteria

- Large decline, gap-down, or ATR-normalized abnormal move.
- Identify the underlying catalyst.
- Determine whether the decline reflects temporary sentiment or potentially permanent fundamental deterioration.
- Wait for evidence of stabilization.
- Look for a meaningful bullish recovery candle.
- Confirm improving momentum or market structure.

### Recovery candle features

- Positive daily return.
- Strong bullish candle body.
- Close near the session high.
- Volume expansion preferred.
- Improvement relative to recent selling pressure.

### Mean-reversion target

Use the EMA20 as one possible recovery target when price is substantially below it.

**Important:** The EMA20 itself moves. A recovery toward EMA20 can occur through price appreciation, sideways consolidation, or a declining EMA20.

Therefore, recompute the target during monitoring rather than assuming the original EMA20 value remains fixed.

### Invalidation

- New significant lows.
- Continued high-volume selling.
- Deteriorating fundamentals.
- New material adverse information.

A large decline alone must never trigger an entry-ready signal.

## 15.5 Setup D — Event-Driven / Follow the Rumor

**Objective:** Detect potentially material events that could produce a short-duration directional move.

Examples include possible index inclusion, major corporate announcements, regulatory decisions, and other market-moving developments.

### Required features

- Event description.
- Original source and publication timestamp.
- Official confirmation status.
- Expected event date.
- Estimated directional impact.
- Confidence in event credibility.
- Event cancellation/failure risk.
- Potential gap and implied-volatility risk.

### Event status

```text
RUMORED
    ↓
VERIFIED_PENDING
    ↓
CONFIRMED / REJECTED / EXPIRED
```

An unverified rumor must not be represented as a confirmed fact.

### Entry criteria

- Material catalyst identified.
- Source credibility evaluated.
- Technical setup supportive.
- Expected event timing identified.
- Options liquidity acceptable.
- Scenario risk within budget.

### Exit criteria

- Event occurs.
- Event is rejected or disproven.
- Target reached.
- Thesis invalidated.
- Risk budget exceeded.
- Event deadline passes.

These trades may involve significant overnight gaps, IV crush, and complete premium loss. The system must explicitly report those risks.

## 15.6 Scenario-Based Options Contract Selector

**Major architectural addition.**

Do not select calls solely from a fixed delta or DTE range.

For tactical setups, determine the trade thesis before choosing the contract.

### Step 1 — Define the underlying trade

Required inputs:

```python
TradeThesis(
    ticker="XYZ",
    spot_price=200.00,
    target_price=220.00,
    invalidation_price=190.00,
    target_date="YYYY-MM-DD",
    invalidation_horizon_days=10,
)
```

### Step 2 — Retrieve available calls

Evaluate multiple:

- Expirations.
- Strikes.
- Deltas.
- Premiums.
- Bid/ask spreads.
- Implied volatilities.
- Open-interest and volume levels.

### Step 3 — Calculate scenario P&L

For each contract estimate:

1. Profit if the underlying reaches the target by the target date.
2. Loss if the underlying reaches invalidation by the assumed stop date.
3. Profit/loss if the stock moves sideways.
4. Profit/loss if the move is delayed.
5. Profit/loss under IV expansion or contraction.
6. Maximum possible premium loss.

Use a documented option-pricing model, appropriate dividend assumptions, and explicit volatility scenarios.

These are theoretical estimates, not guaranteed execution outcomes.

### Step 4 — Rank contracts

Evaluate:

- Projected target profit.
- Projected stop loss.
- Reward-to-risk ratio.
- Probability assumptions, where defensible.
- Maximum premium at risk.
- Bid/ask spread.
- Liquidity.
- Time decay.
- IV sensitivity.
- Contract affordability.

Avoid selecting a far-OTM contract merely because its premium is inexpensive.

## 15.7 Position Sizing — Size for Zero

Support a configurable risk budget based on total account equity.

```yaml
risk_management:
  max_account_risk_pct: 1.0
  size_for_zero: true
  max_simultaneous_long_call_risk_pct: 5.0
```

These are example configuration values, not prescribed account-risk limits.

Calculate:

```text
Maximum premium budget =
Account equity × Allowed risk percentage
```

For long calls, the entire premium plus transaction costs can be lost.

Position size must respect the maximum-premium-loss budget even when a technical stop is planned.

## 15.8 Technical Invalidation Before Dollar Stop

Define the stop level using the underlying chart first.

Possible invalidation references:

- EMA support failure.
- Breakout support failure.
- Recent swing low.
- Structural support breakdown.
- Failed recovery.
- Material catalyst change.

Then estimate the option loss at that underlying price and expected date.

If the projected loss is unacceptable, reject the trade or reduce position size.

Do not arbitrarily move the technical stop closer merely to make the dollar risk appear smaller.

## 15.9 Profit Targets and Exit Management

Every proposed trade should include:

- Underlying entry price.
- Underlying target price.
- Technical invalidation price.
- Expected target date.
- Estimated option profit at target.
- Estimated option loss at invalidation.
- Maximum premium loss.
- Time-based exit.
- Event-based exit, if applicable.

Support profit targets based on previous highs, resistance, EMA mean reversion, or catalyst-driven scenarios.

Targets may be updated when the market structure or moving averages change, but changes must be logged with their reasons.

## 15.10 Required Package Changes

```text
src/traderadar/
├── setups/
│   ├── volume_breakout.py
│   ├── ema50_bounce.py
│   ├── shock_recovery.py
│   └── event_driven.py
├── options/
│   ├── contract_selector.py
│   ├── scenario_pricing.py
│   └── position_sizing.py
├── models/
│   └── trade_thesis.py
└── strategies/
    └── long_call.py
```

The setup modules should identify and explain opportunities. The options engine should evaluate contracts independently.

## 15.11 Monitoring Integration

All new setups must integrate with TradeRadar's existing opportunity lifecycle:

`DISCOVERED → WATCHING → DEVELOPING → ENTRY_READY → EXPIRED/INVALIDATED`

Store:

- Setup type.
- Entry thesis.
- Target and invalidation.
- Original score.
- Current score.
- Best score.
- Daily signal history.
- Option-contract scenario estimates.
- Event deadlines.
- Monitoring expiration.

Allow multiple independent opportunities for the same ticker.

## 15.12 Testing and Validation

Add unit and integration tests for:

- Breakout resistance calculations.
- Relative-volume detection.
- First EMA50 retest detection.
- Recovery candle classification.
- Event-status transitions.
- Options scenario pricing.
- IV sensitivity.
- Maximum-loss calculations.
- Position sizing.
- Target and invalidation monitoring.

Backtest each setup separately before comparing performance.

Avoid survivorship bias, look-ahead bias, and using revised news or fundamentals that were unavailable at the historical decision time.

The four winning examples in the source video are illustrative and do not establish statistical profitability.

## 15.13 Implementation Priority

| Priority | Enhancement |
|---|---|
| P0 | Trade thesis model: target, invalidation, expected date |
| P0 | Scenario-based options contract evaluation |
| P0 | Risk-budget position sizing |
| P1 | Volume breakout setup |
| P1 | First EMA50 bounce detection |
| P1 | Overreaction recovery enhancements |
| P2 | Event-driven rumor/catalyst setup |
| P2 | Historical validation and scoring calibration |

**Design requirement:** Preserve the revised core farthest-expiry long-call profile, preferably at least two years. Add the tactical profile without changing its established defaults.

All strategies must remain read-only decision-support tools. No autonomous order execution.
