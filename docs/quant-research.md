# Offline quant research guide

TradeRadar includes explicit research commands for data quality, immutable scan
exports, underlying outcomes, chronological validation, technical context,
option economics and paper portfolio selection. These are research tools, not a
validated trading strategy. The original strategy observations and technical
ranking remain the baseline. Shadow geometry, relative strength and SMC outputs
do not add points or silently replace production rankings. The technical score
and its freshness-adjusted ranking are not success probabilities.

Commands are registered in `src/traderadar/quant_cli.py`. Run from the project
root; JSON input files must remain inside that project. Put the global output
option before the command group:

```bash
uv run traderadar db upgrade
uv run traderadar --format json paper recommendations
```

The configured database and project-local data directory remain authoritative
(default `.traderadar/`). Option imports, research artifacts and portfolio records
use subdirectories there; no `~/Library` runtime storage is needed. Explicit
mutating commands create observations. Listing recommendations or scenarios does
not import quotes, fill recommendations or fetch market data.

## Command map

| Commands | Inputs and behavior |
| --- | --- |
| `reports capture --file scan.json` | Capture an existing `ScanReport`; its persisted strategy observation IDs and frozen evidence must match the database. |
| `reports export --scan-id ID --limit 20` | Write a ranking export from a captured scan. Optional `--output-dir PATH`. |
| `data quality [--since YYYY-MM-DD] [--stage STAGE]` | Inspect retained quality evidence. |
| `data inspect-receipt ID` / `data replay-receipt ID` | Inspect or replay retained receipt evidence. |
| `data diagnose --symbol SYMBOL --session YYYY-MM-DD` | Explicit provider diagnostic; this command can access Yahoo and is not an offline replay. |
| `outcomes collect --through YYYY-MM-DD [--policy policy.json]` | Collect hypothetical underlying-share labels from stored observations and bars. |
| `outcomes report --strategy-version VERSION --from DATE --to DATE` | Report underlying outcomes; optional repeated `--outcome-id ID` fixes the input set. |
| `validation register --spec trial.json` | Preregister a chronological research trial. |
| `validation run --trial ID` | Evaluate its registered inputs and report coverage/limitations. |
| `research geometry --observation-id ID --run-id ID` | Frozen target, invalidation and timing context. |
| `research smc --observation-id ID --run-id ID` | Shadow level lifecycle and sequence context. |
| `research relative --observation-id ID --run-id ID --mapping mapping.json` | Relative context using explicitly mapped, locally stored benchmark bars. |
| `options import --file batch.json` | Validate and retain an offline exact-contract quote batch. |
| `options assess --candidate-id ID --asof TIMESTAMP` | Assess imported observations; provide exact legs, verified thesis and pricing inputs as described below. |
| `options scenarios --assessment-id ID` | Read persisted sensitivity results. |
| `paper recommend --assessment-id ID --at TIMESTAMP` | Persist a recommendation from an eligible, verified assessment. |
| `paper recommendations` | List recommendations and derived lifecycle status. |
| `paper mark --asof TIMESTAMP` | Explicitly advance hypothetical fills, marks and outcomes using available imported quotes. |
| `paper outcomes --recommendation-id UUID` | Read both outcome tracks for that exact recommendation. |
| `portfolio assess --file cohort.json` | Persist a separate diversity-selection run. |
| `portfolio explain --run-id ID` | Read its constraint decisions. |
| `portfolio allocate --run-id ID --budget 1000 --currency USD` | Persist an integer paper allocation from exact imported contract economics. |

Underlying outcome labels are separate from option P&L. Daily bars do not supply
historical option quotes. Validation output is evidence about the supplied
sample and coverage, not automatic approval to trade.

## Option import files

Money, strikes and multipliers use decimal strings. Option premiums are currency
per share; multiply by the contract multiplier and signed quantity for position
cash amounts. IV is an annualized fraction (`0.25` means 25%). Greeks use theta
in currency/share/calendar-day and vega in currency/share/one volatility
percentage point. Missing fields mean unknown, including missing volume and OI;
they do not mean zero.

Use timezone-aware timestamps with explicit New York EDT/EST offsets. Quote time
(`source_as_of`), retrieval time (`fetched_at`) and system availability time
(`known_at`) are distinct and ordered. Import arrival never replaces quote time.
Use stable record IDs when replaying an artifact. Contract identity includes
security, expiry, right, strike, multiplier, deliverable and adjustment version.

The following `records.json` is a **structural fixture**, not a real market quote
or earnings calendar. Replace every observation with legitimate retained source
evidence before using it for research. `security_id` must already exist locally.
The contract, quote and analytics IDs are linked explicitly.

```json
[
  {
    "contract": {
      "id": "11111111-1111-4111-8111-111111111111",
      "security_id": 1,
      "provider_contract_id": "fixture-call-100-20261120",
      "right": "CALL",
      "expiration": "2026-11-20",
      "strike": "100",
      "multiplier": "100",
      "exercise_style": "AMERICAN",
      "settlement": "PHYSICAL",
      "currency": "USD",
      "deliverable_id": "fixture-security-1-standard-100-shares",
      "adjustment_version": "STANDARD",
      "standard_deliverable": true,
      "valid_from": "2026-10-01T09:30:00-04:00"
    },
    "quote": {
      "id": "22222222-2222-4222-8222-222222222222",
      "contract_id": "11111111-1111-4111-8111-111111111111",
      "batch_id": "fixture-batch-1",
      "source_as_of": "2026-10-16T10:00:00-04:00",
      "fetched_at": "2026-10-16T10:00:00-04:00",
      "known_at": "2026-10-16T10:00:00-04:00",
      "bid": "2.00",
      "ask": "2.10",
      "bid_size": 10,
      "ask_size": 10,
      "underlying_price": "100",
      "underlying_asof": "2026-10-16T10:00:00-04:00",
      "market_session": "OPEN",
      "feed_delay_seconds": 0
    },
    "analytics": [
      {
        "id": "33333333-3333-4333-8333-333333333333",
        "quote_id": "22222222-2222-4222-8222-222222222222",
        "iv": 0.25,
        "greeks_source": "PROVIDER",
        "model_version": "fixture-source-only"
      }
    ],
    "events": [
      {
        "id": "44444444-4444-4444-8444-444444444444",
        "security_id": 1,
        "event_type": "EARNINGS",
        "date": "2027-01-15",
        "session_timing": "AFTER_CLOSE",
        "confidence": "CONFIRMED",
        "known_at": "2026-10-16T10:00:00-04:00",
        "retrieved_at": "2026-10-16T10:00:00-04:00"
      }
    ]
  }
]
```

Wrap records in the versioned envelope. This example computes the required
canonical SHA256 with the same helper as the importer:

```bash
uv run python - <<'PY'
import json
from pathlib import Path
from traderadar.options.imports import checksum
records = json.loads(Path("records.json").read_text())
envelope = {
    "schema_version": "1", "batch_id": "fixture-batch-1",
    "request_id": None, "producer": "offline-fixture",
    "produced_at": "2026-10-16T10:00:00-04:00",
    "coverage_start": "2026-10-16T10:00:00-04:00",
    "coverage_end": "2026-10-16T10:00:00-04:00",
    "records": records, "checksum": checksum(records)
}
Path("batch.json").write_text(json.dumps(envelope, indent=2))
PY
uv run traderadar --format json options import --file batch.json
```

The default limit is 10 MB and 10,000 records. The CLI uses atomic rejection;
service callers may explicitly opt into partial batches with per-record reasons.
Reimporting identical batch bytes is a no-op. Reusing a batch ID with different
bytes is a conflict. Successful raw artifacts and manifests are retained under
`.traderadar/options/imports/`; failures receive a quarantine reason artifact.
Successful fixture ingestion establishes offline functionality, not live coverage.

## Assess an exact contract

An immutable thesis reference has the form `strategy-observation:<integer ID>`.
It must identify an existing observation of the supplied candidate, with a
nonempty frozen daily snapshot and thesis. The observation and causal target
references must already be known at `--asof`. Arbitrary thesis IDs, future
observations and mismatched securities cannot support a paper recommendation.
The frozen thesis payload and hash, quote IDs, and pricing assumptions are kept
with the assessment.

Example `pricing.json` provides explicit annual rate and continuous dividend
yield assumptions. A zero dividend yield is an assertion requiring evidence,
not a default substitute for an unknown dividend calendar.

```json
{
  "rate": 0.04,
  "dividend_yield": 0.0,
  "dividend_schedule_known": true,
  "discrete_cash_dividends": false,
  "steps": 300,
  "version": "crr-american-continuous-yield-v1"
}
```

```bash
uv run traderadar --format json options assess \
  --candidate-id CANDIDATE_UUID \
  --thesis-id strategy-observation:123 \
  --contract-id 11111111-1111-4111-8111-111111111111 \
  --asof 2026-10-16T10:00:00-04:00 --pricing pricing.json
uv run traderadar --format json options scenarios --assessment-id ASSESSMENT_UUID
```

Replace candidate/observation placeholders with actual database identities.
For a matched put credit spread, use `--legs legs.json` instead of
`--contract-id`. Both referenced contracts must have been imported:

```json
[
  {"contract_id": "SHORT_PUT_CONTRACT_ID", "signed_quantity": -1},
  {"contract_id": "LONG_PUT_CONTRACT_ID", "signed_quantity": 1}
]
```

The short put must have the higher strike; expiry, deliverable, multiplier,
security, currency and adjustment terms must match, with opposite equal
quantities. Leg quotes must be aligned within 30 seconds. Entry credit uses
short bid minus long ask. Scenario results subtract observed entry/exit
half-spreads once from model-mid changes; paper side-price accounting already
includes the spreads and subtracts only its separate fees.

Provisional liquidity checks include 60-second open-session age, 30-second
underlying synchronization, displayed size, feed delay, absolute width and
relative width. These are explicit research thresholds, not a validated universal
liquidity score. Closed quotes are dated snapshots, never live entry evidence.
Missing size, one-sided markets, halts, stale observations and unknown feed delay
remain visible reasons for failed readiness.

Scenarios vary spot, time and IV, including 5/10/20-session horizons and separate
expiry payoff. Defensible frozen thesis references supply spot cases when
available; fallback percentage cases are research assumptions. Probabilities and
probability-weighted expected value remain null. IV percentile needs comparable
real IV history; stock volatility cannot stand in for that history.

## Paper identifiers and lifecycle

```bash
uv run traderadar --format json paper recommend \
  --assessment-id ASSESSMENT_UUID --at 2026-10-16T10:00:00-04:00
uv run traderadar --format json paper recommendations
uv run traderadar --format json paper mark --asof 2026-10-19T16:00:00-04:00
uv run traderadar --format json paper outcomes --recommendation-id RECOMMENDATION_UUID
```

A candidate UUID identifies a strategy stream; an observation integer identifies
frozen technical evidence; an assessment UUID identifies option analysis; a
recommendation UUID identifies one paper recommendation. Use the recommendation
UUID for fills, marks and outcomes. Repeating recommendation creation for the
same assessment returns its persisted identity. Import/restart replay must not
create another hypothetical fill.

Entry waits for the first eligible sized next-session quote within the entry
window, using ask for long legs and bid for short legs. No eligible quote means
unfilled, not reconstructed. The service supports frozen target/invalidation and
time-stop policies; the current `paper recommend` CLI exposes assessment and
creation time only. Recommended-exit and independent hold-to-expiry outcomes
remain separate. Missing observations remain missing. PCS physical assignment
and expiry settlement remain unassessable; a modeled terminal payoff is not
proof of an achievable assignment outcome. Actual fills are separate optional
manual service inputs, never inferred from a paper recommendation; there is no
order-placement command.

## Other JSON inputs and limits

Relative mapping files are lists of `BenchmarkMapping` objects with
`security_id`, `benchmark_id`, `role` (`market`, `sector`, `comparable`),
`asset_type` (`STOCK`, `ETF`), `version`, `effective_from`, aware `known_at`,
`source` and `evidence_hash`. Benchmark history must exist locally. Missing or
incompatible history produces explicit coverage gaps.

Trial specifications follow `validation/contracts.py:TrialSpec`: hypothesis,
explicit dataset coverage, policy hash, strategy versions, chronological
train/test folds, a later holdout and exact outcome IDs. The minimum embargo is
20 sessions. Reconstructed current-universe evidence does not become strict
point-in-time evidence by changing a label; the latter requires verified
membership, identity and availability metadata.

Portfolio files follow `portfolio/service.py:CohortInput`: `asof`, `policy` and
`candidates`, with optional `returns`, `holdings`, `sectors`, `positions`,
`contracts`, `shared_report_id` and `source_ids`. Policy requires
`strategy_profile` and `score_contract`. Candidates retain the existing
`CandidateAssessment` schema. Return samples, dated holdings/sector snapshots
and exact contract economics have separate typed schemas in
`portfolio/contracts.py`. Missing exposure or contract data can prevent a
shortlist/allocation; an empty allocation is not evidence that a budget was
successfully invested. The selector is a provisional greedy heuristic, not a
global optimizer or a claim of option-tail diversification.

The local file bridge is implemented; see [Milestone6](milestone-6.md) and
[producer instructions](robinhood-bridge.md). External Claude Desktop/Robinhood MCP
runs remain user-managed. There is no broker authentication, installed polling
schedule or production freshness guarantee. Adjusted/nonstandard deliverables are retained
but blocked for recommendation. Pricing uses an American-capable CRR tree with
explicit continuous dividend yield; discrete cash dividends are unsupported.
Rates, dividends, event confidence and quote coverage must be established rather
than invented. Empty earnings input means unknown event risk. Offline tests check
implemented calculations and boundaries; they do not establish predictive edge,
execution realism or prospective performance.

See the [implementation program](../plans/quant_research_implementation_plan.md)
for research goals and the [configuration guide](configuration.md) for local
settings. Planned production integrations remain separate from these implemented
shadow and paper tools.
