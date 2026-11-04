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
    assert html.index("2026-11-03/index.html") < html.index("2026-11-02/index.html")
    assert html.index("2026-11-02/index.html") < html.index("2026-10-30/index.html")
    assert 'href="days/2026-11-03/index.html"' in html  # every folder is listed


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


def _three(tmp_path: Path):
    rows = [
        _row("AAA", chart="charts/aaa.html"),
        _row("NOC", chart=None),
        _row("BBB", chart="charts/bbb.html"),
        _row("CCC", chart="charts/ccc.html"),
    ]
    charts = {
        r.chart_path: ChartSeries(dates=["2026-11-03"], series={k: [1.0] for k in SERIES_KEYS})
        for r in rows
        if r.chart_path
    }
    render_day(_model(rows), tmp_path, charts)


def test_prev_next_follow_table_order_and_skip_no_chart(tmp_path: Path):
    _three(tmp_path)
    first = (tmp_path / "charts" / "aaa.html").read_text()
    mid = (tmp_path / "charts" / "bbb.html").read_text()
    last = (tmp_path / "charts" / "ccc.html").read_text()
    assert 'class="prev"' not in first and 'class="next" href="bbb.html"' in first
    assert 'class="prev" href="aaa.html"' in mid and 'class="next" href="ccc.html"' in mid
    assert 'class="prev" href="ccc.html"' not in last
    assert 'class="prev" href="bbb.html"' in last and 'class="next"' not in last


def test_prev_next_links_resolve_in_published_layout(tmp_path: Path):
    day = tmp_path / "days" / "2026-11-03"
    rows = [_row("AAA", chart="charts/aaa.html"), _row("BBB", chart="charts/bbb.html")]
    render_day(_model(rows), day, {})
    for name in ("aaa", "bbb"):
        page = day / "charts" / f"{name}.html"
        for ref in re.findall(r'class="(?:prev|next)" href="([^"]+)"', page.read_text()):
            assert (page.parent / ref).is_file()


def test_chart_has_candles_subplots_and_fixed_colors(tmp_path: Path):
    _three(tmp_path)
    a = (tmp_path / "charts" / "aaa.html").read_text()
    b = (tmp_path / "charts" / "bbb.html").read_text()
    assert "CandlestickSeries" in a and '"open": [1.0]' in a and '"close": [1.0]' in a
    for key in ("rsi14", "macd_line", "macd_signal", "macd_histogram"):
        assert f'"{key}": {{"pane"' in a
    assert '"rsi14": {"pane": 2' in a and '"macd_histogram": {"pane": 3' in a
    assert "createPriceLine({ price: p" in a and "[30, 70]" in a
    assert "cdn" not in a.lower()
    colors = json.loads(re.search(r'"colors": (\{[^}]*\})', a).group(1))
    bb = ("bb_upper20", "bb_middle20", "bb_lower20")
    assert len({colors[k] for k in bb}) == 1
    assert len({v for k, v in colors.items() if k not in bb}) == len(colors) - 3
    layout = json.loads(re.search(r'"layout": (\{.*?\}\}),\s*"colors"', a, re.S).group(1))
    assert all(layout[k]["style"] == 1 for k in bb)
    assert layout["ema20"]["style"] == 0
    assert re.search(r'"colors": (\{[^}]*\})', b).group(1) == re.search(
        r'"colors": (\{[^}]*\})', a
    ).group(1)
    for key in ("ema20", "rsi14"):
        assert f'background:{colors[key]}"></i>{key}' in a


def test_legend_visibility_defaults(tmp_path: Path):
    _three(tmp_path)
    a = (tmp_path / "charts" / "aaa.html").read_text()
    assert re.search(r'data-legend="Trend"(?! hidden)', a)
    assert re.search(r'data-legend="Bollinger"(?! hidden)', a)
    assert re.search(r'data-legend="Momentum"(?! hidden)', a)
    assert re.search(r'data-legend="Entry timing" hidden', a)
    assert re.search(r'data-group="Trend" checked', a)
    assert re.search(r'data-group="Momentum" checked', a)
    assert not re.search(r'data-group="Entry timing" checked', a)
    assert '"visible": ["Trend", "Bollinger", "Momentum"]' in a


def test_every_table_is_sortable(tmp_path: Path):
    day = tmp_path / "days" / "2026-11-03"
    row = _row()
    row.entry_timing = {"age": 2}
    row.levels = {"target_ema": 1.5}
    render_day(_model([row, _row("NOC", chart=None)]), day, _charts())
    render_root(["2026-11-03"], tmp_path)
    pages = [day / "index.html", tmp_path / "index.html", day / "charts" / "aapl.html"]
    for page in pages:
        html = page.read_text()
        tables = re.findall(r"<table\b[^>]*>", html)
        assert tables and all('class="sortable"' in t for t in tables)
        assert html.count('<th data-sort="">') >= len(tables)
        assert "table.sortable" in html
    chart = pages[2].read_text()
    assert len(re.findall(r"<table\b", chart)) == 3
    assert '<tr class="nochart">' in pages[0].read_text()
    assert 'data-v="7.5"' in pages[0].read_text()


def test_side_panel_shows_smc_bias_text(tmp_path: Path):
    charts = {
        "charts/aapl.html": ChartSeries(
            dates=["2026-11-03"], series={k: [1.0] for k in SERIES_KEYS}, smc_bias="BULLISH"
        )
    }
    render_day(_model([_row()]), tmp_path, charts)
    page = (tmp_path / "charts" / "aapl.html").read_text()
    assert "smc_structure_bias" in page and "BULLISH" in page
    assert '"smc_structure_bias": [' not in page


def test_smc_markers_lines_and_toggle_rendered(tmp_path: Path):
    series = ChartSeries(
        dates=["2026-11-02", "2026-11-03"],
        series={k: [1.0, 1.0] for k in SERIES_KEYS},
        smc_markers=[{"time": "2026-11-02", "kind": "CHOCH", "direction": "BEARISH"}],
        smc_lines=[{"kind": "EQL", "start": "2026-11-02", "end": "2026-11-03", "price": 9.5}],
    )
    render_day(_model([_row()]), tmp_path, {"charts/aapl.html": series})
    page = (tmp_path / "charts" / "aapl.html").read_text()
    assert '"text": "CHoCH"' in page and '"price": 9.5' in page
    assert re.search(r'data-group="SMC"(?! checked)', page)
    assert re.search(r'data-legend="SMC" hidden', page)
    assert 'data-group="Levels and S/R"' in page


def test_entry_timing_line_styles(tmp_path: Path):
    _three(tmp_path)
    page = (tmp_path / "charts" / "aaa.html").read_text()
    layout = json.loads(re.search(r'"layout": (\{.*?\}\}),\s*"colors"', page, re.S).group(1))
    assert layout["ema20_entry_timing_reference_price"]["style"] == 0
    assert layout["ema20_entry_timing_invalidation_price"]["style"] == 2
    assert layout["ema20_entry_timing_target_price"]["style"] == 1
    assert layout["ema20_entry_timing_reference_price"]["scale"] is None


def test_labelled_folder_layout_and_title(tmp_path: Path):
    model = _model()
    model.label = "full"
    day = tmp_path / "days" / "2026-11-03-full"
    render_day(model, day, _charts())
    render_root(["2026-11-03-full"], tmp_path)
    assert "(full)" in (day / "index.html").read_text()
    assert "<title>Scan 2026-11-03 (full)</title>" in (day / "index.html").read_text()
    root = (tmp_path / "index.html").read_text()
    assert 'href="days/2026-11-03-full/charts/aapl.html"' in root and "(full)" in root
    for page in (tmp_path / "index.html", *day.rglob("*.html")):
        for ref in re.findall(r'(?:href|src)="([^"#]+)"', page.read_text()):
            target = (page.parent / ref).resolve()
            target = target / "index.html" if target.is_dir() else target
            assert target.is_file(), f"{page.name}: {ref}"


def test_sanitize_label():
    from traderadar.publish.model import sanitize_label

    assert sanitize_label("../x") == "x"
    assert sanitize_label("Full Universe!") == "full-universe"
    assert len(sanitize_label("a" * 80)) == 40


def test_company_name_in_tables_and_chart_header(tmp_path: Path):
    row = _row()
    row.company = "Apple"
    row.company_full = "Apple Inc. Common Stock"
    render_day(_model([row]), tmp_path / "days" / "d", _charts())
    render_root(["d"], tmp_path)
    day = (tmp_path / "days" / "d" / "index.html").read_text()
    assert '<th data-sort="">Company</th>' in day
    assert '<span title="Apple Inc. Common Stock">Apple</span>' in day
    assert day.index("AAPL") < day.index(">Apple<") < day.index("long_call")
    assert (
        '<h2 class="company">Apple</h2>'
        in (tmp_path / "days" / "d" / "charts" / "aapl.html").read_text()
    )
    assert ">Apple<" in (tmp_path / "index.html").read_text()
    data = json.loads((tmp_path / "days" / "d" / "data.json").read_text())
    assert data["rows"][0]["company"] == "Apple"


def test_missing_company_falls_back_to_symbol(tmp_path: Path):
    render_day(_model([_row("MSFT")]), tmp_path, _charts())
    html = (tmp_path / "index.html").read_text()
    assert '<td><span title="MSFT">MSFT</span></td>' in html
    assert '<h2 class="company">MSFT</h2>' in (tmp_path / "charts" / "aapl.html").read_text()
