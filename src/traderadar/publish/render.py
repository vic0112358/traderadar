"""Render the static site: day table, per-row chart pages, data.json and root index."""

import colorsys
import json
import shutil
from dataclasses import asdict
from html import escape
from pathlib import Path
from string import Template
from typing import Any

from traderadar.publish import ASSET_DIR
from traderadar.publish.charts import (
    DEFAULT_VISIBLE_GROUPS,
    SERIES_GROUPS,
    SERIES_KEYS,
    ChartSeries,
)
from traderadar.publish.model import DISCLAIMER, DayModel, DayRow

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
LIBRARY = "lightweight-charts.standalone.production.js"
# Groups drawn on the price scale; the rest get their own overlay scale in the page script.
PRICE_SCALE_GROUPS = (
    "Trend",
    "Bollinger",
    "Levels and S/R",
    "Entry timing",
)  # drawn on the price scale


BOLLINGER_COLOR = "#7e57c2"
LINE_STYLE_DOTTED = 1  # lightweight-charts LineStyle.Dotted


def _palette() -> dict[str, str]:
    """One fixed color per series key (golden-angle hues, stable across pages)."""
    colors = {}
    for i, key in enumerate(SERIES_KEYS):
        r, g, b = colorsys.hls_to_rgb((i * 0.61803398875) % 1.0, 0.45 + 0.08 * (i % 2), 0.7)
        colors[key] = f"#{round(r * 255):02x}{round(g * 255):02x}{round(b * 255):02x}"
    for key in SERIES_GROUPS["Bollinger"]:  # one shared color for the three bands
        colors[key] = BOLLINGER_COLOR
    return colors


COLORS = _palette()
SMC_STYLE = {
    "BOS": {"BULLISH": "#2e7d32", "BEARISH": "#c62828"},
    "CHOCH": {"BULLISH": "#1565c0", "BEARISH": "#ef6c00"},
    "INITIAL_BREAK": {"BULLISH": "#607d8b", "BEARISH": "#607d8b"},
    "SWEEP": {"BULLISH": "#8e24aa", "BEARISH": "#8e24aa"},
}
SMC_LINE_COLORS = {"EQH": "#f9a825", "EQL": "#6d4c41", "BREAK": "#78909c"}
SMC_LABELS = {"BOS": "BOS", "CHOCH": "CHoCH", "INITIAL_BREAK": "BRK", "SWEEP": "SWEEP"}
SMC_LEGEND = (
    ("BOS up", SMC_STYLE["BOS"]["BULLISH"]),
    ("BOS down", SMC_STYLE["BOS"]["BEARISH"]),
    ("CHoCH up", SMC_STYLE["CHOCH"]["BULLISH"]),
    ("CHoCH down", SMC_STYLE["CHOCH"]["BEARISH"]),
    ("SWEEP", SMC_STYLE["SWEEP"]["BULLISH"]),
    ("EQH", SMC_LINE_COLORS["EQH"]),
    ("EQL", SMC_LINE_COLORS["EQL"]),
    ("break level", SMC_LINE_COLORS["BREAK"]),
)
CANDLE_UP, CANDLE_DOWN = "#26a69a", "#ef5350"


def _layout() -> dict[str, dict[str, Any]]:
    """Pane per key: 0 price, 1 volume/risk, 2 RSI, 3 MACD. Non-price scales overlay."""
    layout: dict[str, dict[str, Any]] = {}
    for gi, (group, keys) in enumerate(SERIES_GROUPS.items()):
        for key in keys:
            if group == "Price and volume":
                continue
            entry: dict[str, Any] = {"pane": 0, "scale": None, "hist": False, "style": 0}
            if group == "Bollinger":
                entry["style"] = LINE_STYLE_DOTTED
            if group == "Entry timing":  # solid reference, dashed invalidation, dotted target
                entry["style"] = (
                    2
                    if key.endswith("invalidation_price")
                    else 1
                    if key.endswith("target_price")
                    else 0
                )
            if group not in PRICE_SCALE_GROUPS:
                entry["scale"] = f"g{gi}"
            if group == "Risk and volume":
                entry["pane"] = 1
            elif key == "rsi14":
                entry.update(pane=2, scale=None)
            elif key.startswith("stochrsi"):
                entry.update(pane=2, scale="stoch")
            elif key.startswith("macd"):
                entry.update(pane=3, scale=None, hist=key == "macd_histogram")
            layout[key] = entry
    return layout


def _template(name: str) -> Template:
    return Template((TEMPLATE_DIR / name).read_text(encoding="utf-8"))


def _fmt(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


def _json_script(payload: object) -> str:
    # "<" escaped so the payload can never close the script element.
    return json.dumps(payload).replace("<", "\\u003c")


def _row_html(row: DayRow, prefix: str = "") -> str:
    symbol = escape(row.symbol)
    if row.chart_path:
        href = escape(prefix + row.chart_path, quote=True)
        symbol = f'<a href="{href}">{symbol}</a>'
    else:
        symbol = f"{symbol} <em>No chart data</em>"
    score = _fmt(row.score)
    if row.score_max is not None:
        score = f"{score} / {_fmt(row.score_max)}"
    shown = row.company or row.symbol
    company = (
        f'<span title="{escape(row.company_full or shown, quote=True)}">{escape(shown)}</span>'
    )
    cells = [
        symbol,
        company,
        escape(row.setup),
        escape(row.profile),
        escape(row.state),
        escape(row.phase or ""),
        escape(score),
        escape(row.watch_state or ""),
    ]
    cls = "" if row.chart_path else ' class="nochart"'
    tds = "".join(
        f'<td data-v="{_fmt(row.score)}">{c}</td>'
        if i == 6 and row.score is not None
        else f"<td>{c}</td>"
        for i, c in enumerate(cells)
    )
    return f"<tr{cls}>{tds}</tr>"


def _components_html(row: DayRow) -> str:
    if not row.components:
        return "<p>No score components.</p>"
    keys = list(row.components[0])
    head = "".join(f'<th data-sort="">{escape(str(k))}</th>' for k in keys)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(c.get(k, '')))}</td>" for k in keys) + "</tr>"
        for c in row.components
    )
    return f'<table class="sortable"><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>'


def _value_text(value: object) -> str:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return str(value)
    return f"{value:g}"


def _kv_html(values: dict[str, Any], empty: str) -> str:
    if not values:
        return f"<p>{escape(empty)}</p>"
    body = "".join(
        f"<tr><td>{escape(str(k))}</td><td>{escape(_value_text(v))}</td></tr>"
        for k, v in values.items()
    )
    return (
        '<table class="sortable"><thead><tr><th data-sort="">Name</th>'
        f'<th data-sort="">Value</th></tr></thead><tbody>{body}</tbody></table>'
    )


def _table_html(rows: list[DayRow], prefix: str = "") -> str:
    body = "\n".join(_row_html(r, prefix) for r in rows)
    return (
        '<div style="overflow-x:auto"><table class="sortable"><thead><tr>'
        + "".join(
            f'<th data-sort="">{h}</th>'
            for h in ("Symbol", "Company", "Setup", "Profile", "State", "Phase", "Score", "Watch")
        )
        + "</tr></thead>"
        f"<tbody>\n{body}\n</tbody></table></div>"
    )


def _toggles_html() -> str:
    """One checkbox per layer group, each followed by a color legend for its series."""
    parts = []
    for group, keys in SERIES_GROUPS.items():
        if group == "Price and volume":
            continue
        on = group in DEFAULT_VISIBLE_GROUPS
        name = escape(group, quote=True)
        items = [(k, COLORS[k]) for k in keys] if keys else list(SMC_LEGEND)
        legend = "".join(
            f'<span class="key"><i class="sw" style="background:{c}"></i>{escape(k)}</span>'
            for k, c in items
        )
        parts.append(
            f'<div class="layer"><label><input type="checkbox" data-group="{name}"'
            f"{' checked' if on else ''}> {escape(group)}</label>"
            f'<span class="legend" data-legend="{name}"'
            f"{'' if on else ' hidden'}>{legend}</span></div>"
        )
    return "".join(parts)


def _nav_html(prev: str | None, nxt: str | None) -> str:
    left = f'<a class="prev" href="{escape(prev, quote=True)}">&larr; Previous</a>' if prev else ""
    right = f'<a class="next" href="{escape(nxt, quote=True)}">Next &rarr;</a>' if nxt else ""
    return f'<nav class="ticker-nav">{left} {right}</nav>'


def _smc_payload(series: ChartSeries) -> dict[str, Any]:
    """Markers (BOS/CHoCH/SWEEP) and horizontal lines (EQH/EQL/break level) with styling."""
    markers = []
    for m in sorted(series.smc_markers, key=lambda m: m["time"]):
        kind, direction = m["kind"], m.get("direction")
        color = SMC_STYLE.get(kind, SMC_STYLE["BOS"]).get(direction or "", "#607d8b")
        bullish = direction == "BULLISH"
        markers.append(
            {
                "time": m["time"],
                "position": "belowBar" if bullish else "aboveBar",
                "shape": "arrowUp" if bullish else "arrowDown",
                "color": color,
                "text": SMC_LABELS.get(kind, str(kind)),
            }
        )
    lines = [
        {
            **ln,
            "color": SMC_LINE_COLORS.get(ln["kind"], "#78909c"),
            "style": 2 if ln["kind"] == "BREAK" else 0,
        }
        for ln in series.smc_lines
        if ln["start"] < ln["end"]  # a line needs two distinct times
    ]
    return {"markers": markers, "lines": lines}


def _render_chart(
    model: DayModel,
    row: DayRow,
    series: ChartSeries,
    path: Path,
    prev: str | None = None,
    nxt: str | None = None,
) -> None:
    payload = {
        "dates": series.dates,
        "series": series.series,
        "groups": {g: list(k) for g, k in SERIES_GROUPS.items()},
        "visible": list(DEFAULT_VISIBLE_GROUPS),
        "layout": _layout(),
        "colors": COLORS,
        "smc": _smc_payload(series),
        "candle": {"up": CANDLE_UP, "down": CANDLE_DOWN},
    }
    html = _template("chart.html").substitute(
        symbol=escape(row.symbol),
        company=escape(row.company or row.symbol),
        setup=escape(row.setup),
        session=escape(model.session),
        disclaimer=escape(model.disclaimer),
        toggles=_toggles_html(),
        nav=_nav_html(prev, nxt),
        sort=_template("sort.html").template,
        components=_components_html(row),
        timing=_kv_html({"stage": row.phase or "unknown", **row.entry_timing}, "No entry timing."),
        levels=_kv_html(
            {**row.levels, **({"smc_structure_bias": series.smc_bias} if series.smc_bias else {})},
            "No levels.",
        ),
        notice="" if series.dates else "<p><em>No chart data</em></p>",
        payload=_json_script(payload),
    )
    path.write_text(html, encoding="utf-8")


def render_day(
    model: DayModel, out_dir: Path, charts: dict[str, ChartSeries] | None = None
) -> None:
    """Write index.html, data.json, charts/<file> and assets/ under out_dir.

    charts maps a row's chart_path to its series; a row with a chart_path but no
    entry gets an empty chart page so every link resolves.
    """
    charts = charts or {}
    out_dir.mkdir(parents=True, exist_ok=True)
    shutil.rmtree(out_dir / "charts", ignore_errors=True)  # no stale chart files
    (out_dir / "charts").mkdir()
    assets = out_dir / "assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(ASSET_DIR / LIBRARY, assets / LIBRARY)

    linked = [r for r in model.rows if r.chart_path]
    for i, row in enumerate(linked):
        assert row.chart_path
        prev = Path(linked[i - 1].chart_path or "").name if i > 0 else None
        nxt = Path(linked[i + 1].chart_path or "").name if i + 1 < len(linked) else None
        _render_chart(
            model,
            row,
            charts.get(row.chart_path, ChartSeries()),
            out_dir / row.chart_path,
            prev,
            nxt,
        )

    payloads = {}
    for row in model.rows:
        if row.chart_path:
            series = charts.get(row.chart_path, ChartSeries())
            payloads[row.chart_path] = {
                "dates": series.dates,
                "series": series.series,
                "smc_bias": series.smc_bias,
            }
    data = {**asdict(model), "charts": payloads}

    html = _template("day.html").substitute(
        scan_id=escape(model.scan_id),
        session=escape(model.session),
        label=f" ({escape(model.label)})" if model.label else "",
        disclaimer=escape(model.disclaimer),
        table=_table_html(model.rows),
        sort=_template("sort.html").template,
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "data.json").write_text(json.dumps(data, indent=2, default=str), encoding="utf-8")


def _load_latest(out_dir: Path, day: str) -> DayModel | None:
    path = out_dir / "days" / day / "data.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    return DayModel(
        scan_id=data["scan_id"],
        session=data["session"],
        rows=[DayRow(**r) for r in data["rows"]],
        disclaimer=data.get("disclaimer", DISCLAIMER),
        label=data.get("label"),
    )


def render_root(days: list[str], out_dir: Path) -> None:
    """Write the root index.html: the newest folder's table plus links to every folder.

    days are folder names under out_dir/days (<day> or <day>-<label>), newest first by
    session date then by when the folder was written.
    """
    out_dir.mkdir(parents=True, exist_ok=True)

    def written(folder: str) -> float:
        data = out_dir / "days" / folder / "data.json"
        return data.stat().st_mtime if data.is_file() else 0.0

    ordered = sorted(days, key=lambda d: (d[:10], written(d), d), reverse=True)
    latest = ordered[0] if ordered else None
    model = _load_latest(out_dir, latest) if latest else None
    table = _table_html(model.rows, f"days/{latest}/") if model else "<p>No scans yet.</p>"
    items = []
    for folder in ordered:
        loaded = _load_latest(out_dir, folder)
        label = f" ({escape(loaded.label)})" if loaded and loaded.label else ""
        href = escape(f"days/{folder}/index.html", quote=True)
        items.append(f'<li><a href="{href}">{escape(folder)}</a>{label}</li>')
    heading = escape(latest or "")
    if model and model.label:
        heading += f" ({escape(model.label)})"
    html = _template("root.html").substitute(
        session=heading,
        table=table,
        sort=_template("sort.html").template,
        disclaimer=escape(DISCLAIMER),
        days="\n".join(items),
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")
