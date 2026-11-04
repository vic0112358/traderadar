"""Render the static site: day table, per-row chart pages, data.json and root index."""

import json
import shutil
from dataclasses import asdict
from html import escape
from pathlib import Path
from string import Template

from traderadar.publish import ASSET_DIR
from traderadar.publish.charts import DEFAULT_VISIBLE_GROUPS, SERIES_GROUPS, ChartSeries
from traderadar.publish.model import DISCLAIMER, DayModel, DayRow

TEMPLATE_DIR = Path(__file__).resolve().parent / "templates"
LIBRARY = "lightweight-charts.standalone.production.js"
# Groups drawn on the price scale; the rest get their own overlay scale in the page script.
PRICE_SCALE_GROUPS = ("Trend", "Bollinger", "Levels and SMC")


def _template(name: str) -> Template:
    return Template((TEMPLATE_DIR / name).read_text(encoding="utf-8"))


def _fmt(value: float | None) -> str:
    return "" if value is None else f"{value:g}"


def _json_script(payload: object) -> str:
    # "<" escaped so the payload can never close the script element.
    return json.dumps(payload).replace("<", "\\u003c")


def _row_html(row: DayRow) -> str:
    symbol = escape(row.symbol)
    if row.chart_path:
        symbol = f'<a href="{escape(row.chart_path, quote=True)}">{symbol}</a>'
    else:
        symbol = f"{symbol} <em>No chart data</em>"
    score = _fmt(row.score)
    if row.score_max is not None:
        score = f"{score} / {_fmt(row.score_max)}"
    cells = [
        symbol,
        escape(row.setup),
        escape(row.profile),
        escape(row.state),
        escape(row.phase or ""),
        escape(score),
        escape(row.watch_state or ""),
    ]
    return "<tr>" + "".join(f"<td>{c}</td>" for c in cells) + "</tr>"


def _components_html(row: DayRow) -> str:
    if not row.components:
        return "<p>No score components.</p>"
    keys = list(row.components[0])
    head = "".join(f"<th>{escape(str(k))}</th>" for k in keys)
    body = "".join(
        "<tr>" + "".join(f"<td>{escape(str(c.get(k, '')))}</td>" for k in keys) + "</tr>"
        for c in row.components
    )
    return f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>"


def _toggles_html() -> str:
    parts = []
    for group in SERIES_GROUPS:
        if group == "Price and volume":
            continue
        checked = " checked" if group in DEFAULT_VISIBLE_GROUPS else ""
        name = escape(group, quote=True)
        parts.append(
            f'<label><input type="checkbox" data-group="{name}"{checked}> {escape(group)}</label>'
        )
    return "".join(parts)


def _render_chart(model: DayModel, row: DayRow, series: ChartSeries, path: Path) -> None:
    payload = {
        "dates": series.dates,
        "series": series.series,
        "groups": {g: list(k) for g, k in SERIES_GROUPS.items()},
        "visible": list(DEFAULT_VISIBLE_GROUPS),
        "priceScaleGroups": list(PRICE_SCALE_GROUPS),
    }
    html = _template("chart.html").substitute(
        symbol=escape(row.symbol),
        setup=escape(row.setup),
        session=escape(model.session),
        disclaimer=escape(model.disclaimer),
        toggles=_toggles_html(),
        components=_components_html(row),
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
    (out_dir / "charts").mkdir(exist_ok=True)
    assets = out_dir / "assets"
    assets.mkdir(exist_ok=True)
    shutil.copyfile(ASSET_DIR / LIBRARY, assets / LIBRARY)

    for row in model.rows:
        if row.chart_path:
            _render_chart(
                model, row, charts.get(row.chart_path, ChartSeries()), out_dir / row.chart_path
            )

    html = _template("day.html").substitute(
        scan_id=escape(model.scan_id),
        session=escape(model.session),
        disclaimer=escape(model.disclaimer),
        rows="\n".join(_row_html(r) for r in model.rows),
    )
    (out_dir / "index.html").write_text(html, encoding="utf-8")
    (out_dir / "data.json").write_text(json.dumps(asdict(model), indent=2), encoding="utf-8")


def render_root(days: list[str], out_dir: Path) -> None:
    """Write the root index.html linking each day directory, newest first."""
    out_dir.mkdir(parents=True, exist_ok=True)
    items = "\n".join(
        f'<li><a href="{escape(d, quote=True)}/">{escape(d)}</a></li>'
        for d in sorted(days, reverse=True)
    )
    html = _template("root.html").substitute(disclaimer=escape(DISCLAIMER), days=items)
    (out_dir / "index.html").write_text(html, encoding="utf-8")
