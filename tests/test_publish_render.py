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


def test_root_shows_latest_table_and_earlier_days(tmp_path: Path):
    render_day(_model(), tmp_path / "days" / "2026-11-03", _charts())
    render_root(["2026-11-02", "2026-11-03", "2026-10-30"], tmp_path)
    html = (tmp_path / "index.html").read_text()
    assert 'href="days/2026-11-03/charts/aapl.html"' in html
    assert "MSFT" in html
    assert html.index("2026-11-02/index.html") < html.index("2026-10-30/index.html")
    assert 'href="days/2026-11-03/index.html"' not in html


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
    charts = data.pop("charts")
    assert data == asdict(model)
    assert charts["charts/aapl.html"]["dates"] == ["2026-11-02", "2026-11-03"]
    assert charts["charts/aapl.html"]["series"]["ema20"] == [1.0, None]


def test_chart_page_shows_stage_and_levels(tmp_path: Path):
    row = _row()
    row.phase = "CONFIRMED_EARLY"
    row.entry_timing = {"confirmation_age": 2}
    row.levels = {"target_ema": 101.5, "note": "text level"}
    render_day(_model([row]), tmp_path, _charts())
    page = (tmp_path / "charts" / "aapl.html").read_text()
    assert "CONFIRMED_EARLY" in page and "confirmation_age" in page
    assert "target_ema" in page and "101.5" in page and "text level" in page


def test_render_day_clears_stale_charts(tmp_path: Path):
    (tmp_path / "charts").mkdir()
    (tmp_path / "charts" / "old.html").write_text("x")
    render_day(_model(), tmp_path, _charts())
    assert not (tmp_path / "charts" / "old.html").exists()


def test_published_layout_links_resolve(tmp_path: Path):
    day = tmp_path / "days" / "2026-11-03"
    render_day(_model(), day, _charts())
    render_root(["2026-11-03", "2026-11-02"], tmp_path)
    pages = [tmp_path / "index.html", *day.rglob("*.html")]
    assert len(pages) == 3
    for page in pages:
        text = page.read_text()
        for ref in re.findall(r'(?:href|src)="([^"#]+)"', text):
            if ref.startswith(("http:", "https:")) or "2026-11-02" in ref:
                continue  # earlier day not rendered in this fixture
            target = (page.parent / ref).resolve()
            if target.is_dir():
                target = target / "index.html"
            assert target.is_file(), f"{page.name}: {ref}"
