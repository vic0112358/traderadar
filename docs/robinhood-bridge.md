# Offline Robinhood observation bridge

TradeRadar exchanges local JSON files with an external observation producer. It does
not connect to Robinhood, invoke MCP tools, authenticate, execute orders, or install
schedules. Claude Desktop and its available data tools are user managed prerequisites.
Run commands from the project root. All files must remain inside the project; incoming
responses must be under the configured data directory's `bridge` folder.

Create a request with `traderadar options request --security-id 1` (or use an original
strategy observation, active watch, or existing exact contract ID). The request freezes
security IDs and any original watch observation. Save a new request for each observation
time. Repeating an identical scope and explicit creation time produces the same ID.
Requests include the core expiration policy and coverage policy version. The `securities`
list freezes actual symbol, exchange and asset type alongside each internal security ID.
The `contracts` list carries full existing contract payloads, including provider identity,
OSI symbol when known, strike, expiration, multiplier and deliverable. The producer can
resolve the request without database access. Watch requests must be within their actual
discovered/expiry interval; future-known observations and contracts are rejected.

Give the producer the complete request JSON. Ask it to return observed facts using its
available tools; no particular MCP command names or capabilities are assumed. Unknown
quotes, sizes, Greeks, feed delay and events must remain null or absent. Never generate
historical quotes to fill missing data. Return this response structure:

```json
{
  "schema_version": "1",
  "request_id": "<request id>",
  "envelope": {
    "schema_version": "1",
    "batch_id": "<unique producer batch id>",
    "request_id": "<same request id>",
    "producer": "<producer identity>",
    "produced_at": "<aware actual production time>",
    "coverage_start": "<aware first source time>",
    "coverage_end": "<aware last source time>",
    "records": [],
    "checksum": "<checksum(records)>"
  },
  "coverage": []
}
```

The nested envelope is the existing `traderadar.options.imports.ImportEnvelope`.
Compute its checksum with `traderadar.options.imports.checksum(records)`, not a hash
of the whole JSON document. Each record has `contract`, `quote`, optional `analytics`
and optional `events`, using the existing typed contracts. Supply explicit stable IDs
and truthful `created_at` values on every record. Reuse the complete unchanged contract
payload, including `created_at`, when quoting an existing contract again. Quote IDs
must be new per observation; retries with changed contents need a new batch ID.
Money fields use decimal strings. Quote source/fetched/known times must be ordered,
within actual production time; production must follow request creation. Future scheduled
event dates and contract validity endpoints are allowed forward declarations.

Each coverage entry contains `security_id`, aware `source_as_of` and `known_at`,
`expirations` (observed ISO dates), `enumeration_complete` (default false), and `slices`.
Each slice contains `expiration`, `right` (`CALL` or `PUT`), `complete` (default false),
and `contract_ids` identifying records in this response. Mark completeness true only
when the producer actually enumerated the full applicable inventory or slice. Inventory
completeness and strike-slice completeness are separate assertions. Missing coverage
and empty records do not establish absence of contracts. Exact-contract requests constrain
returned records to those IDs. Coverage is stored as append-only `chain_coverage` evidence,
scoped to each security and request/batch, with source, known and production timestamps.

Place the response under `.traderadar/bridge/` and run
`traderadar options import-response --file PATH`, then `traderadar options bridge-status`.
Validation checks correlation, checksum, scope, source times, a 10 MB bound and immutable
batch replay before importing. Observation and coverage writes share a savepoint. Complete chain slices must include
every matching contract returned in that response; duplicate slice contract IDs are rejected.
Bounded safe input bytes are archived before parsing, and rejected responses retain an
immutable hash-addressed rejection receipt with the first actual receipt time and reason.
Unsafe paths and oversized inputs are rejected before archival. The
CLI owns the outer database commit. Raw responses and envelopes are immutable audit
artifacts; a rolled-back database transaction can leave these files without an imported
receipt. A byte-identical retry is safe; changed batch responses are rejected. Requests,
responses and receipts use content-addressed or batch-addressed local names.

For a fully offline validated fixture workflow, run:

```sh
uv run pytest -q tests/test_option_bridge.py
```

The fixtures create an in-memory database and temporary project-local bridge, validate
an empty partial observation, persist explicit incomplete expiry coverage, replay it,
and verify rejection/rollback boundaries. These are synthetic protocol fixtures, not
Robinhood market observations or evidence that live producer connectivity exists.
