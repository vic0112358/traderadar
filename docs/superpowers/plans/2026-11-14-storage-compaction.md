# Storage Compaction Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** Cut the local SQLite database from about 22 GB to a size that leaves room to grow, by compressing feature-snapshot payloads and moving the reversal study onto a small dedicated table, without changing any score, fingerprint, or stored observation.

**Architecture:** A payload codec (zlib over canonical JSON) is added beside the feature repository. The repository is the only code that encodes and decodes snapshot payloads, so readers keep receiving the same dict. A migration adds a compressed column, a repack command rewrites existing rows, and a second migration drops the old JSON column once the repack is verified. A new `reversal_signal_rows` table holds the 12 signals and the two forward excess returns per security and session, built from the snapshots, so the study no longer reads full snapshots.

**Tech Stack:** Python 3.11, SQLAlchemy and Alembic (existing), Typer (existing), `zlib` and `json` from the standard library. No new dependencies.

**Spec:** None. This plan is the design. Confirm before execution whether a spec is wanted first.

## Global Constraints

- No change to scores, the ranking, `LONG_CALL_TIMING_V3`, or any fingerprint (`config_fingerprint`, `input_fingerprint`). Fingerprints are computed from values before encoding and must not change.
- Stored `strategy_observations` payloads are frozen evidence. They are not rewritten, deduplicated, or re-encoded by this plan.
- Round trip must be exact: `decode(encode(d)) == d` for every snapshot payload shape, including `None`, `NaN`, `Infinity`, booleans and date strings.
- Compression: `zlib.compress(json.dumps(d, sort_keys=True, separators=(",", ":"), allow_nan=True).encode(), level=6)`.
- Both payload formats (old JSON column, new compressed column) must be readable until the drop migration runs.
- Repack must be resumable and idempotent. It must never run without a verified backup.
- Before any repack on the real database: a `VACUUM INTO` backup to an external volume, a `quick_check` on the backup, and at least 25 GB free on the target volume.
- Dependencies: standard library and what the project already declares.

## Review Focus

1. Non-JSON values in snapshots (`NaN`, `Infinity`, `None`, nested dicts with date strings) must survive the round trip identically. Test: Task 1 `test_round_trip_special_values`.
2. Mixed-format rows during migration: a row with only the old payload, or only the new one, must decode. Test: Task 3 `test_decode_reads_both_formats`.
3. A repack interrupted halfway must resume without re-encoding finished rows or losing unfinished ones. Test: Task 4 `test_repack_resumes_after_interrupt`.
4. Fingerprint matching must not depend on payload bytes. Test: Task 3 `test_matching_unchanged_by_encoding`.
5. The reversal table must give the same signals and forward returns as the snapshot-based dataset for the same dates. Test: Task 6 `test_table_matches_snapshot_dataset`.

---

### Task 1: Payload codec

**Files:**
- Create: `src/traderadar/features/payload_codec.py`
- Test: `tests/test_payload_codec.py`

**Interfaces:**
- Produces:
  - `encode_payload(payload: dict[str, Any]) -> bytes`
  - `decode_payload(blob: bytes) -> dict[str, Any]`

- [ ] **Step 1: Write the failing tests**

- `test_round_trip_special_values`: a dict with `None`, `True`, `1.5`, `float("nan")`, `float("inf")`, `"2026-11-03"`, nested lists and dicts. Assert `decode_payload(encode_payload(d))` equals `d`, treating NaN as equal to NaN.
- `test_compresses_snapshot_like_payload`: build a dict with 300 indicator entries shaped like `{"value": 1.0, "status": "READY", "reasons": [], "warnings": [], "required_bars": 1, "available_bars": 9, "seed_updates": None, "seed_weight": None, "mature": None}`. Assert `len(encode_payload(d)) * 5 <= len(json.dumps(d).encode())`.
- `test_encoding_is_deterministic`: two encodes of the same dict with different key insertion order give identical bytes.

Run: `uv run pytest -q tests/test_payload_codec.py`. Expected: FAIL with `ModuleNotFoundError`.

- [ ] **Step 2: Implement `payload_codec.py`**

Use the exact compression settings from Global Constraints.

- [ ] **Step 3: Run tests to verify they pass**

Run: `uv run pytest -q tests/test_payload_codec.py`. Expected: PASS (3 tests).

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/features/payload_codec.py tests/test_payload_codec.py
git commit -m "feat(features): add compressed payload codec"
```

---

### Task 2: Migration adds the compressed column

**Files:**
- Create: `src/traderadar/db/migrations/versions/0010_compressed_payloads.py`
- Modify: `src/traderadar/db/models.py` (add `payload_z: Mapped[bytes | None] = mapped_column(LargeBinary, nullable=True)` to `FeatureSnapshot`, and keep `payload` as is)
- Test: `tests/test_compressed_payload_migration.py`

**Interfaces:**
- Consumes: `encode_payload` from Task 1.
- Produces: revision `0010_compressed_payloads` with `feature_snapshots.payload_z` nullable BLOB.

- [ ] **Step 1: Write the failing test**

- `test_migration_adds_nullable_payload_z`: create a fresh database with `init`, assert column `payload_z` exists and is nullable, and `payload` is still present.

Run: `uv run pytest -q tests/test_compressed_payload_migration.py`. Expected: FAIL (column missing).

- [ ] **Step 2: Write the migration and model change**

Add the column only. No backfill in the migration.

- [ ] **Step 3: Run the test and the existing migration tests**

Run: `uv run pytest -q tests/test_compressed_payload_migration.py tests/test_database.py`. Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/db/migrations/versions/0010_compressed_payloads.py src/traderadar/db/models.py tests/test_compressed_payload_migration.py
git commit -m "feat(db): add compressed payload column to feature snapshots"
```

---

### Task 3: Repository reads and writes through the codec

**Files:**
- Modify: `src/traderadar/features/repository.py` (writes set `payload_z`; `payload` is left NULL for new rows; a `payload_of(row) -> dict` helper decodes `payload_z` when present and falls back to `payload`)
- Modify readers: `src/traderadar/features/service.py` (line ~230), `src/traderadar/publish/charts.py` (line ~200), `src/traderadar/reversal/dataset.py` (line ~117), and the strategy path that passes `daily.payload` into `FeatureSnapshot` (`src/traderadar/strategies/service.py`), to use `payload_of`.
- Test: `tests/test_feature_payload_storage.py`

**Interfaces:**
- Produces: `payload_of(row: FeatureSnapshot) -> dict[str, Any]` in `features/repository.py`.
- Fingerprints are computed from the values dict before encoding and are unchanged.

- [ ] **Step 1: Write the failing tests**

- `test_decode_reads_both_formats`: one row with only `payload`, one with only `payload_z`; `payload_of` returns the same dict for an identical snapshot.
- `test_matching_unchanged_by_encoding`: save a snapshot; `matching(...)` returns the row with the same fingerprints as before the change.
- `test_saved_payload_round_trips`: save then load a snapshot; `payload_of` equals the saved dict.

Run: `uv run pytest -q tests/test_feature_payload_storage.py`. Expected: FAIL.

- [ ] **Step 2: Implement the repository and reader changes**

Writes: set `payload_z = encode_payload(payload)` and `payload = None`. Readers replace direct `.payload` access with `payload_of(row)`.

- [ ] **Step 3: Run the affected suites**

Run: `uv run pytest -q tests/test_feature_payload_storage.py tests/test_feature_service.py tests/test_feature_storage.py tests/test_publish_charts.py tests/test_reversal_dataset.py tests/test_long_call_service.py`. Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/features/repository.py src/traderadar/features/service.py src/traderadar/publish/charts.py src/traderadar/reversal/dataset.py src/traderadar/strategies/service.py tests/test_feature_payload_storage.py
git commit -m "feat(features): store and read snapshot payloads through the codec"
```

---

### Task 4: Repack command

**Files:**
- Create: `src/traderadar/features/repack.py`
- Modify: `src/traderadar/cli.py` (add `traderadar features repack [--batch N] [--dry-run]` under the existing `features_app`)
- Test: `tests/test_features_repack.py`

**Interfaces:**
- Produces:
  - `repack_payloads(session_factory, *, batch: int = 2000, dry_run: bool = False) -> dict[str, int]` returning `{"encoded": int, "skipped": int, "remaining": int}`. It selects rows where `payload_z IS NULL AND payload IS NOT NULL`, encodes in batches of `batch`, and commits each batch. Re-running resumes from the remaining rows.
  - `--dry-run` reports counts and writes nothing.

- [ ] **Step 1: Write the failing tests**

- `test_repack_resumes_after_interrupt`: interrupt after the first batch (raise inside a hook), re-run; total encoded equals the row count and no row is encoded twice.
- `test_repack_dry_run_writes_nothing`: after `--dry-run`, `payload_z` is still NULL everywhere.
- `test_repack_preserves_content`: `payload_of` on every repacked row equals the original `payload`.

Run: `uv run pytest -q tests/test_features_repack.py`. Expected: FAIL.

- [ ] **Step 2: Implement the repack and the CLI command**

Commit each batch. Use the same session pattern as `features compute`.

- [ ] **Step 3: Run tests**

Run: `uv run pytest -q tests/test_features_repack.py`. Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/features/repack.py src/traderadar/cli.py tests/test_features_repack.py
git commit -m "feat(features): add resumable payload repack command"
```

---

### Task 5: Drop the old payload column

**Files:**
- Create: `src/traderadar/db/migrations/versions/0011_drop_json_payloads.py`
- Modify: `src/traderadar/db/models.py` (remove `payload` from `FeatureSnapshot`; `payload_of` reads `payload_z` only)
- Test: `tests/test_drop_json_payloads_migration.py`

**Interfaces:**
- Consumes: repack from Task 4.
- Precondition enforced by the migration: no row has `payload IS NOT NULL AND payload_z IS NULL`. If any row fails the check, the migration aborts with an error naming the count.

- [ ] **Step 1: Write the failing tests**

- `test_drop_refuses_unrepacked_rows`: a database with one unrepacked row makes the migration raise.
- `test_drop_removes_payload_column`: after the migration on a repacked database, the column is gone and `payload_of` still returns the right dict.

Run: `uv run pytest -q tests/test_drop_json_payloads_migration.py`. Expected: FAIL.

- [ ] **Step 2: Implement the migration**

Use Alembic batch mode, since SQLite needs a table rebuild to drop a column.

- [ ] **Step 3: Run tests**

Run: `uv run pytest -q tests/test_drop_json_payloads_migration.py tests/test_database.py`. Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/db/migrations/versions/0011_drop_json_payloads.py src/traderadar/db/models.py tests/test_drop_json_payloads_migration.py
git commit -m "feat(db): drop uncompressed feature snapshot payloads"
```

---

### Task 6: Reversal signal table

**Files:**
- Create: `src/traderadar/db/migrations/versions/0012_reversal_signal_rows.py`
- Modify: `src/traderadar/db/models.py` (add `ReversalSignalRow`)
- Create: `src/traderadar/reversal/table.py`
- Modify: `src/traderadar/reversal/dataset.py` (`build_dataset` reads from the table when `source="table"`; default stays `"snapshots"`)
- Modify: `src/traderadar/cli.py` (add `traderadar reversal build-table --start --end`)
- Test: `tests/test_reversal_table.py`

**Interfaces:**
- Produces:
  - Table `reversal_signal_rows`: `id`, `security_id` (FK to securities), `provider`, `session_date`, one float column per name in `SIGNAL_NAMES` (nullable), `fwd_excess_10`, `fwd_excess_20` (nullable), `computed_at`. Unique index on (`security_id`, `provider`, `session_date`).
  - `build_table(session_factory, *, start, end, provider="yfinance") -> int` writes rows by calling the existing `build_dataset` logic and inserting in batches. Idempotent: existing (security, provider, date) rows are replaced.

- [ ] **Step 1: Write the failing tests**

- `test_table_matches_snapshot_dataset`: build the dataset from snapshots and from the table for the same fixture dates; every signal value and forward return is equal.
- `test_build_table_is_idempotent`: running `build_table` twice leaves the same row count.
- `test_signal_row_columns_match_signal_names`: the table's signal columns equal `SIGNAL_NAMES` in order.

Run: `uv run pytest -q tests/test_reversal_table.py`. Expected: FAIL.

- [ ] **Step 2: Implement the table, the builder and the reader switch**

- [ ] **Step 3: Run tests**

Run: `uv run pytest -q tests/test_reversal_table.py tests/test_reversal_dataset.py tests/test_reversal_report.py tests/test_reversal_cli.py`. Expected: PASS.

- [ ] **Step 4: Commit**

```bash
git add src/traderadar/db/migrations/versions/0012_reversal_signal_rows.py src/traderadar/db/models.py src/traderadar/reversal/table.py src/traderadar/reversal/dataset.py src/traderadar/cli.py tests/test_reversal_table.py
git commit -m "feat(reversal): add signal table built from feature snapshots"
```

---

### Task 7: Run on the database (controller task, not a subagent)

**Files:** none modified in the repository.

- [ ] **Step 1: Backup.** `VACUUM INTO` the current database to `/Volumes/Vishal/traderadar-compaction/`, then `quick_check` the backup. Expected: `ok`.
- [ ] **Step 2: Migrate.** `uv run traderadar db upgrade` to revision 0010 and 0012. Expected: `up_to_date` true.
- [ ] **Step 3: Repack.** `uv run traderadar --format json features repack --batch 2000`, repeated until `remaining` is 0. Expected: `remaining: 0`.
- [ ] **Step 4: Build the reversal table.** `uv run traderadar --format json reversal build-table --start 2024-10-09 --end 2026-11-11`. Expected: row count equal to the snapshot-based dataset row count.
- [ ] **Step 5: Drop the old column.** `uv run traderadar db upgrade` to revision 0011. Expected: success.
- [ ] **Step 6: Verify.** `quick_check` ok, snapshot count unchanged from before the repack, `pragma foreign_key_check` returns 0, and a sample scan and chart build still work. Then `VACUUM` into a new file on the external drive, check it, and swap as before.
- [ ] **Step 7: Report.** Before and after sizes per table, and the total.

---

## Self-review

- **Spec coverage:** there is no spec. The four goals from the storage plan map to tasks: compression (Tasks 1–5), the reversal table (Task 6), and the run (Task 7). The "eligible-only history" step is already done.
- **Types:** `encode_payload`, `decode_payload`, `payload_of`, `repack_payloads`, and `build_table` are each defined in one task and used with the same names afterward.
- **Review Focus:** each of the five lines maps to a named test in its owning task.
- **Open choice for you:** `strategy_observations` stores full copies of the daily and weekly snapshots inside each payload. This plan compresses them with the same codec and leaves the copies in place, because they are frozen evidence. Deduplicating them would save more space but changes stored evidence, so it's left out.
