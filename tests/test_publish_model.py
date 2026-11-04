from datetime import UTC, date, datetime

from traderadar.publish.charts import ChartSeries, chart_filename
from traderadar.publish.model import build_day_model
from traderadar.reports.contracts import ScanManifest
from traderadar.strategies.contracts import (
    CandidateAssessment,
    Profile,
    ScanReport,
    ScanState,
    SetupType,
    TechnicalScore,
)


def candidate(security_id: int, symbol: str) -> CandidateAssessment:
    score = TechnicalScore(
        components=[dict(name="target_proximity", maximum=60, earned_points=36, available=True)],
        earned_points=36,
        available_max=60,
        coverage=1,
        technical_normalized=60.0,
    )
    return CandidateAssessment(
        security_id=security_id,
        symbol=symbol,
        profile=Profile.CORE,
        setup=SetupType.CORE_EMA20_PULLBACK,
        state=ScanState.DEVELOPING,
        score_contract="TEST",
        signal_session=date(2026, 10, 15),
        phase="EARLY",
        score=score,
        candidate_id=f"c{security_id}",
    )


def manifest() -> ScanManifest:
    now = datetime(2026, 10, 15, 21, tzinfo=UTC)
    return ScanManifest(
        scan_id="scan-1",
        calculation_id="calc-1",
        created_at=now,
        expected_session=date(2026, 10, 15),
        strategy_version="TEST",
        knowledge_cutoff=now,
        source_state={},
        configuration={},
        source_observation_ids=[],
        source_fingerprints={},
        scan_sha256="abc",
    )


def report(groups: dict[str, list[CandidateAssessment]]) -> ScanReport:
    return ScanReport(
        expected_session=date(2026, 10, 15), strategy_version="TEST", ranked_candidates=groups
    )


def test_empty_scan_renders_valid_day():
    model = build_day_model(report({}), manifest(), {}, {})
    assert model.rows == []
    assert model.session == "2026-10-15"
    assert model.scan_id == "scan-1"


def test_row_without_chart_keeps_row_with_no_link():
    c = candidate(1, "AAA")
    model = build_day_model(report({"CORE": [c]}), manifest(), {}, {})
    assert len(model.rows) == 1
    assert model.rows[0].chart_path is None
    assert model.rows[0].score == 36
    assert model.rows[0].components[0]["name"] == "target_proximity"


def test_row_with_chart_and_watch_state():
    c = candidate(1, "AAA")
    charts = {(1, c.setup.value): ChartSeries(dates=["2026-10-15"], series={})}
    states = {(1, c.setup.value): "WATCHING"}
    model = build_day_model(report({"CORE": [c]}), manifest(), states, charts)
    row = model.rows[0]
    assert row.chart_path == "charts/" + chart_filename("AAA", c.setup.value)
    assert row.watch_state == "WATCHING"


def test_rows_follow_ranked_group_order():
    a, b, c = candidate(1, "AAA"), candidate(2, "BBB"), candidate(3, "CCC")
    model = build_day_model(report({"Z": [a], "A": [b, c]}), manifest(), {}, {})
    assert [r.symbol for r in model.rows] == ["AAA", "BBB", "CCC"]


def test_watch_state_is_per_setup_for_same_security():
    a = candidate(1, "SEI")
    b = candidate(1, "SEI").model_copy(update={"setup": SetupType.CORE_EMA50_PULLBACK})
    states = {(1, a.setup.value): "WATCHING", (1, b.setup.value): "DEVELOPING"}
    model = build_day_model(report({"CORE": [a, b]}), manifest(), states, {})
    assert [r.watch_state for r in model.rows] == ["WATCHING", "DEVELOPING"]
    assert model.disclaimer == "Technical screening output only. Not investment advice."


def test_short_name_examples():
    from traderadar.publish.model import short_name

    assert short_name("Atlassian Corporation  - Class A Common Stock") == "Atlassian Corporation"
    assert short_name("Humana Inc. Common Stock") == "Humana"
    assert short_name("The Kraft Heinz Company Common Stock") == "The Kraft Heinz Company"
    assert short_name("Foo Holdings, Inc. Ordinary Shares") == "Foo Holdings"
    assert short_name("Common Stock") == "Common Stock"  # stripping would leave nothing
    assert short_name("Corporation") == "Corporation"
    assert short_name(None) is None and short_name("  ") is None


def test_day_model_carries_company_names():
    c = candidate(1, "AAA")
    model = build_day_model(
        report({"CORE": [c]}), manifest(), {}, {}, {1: "Humana Inc. Common Stock"}
    )
    assert model.rows[0].company == "Humana"
    assert model.rows[0].company_full == "Humana Inc. Common Stock"
    assert build_day_model(report({"CORE": [c]}), manifest(), {}, {}).rows[0].company is None
