# Scan Publish Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** `traderadar publish --scan-id <id>` builds a static site from a stored long-call scan (per-day predictions table, one interactive six-month chart page per prediction) and pushes it to the `gh-pages` branch of this repository.

**Architecture:** A pure site model is built from the stored scan report, its watches, and stored feature snapshots. A renderer writes HTML and `data.json` into a build directory. A git publisher copies the build into a `gh-pages` worktree, commits, and pushes without force. All inputs come from the database and `reports/<scan_id>/`; nothing is recomputed.

**Tech Stack:** Python 3.11, Typer, SQLAlchemy, pydantic (existing), TradeRadar Lightweight Charts 5.2.1 (vendored), plain HTML/CSS/JS (no build step), git CLI via `subprocess`.

**Spec:** `docs/superpowers/specs/2026-11-03-scan-publish-design.md`

## Global Constraints

- Public output: anyone with the URL can read the pages; every page carries the disclaimer `Technical screening output only. Not investment advice.`
- Publish target: branch `gh-pages` of the repository `origin`; the publisher never pushes any other branch.
- Publisher never force-pushes (`--force` and `--force-with-lease` are forbidden in code).
- Publisher reads stored data only; it never calls a provider and never computes features or scores.
- Chart library: `lightweight-charts` 5.2.1, file `lightweight-charts.standalone.production.js`, sha256 `e21cc5caa0226ef30bd8549c50b9ef926615f2a4ee6b4e486353477a55f598cf`, Apache-2.0. Vendored under `src/traderadar/publish/assets/`.
- Chart window: trailing six calendar months ending at the scan's expected session (`expected_session`), inclusive.
- Subprocess calls use argument lists; no shell strings.
- Dependencies: standard library and what the project already uses.

## Review Focus

1. Indicators in `WARMUP`/`UNDEFINED` state (for example `ema200` early in the window) must produce gaps, not zeros or a broken line. Test: Task 2 `test_warmup_values_become_gaps`.
2. Symbols with dots (`BRK.B`, `PBR.A`) must produce valid, unique filenames and links. Test: Task 2 `test_symbol_with_dot_yields_safe_filename`.
3. Re-publishing the same scan updates that day only and keeps other days intact. Test: Task 5 `test_republish_same_day_keeps_other_days`.
4. A scan with zero ranked candidates still yields a valid day page with an empty table. Test: Task 3 `test_empty_scan_renders_valid_day`.
5. Missing `gh-pages` branch, or a rejected push, fails with a clear message and leaves the build directory in place. Test: Task 5 `test_push_rejected_keeps_build_and_reports`.

## Resolved open items

- **Lightweight Charts version:** 5.2.1 (published 2026-08-12, more than two weeks old). Vendored, not loaded from a CDN, so the page works offline and the pin cannot drift.
- **Engine series for layers:** the stored `values` keys of each `1d` snapshot, grouped as follows. Each group is one toggle on the chart page.
  - *Price and volume:* `open`, `high`, `low`, `close`, `volume`.
  - *Trend:* `ema20`, `ema50`, `ema100`, `ema200`.
  - *Bollinger:* `bb_upper20`, `bb_middle20`, `bb_lower20`.
  - *Momentum:* `rsi14`, `stochrsi_k`, `stochrsi_d`, `macd_line`, `macd_signal`, `macd_histogram`.
  - *Risk and volume:* `cmf`, `rvol20`, `rvol30`.
  - *Levels and SMC:* `nearest_support`, `nearest_resistance`, `prior_swing_high`, `pwh`, `pwl`, `pmh`, `pml`, `smc_structure_bias`.
  - *Entry timing:* `ema20_entry_timing`, `ema50_entry_timing`, `ema100_entry_timing`, `ema200_entry_timing`, `breakout20_entry_timing`.
  - Score inputs visible by default: the `ema*` trend group and the Bollinger group. All others start hidden.
- **Earlier days link:** the root `index.html` is regenerated from the day directories present in the `gh-pages` worktree after the current day is written. It lists all days, newest first. Days are never deleted.

---

### Task 1: Vendor the chart library

**Files:**
- Create: `src/traderadar/publish/__init__.py`
- Create: `src/traderadar/publish/assets/lightweight-charts.standalone.production.js`
- Create: `src/traderadar/publish/assets/LICENSE-lightweight-charts.txt`
- Test: `tests/test_publish_assets.py`

**Interfaces:**
- Produces: `ASSET_DIR: Path` in `traderadar.publish` pointing to the `assets/` directory.

- [ ] **Step 1: Write the failing test**

```python
import hashlib
from traderadar.publish import ASSET_DIR

def test_chart_library_is_pinned_and_intact():
    path = ASSET_DIR / "lightweight-charts.standalone.production.js"
    digest = hashlib.sha256(path.read_bytes()).hexdigest()
    assert digest == "e21cc5caa0226ef30bd8549c50b9ef926615f2a4ee6b4e486353477a55f598cf"
    assert (ASSET_DIR / "LICENSE-lightweight-charts.txt").read_text().startswith("Apache License")
```

- [ ] **Step 2: Run test to verify it fails**

Run: `uv run pytest tests/test_publish_assets.py -v`
Expected: FAIL (`ModuleNotFoundError: traderadar.publish`)

- [ ] **Step 3: Copy the package files**

Create `src/traderadar/publish/__init__.py` with a docstring and `ASSET_DIR = Path(__file__).resolve().parent / "assets"`. Copy `package/dist/lightweight-charts.standalone.production.js` and `package/LICENSE` from `npm pack lightweight-charts@5.2.1` into `assets/` under the names above.

- [ ] **Step 4: Run test to verify it passes**

Run: `uv run pytest tests/test_publish_assets.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish tests/test_publish_assets.py
git commit -m "feat(publish): vendor lightweight-charts 5.2.1"
```

---

### Task 2: Chart series from stored snapshots

**Files:**
- Create: `src/traderadar/publish/charts.py`
- Test: `tests/test_publish_charts.py`

**Interfaces:**
- Consumes: `feature_snapshots` rows (`security_id`, `provider`, `timeframe`, `session_date`, `payload["values"]`), each value a `FeatureValue`-shaped dict with `value` and `status`.
- Produces:
  - `window_start(end: date, months: int = 6) -> date`: same day-of-month six months earlier; clamp to the last day of the target month.
  - `load_chart_series(session: Session, security_id: int, provider: str, end: date) -> ChartSeries`
  - `ChartSeries`: dataclass with `dates: list[str]` (ISO) and `series: dict[str, list[float | None]]`. `None` for every non-`READY` value and every missing day.
  - `chart_filename(symbol: str, setup: str) -> str`: lower-case, `.` replaced by `-`, non-alphanumeric characters replaced by `-`, collapsed; format `<symbol>-<setup>.html`.

- [ ] **Step 1: Write the failing tests**

```python
from datetime import date
from traderadar.publish.charts import window_start, chart_filename

def test_window_is_six_calendar_months():
    assert window_start(date(2026, 11, 3)) == date(2026, 5, 3)

def test_window_clamps_to_month_end():
    assert window_start(date(2026, 8, 31)) == date(2026, 2, 28)

def test_symbol_with_dot_yields_safe_filename():
    assert chart_filename("BRK.B", "CORE_EMA20_PULLBACK") == "brk-b-core-ema20-pullback.html"
```

Also add `test_warmup_values_become_gaps`: build two in-memory snapshot dicts, one with `ema200` status `WARMUP`, one `READY`; assert the series value for the warm-up day is `None` and the ready day is the numeric value.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_publish_charts.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement the functions**

`load_chart_series` queries `feature_snapshots` for `security_id`, `provider`, `timeframe == "1d"`, and `session_date` between `window_start(end)` and `end`, ordered by `session_date`. Iterate the `payload["values"]` keys named in Global Constraints and the Review Focus. Use the layer list from "Resolved open items". Apply the `None` rule for non-`READY` status. Do not interpolate.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_publish_charts.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish/charts.py tests/test_publish_charts.py
git commit -m "feat(publish): build six-month chart series from snapshots"
```

---

### Task 3: Site model and day page data

**Files:**
- Create: `src/traderadar/publish/model.py`
- Test: `tests/test_publish_model.py`

**Interfaces:**
- Consumes: `ScanReport` and `ScanManifest` from `traderadar.reports.export` (via `load_scan`); `Watch` rows keyed by `candidate_id`; `ChartSeries` from Task 2.
- Produces:
  - `DayRow` (dataclass): `symbol`, `setup`, `profile`, `state`, `phase`, `score: float | None`, `score_max: float | None`, `watch_state: str | None`, `chart_path: str | None`, `components: list[dict]`.
  - `DayModel` (dataclass): `scan_id`, `session: str` (ISO), `rows: list[DayRow]`, `disclaimer: str`.
  - `build_day_model(report, manifest, watch_states: dict[int, str], charts: dict[tuple[int, str], ChartSeries]) -> DayModel`. Row order is `ranked_candidates` group order, then in-group order as stored.
  - `row_chart_path`: `charts/<chart_filename(symbol, setup)>`; `None` when no chart series exists for the row (the row stays, with a reason).

- [ ] **Step 1: Write the failing tests**

- `test_empty_scan_renders_valid_day`: a `ScanReport` with empty `ranked_candidates` yields `DayModel.rows == []` and `session` set.
- `test_row_without_chart_keeps_row_with_no_link`: a candidate with no entry in `charts` has `chart_path is None`.
- `test_rows_follow_ranked_group_order`: two groups; rows appear in group order.

Use `ScanReport` and `ScanManifest` built in-test with minimal fields (see `tests/test_long_call_service.py` for construction patterns).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_publish_model.py -v`
Expected: FAIL (`ModuleNotFoundError`)

- [ ] **Step 3: Implement the dataclasses and `build_day_model`**

No I/O in this module. Read `candidate.score.earned_points` and `candidate.score.configured_max` for `score` and `score_max`; `components` is `[c.model_dump() for c in candidate.score.components]`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_publish_model.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish/model.py tests/test_publish_model.py
git commit -m "feat(publish): build day model from scan report"
```

---

### Task 4: HTML and data.json renderer

**Files:**
- Create: `src/traderadar/publish/render.py`
- Create: `src/traderadar/publish/templates/day.html`, `templates/chart.html`, `templates/root.html`
- Test: `tests/test_publish_render.py`

**Interfaces:**
- Consumes: `DayModel`, `ChartSeries`.
- Produces:
  - `render_day(model: DayModel, out_dir: Path) -> None`: writes `index.html` (the day table), `data.json`, `charts/<file>` per row with a chart, and copies the vendored library into `assets/` at the site root.
  - `render_root(days: list[str], out_dir: Path) -> None`: writes root `index.html` listing day links, newest first.

Chart page: loads `../../assets/lightweight-charts.standalone.production.js`; candles and volume; one checkbox per layer group from "Resolved open items"; EMA and Bollinger groups checked, others unchecked; score components table beside the chart. Use `html.escape` on every interpolated value. Use `json.dumps` for embedded data.

- [ ] **Step 1: Write the failing tests**

- `test_every_row_link_resolves`: after `render_day`, every `href` in `index.html` that points into `charts/` exists on disk.
- `test_disclaimer_on_every_page`: the exact disclaimer string appears in `index.html`, every chart page, and `root` index.
- `test_html_escapes_symbol_and_setup`: a symbol containing `<` renders escaped.
- `test_data_json_matches_model`: `data.json` round-trips the `DayModel` rows.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_publish_render.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the renderer and templates**

Use `string.Template` with `$name` placeholders in the template files. Escape with `html.escape`. Chart payload embedded as `<script type="application/json">` and parsed by the page script.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_publish_render.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish/render.py src/traderadar/publish/templates tests/test_publish_render.py
git commit -m "feat(publish): render day, chart and root pages"
```

---

### Task 5: Git publisher

**Files:**
- Create: `src/traderadar/publish/git.py`
- Test: `tests/test_publish_git.py`

**Interfaces:**
- Produces:
  - `ensure_worktree(repo: Path, worktree: Path, branch: str = "gh-pages") -> None`: if the branch exists locally or on `origin`, add a worktree for it; otherwise create an orphan branch with `git worktree add --orphan -b gh-pages <path>`.
  - `copy_day(build_day: Path, worktree: Path, day: str) -> None`: replaces `worktree/days/<day>/` and copies `assets/` if absent.
  - `publish_commit_and_push(worktree: Path, day: str, push: bool) -> str | None`: stages `days/<day>`, `index.html`, `assets/`; commits with message `publish: scan results for <day>`; when `push` is true, runs `git push origin gh-pages` without force. Returns the commit SHA, or `None` when nothing changed.
  - `PublishError(RuntimeError)`: raised on a rejected push; the message includes git's stderr.

The commit author is the repository's configured identity. No trailers are added.

- [ ] **Step 1: Write the failing tests**

Use a temporary bare repository as `origin`; never the real remote.

- `test_first_publish_creates_orphan_gh_pages`
- `test_republish_same_day_keeps_other_days`: publish day A, then day B; day A directory is intact.
- `test_nothing_changed_returns_none`
- `test_push_rejected_keeps_build_and_reports`: make the bare remote reject (for example a pre-receive hook that exits 1); assert `PublishError` and that the build directory still exists.
- `test_no_force_flags_in_code`: `"--force" not in source of git.py` (string check).

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_publish_git.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the functions**

Use `subprocess.run([...], check=False, capture_output=True, text=True, cwd=...)`. On non-zero exit from push, raise `PublishError` with `stderr.strip()`.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_publish_git.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish/git.py tests/test_publish_git.py
git commit -m "feat(publish): add gh-pages worktree publisher"
```

---

### Task 6: Service orchestration and CLI command

**Files:**
- Create: `src/traderadar/publish/service.py`
- Modify: `src/traderadar/cli.py` (add a `publish` command group at the same level as `scan`)
- Test: `tests/test_publish_cli.py`

**Interfaces:**
- Consumes: `load_scan(settings.data_dir, scan_id)` from `traderadar.reports.export`; `load_chart_series` from Task 2; `build_day_model` from Task 3; `render_day`/`render_root` from Task 4; `ensure_worktree`/`copy_day`/`publish_commit_and_push` from Task 5.
- Produces:
  - `publish_scan(settings: Settings, scan_id: str, build_dir: Path, *, push: bool, repo: Path) -> PublishResult` with `day`, `rows`, `charts`, `commit`, and `build_dir` fields.
- CLI: `traderadar publish --scan-id <id> [--build-dir <path>] [--no-push]`. Default `--build-dir` is `<data_dir>/publish/<scan_id>`. The command reads the scan's watch states through the database session.

Order inside `publish_scan`:
1. `load_scan` (fails before any write if the scan is unknown or its integrity check fails).
2. Build charts for each ranked row whose security has stored snapshots.
3. `build_day_model`, `render_day` into `build_dir`.
4. `ensure_worktree`, `copy_day`, rebuild the root index from the worktree's `days/` listing, `render_root` into the worktree.
5. `publish_commit_and_push`.

- [ ] **Step 1: Write the failing tests**

- `test_unknown_scan_fails_before_writing`: no files in `build_dir`.
- `test_no_push_builds_locally_only`: with `--no-push`, the build directory exists and the bare remote has no `gh-pages`.
- `test_cli_help_lists_publish_options`: `--scan-id`, `--build-dir`, `--no-push`.

- [ ] **Step 2: Run tests to verify they fail**

Run: `uv run pytest tests/test_publish_cli.py -v`
Expected: FAIL

- [ ] **Step 3: Implement the service and the command**

Follow the existing `scan long-call` command for the error handling pattern (`ConfigurationError`, `_fail`, `_emit`). Add `--json` output with the `PublishResult` fields, matching the other commands.

- [ ] **Step 4: Run tests to verify they pass**

Run: `uv run pytest tests/test_publish_cli.py -v`
Expected: PASS

- [ ] **Step 5: Commit**

```bash
git add src/traderadar/publish/service.py src/traderadar/cli.py tests/test_publish_cli.py
git commit -m "feat(cli): add publish command for scan results"
```

---

### Task 7: End-to-end check and manual review

**Files:**
- Test: `tests/test_publish_e2e.py`

- [ ] **Step 1: Write the end-to-end test**

Build a fixture database with two securities, one with a `WARMUP` EMA200 and one with a dot in the symbol. Run `publish_scan` with `push=False` into a temp directory. Assert: `index.html` exists, every chart link resolves, the disclaimer is present on each page, and `data.json` has one row per ranked candidate.

- [ ] **Step 2: Run the test**

Run: `uv run pytest tests/test_publish_e2e.py -v`
Expected: PASS

- [ ] **Step 3: Run the full suite and lint**

Run: `uv run pytest -q && uv run ruff check src tests`
Expected: all tests pass and lint is clean.

- [ ] **Step 4: Manual browser review (before any real push)**

Run: `uv run traderadar publish --scan-id <latest scan id> --no-push`, then open `<build-dir>/index.html` in a browser. Check that a chart toggles layers, the score table matches `data.json`, and the disclaimer shows. Report what you saw; do not push until this is approved.

- [ ] **Step 5: Commit**

```bash
git add tests/test_publish_e2e.py
git commit -m "test(publish): cover end-to-end build of a scan"
```

---

## Self-review

- **Spec coverage:** public audience, `gh-pages`, interactive charts with indicator layers, manual CLI with `--no-push`, no recompute, no force push, disclaimer, error handling, and tests are each covered by a task. Cron is out of scope, as the spec says.
- **Open items:** the library version, layer list and earlier-day linking are resolved above.
- **Type consistency:** `ChartSeries`, `DayRow`, `DayModel`, `PublishResult` and the `publish_commit_and_push` signature are defined once and used with the same names in later tasks.
- **Review Focus:** each of the five lines maps to a named test in the owning task.
