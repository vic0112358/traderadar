# Long-call scan publishing to GitHub Pages — design

## Goal

Publish each long-call scan as a public static site: a daily table of
predictions, and for each prediction an interactive chart of the trailing
six months with indicators and the setup's score breakdown.

## Decisions

- **Audience:** public. Pages are readable by anyone with the URL.
- **Host:** `gh-pages` branch of this repository.
- **Charts:** interactive, drawn with TradingView Lightweight Charts loaded
  from a pinned CDN version. Indicators are toggleable layers.
- **Trigger:** manual, `traderadar publish`. A scheduled job (cron) comes later.
- **Indicators:** every series the feature engine produces, grouped into
  layers. Score inputs are visible by default; the rest are off by default.

## Non-goals

- No recomputation of scores at publish time. Chart indicators are computed in
  memory from cached daily bars, because saved feature snapshots cover only the
  sessions on which `features compute` ran; nothing is written to the database.
- No hosting of the database or raw bars on the site.
- No publish-time scheduling, notifications, or account features.
- No change to scoring, ranking, or the scan itself.

## Data flow

1. `traderadar scan long-call ...` persists assessments and returns a `scan_id`.
2. `traderadar publish --scan-id <id>` reads that scan from the database and
   writes a static site into a local build directory.
3. The publisher pushes the build directory to the `gh-pages` branch.

The publisher only reads stored data. Scores come from the saved scan. Charts
show every cached bar in the window, so a page rebuilt after a price revision
(split or dividend adjustment) shows the revised bars.

## Output layout

```
index.html                 latest day's table (links to earlier days)
days/<YYYY-MM-DD>/index.html   that day's predictions table
days/<YYYY-MM-DD>/data.json    rows plus per-row chart payloads
days/<YYYY-MM-DD>/charts/<symbol>-<setup>.html   one chart page per row
assets/                    chart script and styles (vendored)
```

Each table row shows: symbol, setup, state, phase, score (out of 80), and
watch status. Each row links to its chart page.

## Chart page

- Window: trailing six months of daily bars ending at the signal session.
- Price pane: candles with volume.
- Indicator layers, grouped as in the feature engine (trend, momentum,
  Bollinger, risk and volume, levels, SMC structure, entry timing). Score
  inputs start visible; the remaining layers start hidden.
- Side panel: the setup's score components with earned points, maximum,
  and reasons, plus the entry-timing stage and the setup's levels.
- Disclaimer on every page: technical screening output, not advice.

## Components

- **Site model** (pure): builds the day's row list and chart payloads from
  stored assessments and features. No I/O. Easy to test with fixtures.
- **Renderer**: writes HTML pages and `data.json` from the site model using
  fixed templates. Vendors the chart library into `assets/`.
- **Publisher**: copies the build to a temporary worktree of `gh-pages`,
  commits, and pushes. Refuses to run with uncommitted changes in the build
  directory. Never force-pushes.
- **CLI**: `traderadar publish --scan-id <id> [--build-dir <path>] [--no-push]`.
  `--no-push` builds locally only, for review.

## Error handling

- Unknown `scan_id`: fail before writing anything.
- Missing features or bars for a row: include the row with its state and
  reason, and omit the chart page for that row with an explanation.
- Push failure: leave the build directory in place and report the git error.
- The publisher never deletes other days' directories.

## Testing

- Site model: fixture scans produce the expected rows, links, and payloads.
- Renderer: generated HTML contains the disclaimer, every row link resolves
  to a written file, and `data.json` matches the model.
- Publisher: runs against a temporary bare repository in tests, never against
  the real remote.
- Manual check: open `--no-push` output in a browser before the first real push.

## Open items for the plan

- Pin the exact Lightweight Charts version (must be at least two weeks old).
- Confirm the list of engine series to expose as layers.
- Decide how earlier days are linked from the index.
