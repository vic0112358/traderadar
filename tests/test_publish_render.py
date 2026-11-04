import json
import re
from dataclasses import asdict
from pathlib import Path

from traderadar.publish.charts import SERIES_KEYS, ChartSeries
from traderadar.publish.model import DISCLAIMER, DayModel, DayRow
from traderadar.publish.render import render_day, render_root


def _row(symbol: str = "AAPL", setup: str = "long_call", chart: str | None = "charts/aapl.html"):
    return DayRow(
        symbol=symbol,
        setup=setup,
        profile="p",
        state="ACTIVE",
        phase=None,
        score=7.5,
        score_max=10.0,
        watch_state="WATCH",
        chart_path=chart,
        components=[{"name": "trend", "earned_points": 2.0, "max_points": 3.0}],
    )


def _model(rows=None) -> DayModel:
    return DayModel(
        scan_id="s1", session="2026-11-03", rows=rows or [_row(), _row("MSFT", chart=None)]
    )


def _charts() -> dict[str, ChartSeries]:
    return {
        "charts/aapl.html": ChartSeries(
            dates=["2026-11-02", "2026-11-03"],
            series={k: [1.0, None] for k in SERIES_KEYS},
        )
    }


def test_every_row_link_resolves(tmp_path: Path):
    render_day(_model(), tmp_path, _charts())
    html = (tmp_path / "index.html").read_text()
    links = re.findall(r'href="(charts/[^"]+)"', html)
    assert links
    for link in links:
        assert (tmp_path / link).is_file()
    assert (tmp_path / "assets" / "lightweight-charts.standalone.production.js").is_file()


def test_disclaimer_on_every_page(tmp_path: Path):
    day_dir, root_dir = tmp_path / "day", tmp_path / "root"
    render_day(_model(), day_dir, _charts())
    render_root(["2026-11-02", "2026-11-03"], root_dir)
    pages = [day_dir / "index.html", *(day_dir / "charts").glob("*.html"), root_dir / "index.html"]
    assert len(pages) == 3
    for page in pages:
        assert DISCLAIMER in page.read_text()


def test_row_without_chart_explained(tmp_path: Path):
    render_day(_model([_row("MSFT", chart=None)]), tmp_path)
    html = (tmp_path / "index.html").read_text()
    assert "No chart data" in html
    assert 'href="charts/' not in html


def test_empty_series_chart_page_explained(tmp_path: Path):
    render_day(_model([_row()]), tmp_path)
    assert "No chart data" in (tmp_path / "charts" / "aapl.html").read_text()


def test_root_lists_newest_first(tmp_path: Path):
    render_root(["2026-11-02", "2026-11-03"], tmp_path)
    html = (tmp_path / "index.html").read_text()
    assert html.index("2026-11-03") < html.index("2026-11-02")


def test_html_escapes_symbol_and_setup(tmp_path: Path):
    model = _model([_row("A<b>", "x<script>")])
    render_day(model, tmp_path, _charts())
    html = (tmp_path / "index.html").read_text()
    assert "A<b>" not in html and "x<script>" not in html
    assert "A&lt;b&gt;" in html and "x&lt;script&gt;" in html
    chart = (tmp_path / "charts" / "aapl.html").read_text()
    assert "A<b>" not in chart and "x<script>" not in chart


def test_data_json_matches_model(tmp_path: Path):
    model = _model()
    render_day(model, tmp_path, _charts())
    data = json.loads((tmp_path / "data.json").read_text())
    assert data == asdict(model)
