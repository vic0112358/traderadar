# Milestone 6 — Options core, local bridge and PCS

Status: implemented and offline-validated; external producer setup remains user-managed. See [the implementation plan](../plans/milestone_6_implementation.md).

TradeRadar writes project-local observation requests. A user-managed Claude Desktop
run reads them, retrieves available observations through the user's Robinhood MCP,
and writes a response. TradeRadar explicitly validates and imports that file;
it never invokes the producer, authenticates to a broker or submits an order.
See [producer instructions and schema](robinhood-bridge.md).

## Commands

```bash
uv run traderadar options request --security-id 1
uv run traderadar options request --watch-id 1
uv run traderadar options request --contract-id EXACT_CONTRACT_ID
uv run traderadar options bridge-status
uv run traderadar options import-response --file .traderadar/bridge/responses/response.json
uv run traderadar --format json options long-calls --security-id 1 --asof 2026-10-19T10:30:00-04:00
uv run traderadar --format json options long-calls --watch-id 1 --asof 2026-10-19T10:30:00-04:00
uv run traderadar --format json options pcs --security-id 1 --asof 2026-10-19T10:30:00-04:00
```

Security IDs are local database identities; examples are illustrative, not live
contract recommendations. Selection accepts exactly one security, original strategy
observation or active watch. Watch selection uses its frozen original observation,
not a later replacement thesis. Requests and imported files remain under the
configured repository-local data directory. Help/status do not create storage.

## Long calls

Core calls prefer the **farthest viable observed expiration**, ideally at least two
calendar years from assessment. The0.60–0.75 delta range remains a scoring
preference; it is not a universal hard exclusion. A farther observed expiry can
therefore rank ahead of a shorter one even when its delta is outside that range;
read the component evidence. Unusable liquidity, unknown/invalid delta or unsupported
contract terms exclude a contract from viable ranking. Missing two-year availability
is flagged; the farthest viable shorter alternative is still shown.

The farthest observed contract is not necessarily the farthest listed contract.
Responses retain expiry enumeration and slice coverage, with explicit missing/stale
coverage. Tactical calls have their own preference policy and do not inherit a
mandatory core maturity/delta restriction. Ties use score coverage, provisional
quality score and stable contract ID.

The Option Quality Score has100 configured points: liquidity30, delta preference25,
maturity20, open interest10 and deferred event/IV-history15. Unknown inputs retain
missing coverage; scores are raw points out of100, not renormalized to inflate
incomplete evidence. The underlying technical80-point score remains independent.

## Put credit spreads

PCS ranks matched standard put verticals independently. Conservative credit uses
short bid minus long ask, with synchronized fresh quotes. Results disclose legs,
quotes, quantity, width, credit, breakeven, maximum profit/loss and a zero-fee
selection assumption. Actual paper execution uses its separately recorded costs.
The PCS Quality Score is distinct from the call score; provisional preferences
are30–60 DTE and absolute short delta0.15–0.30. These defaults are uncalibrated.
A long-call watch link is exploratory context, not a validated PCS strategy thesis.

## Assessment and longitudinal tracking

Selection is **CONTRACT_REVIEW_ONLY**, never an automatic ENTRY_READY decision.
Use existing `options assess` with exact legs, the candidate and its verified
`strategy-observation:ID` thesis reference to evaluate scenarios. Pricing requires
explicit rate/dividend inputs. Unknown event/news/fundamental risk remains visible;
no model inputs are invented to make a recommendation appear complete.

Use `paper recommend`, `paper mark` and `paper outcomes` for explicit hypothetical
recommendations. Paper records keep exact legs and quote-linked Greek/IV context,
including declared units and missing daily observations. Multi-year horizons are
not truncated at20 sessions. Recommended exits and hold-to-expiry benchmarks are
separate; a theoretical intrinsic benchmark does not establish physical assignment
or an actual fill. Existing discrete-cash-dividend and physical-assignment limits
remain explicitly unresolved. Actual trades remain separate linked records.

Nothing is scheduled by this milestone. Fresh quotes and reliable daily coverage
depend on your external Claude/MCP runs; offline tests do not establish a live
connection, execution quality or profitability.

## Validation

442 tests pass, including bridge scope/replay/rejection evidence, chain coverage,
contract selection, watch links and multi-year paper tracking. Ruff, strict mypy
and package builds pass. An isolated synthetic request/response/import/ranking
roundtrip passed; synthetic prices are not stored in the workspace market database.
The initial AAPL producer request is available at `.traderadar/m6-first-request.json`.
No Robinhood response has been received or external schedule installed.


The [early Yahoo availability/OI gate](long-dated-eligibility.md) now precedes deep
history and indicator calculations. This preliminary filter does not replace the
Robinhood bridge or contract-level liquidity, delta, scenario and event checks.
