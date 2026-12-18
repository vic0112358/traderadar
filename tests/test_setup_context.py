"""Episode state must be observed causally and separately for each EMA."""

from datetime import date, timedelta

import pytest

from traderadar.features.contracts import FeatureBar, FeatureConfig
from traderadar.features.setup_context import bounce_context


def context(closes: list[float], period: int, **kwargs: object) -> dict:
    bars = [
        FeatureBar(
            session_date=date(2024, 1, 1) + timedelta(days=i),
            open=c - 0.1,
            high=c + 0.1,
            low=c - 0.1,
            close=c,
            volume=100,
        )
        for i, c in enumerate(closes)
    ]
    # Target rises independently of the close; each touch uses its dated EMA.
    targets = [100 + i * 0.001 for i in range(len(bars))]
    return bounce_context(bars, targets, period, FeatureConfig(**kwargs))


@pytest.mark.parametrize("period", [50, 100, 200])
def test_cluster_firstness_and_reaction_window(period: int) -> None:
    key = f"ema{period}_advance_episode"
    closes = [106.0] * 7 + [100.0, 100.0, 104.0, 100.0]
    first = context(closes[:8], period)[key].value
    assert first["first_retest"] and first["touch_count"] == 1
    consecutive = context(closes[:9], period)[key].value
    assert consecutive["touch_count"] == 1 and consecutive["touch_session_count"] == 2
    second = context(closes, period)[key].value
    assert second["touch_count"] == 2 and not second["first_retest"]
    assert second["cluster_start"] == "2024-01-11"
    late = context(closes + [104.0] * 4, period)[key].value
    assert not late["in_reaction_window"]


@pytest.mark.parametrize("period", [50, 100, 200])
def test_retirement_rearm_and_partial_history(period: int) -> None:
    key = f"ema{period}_advance_episode"
    assert context([100.0] * 9, period)[key].status == "WARMUP"
    original = context([106.0] * 7, period)[key].value
    assert original["known_at"] == "2024-01-05"
    retired = context([106.0] * 7 + [97.0], period)[key]
    assert retired.status == "READY" and retired.value is None
    rearmed = context([106.0] * 7 + [97.0] + [106.0] * 3, period)[key].value
    assert rearmed["episode_id"] != original["episode_id"]
    assert rearmed["origin"] == "2024-01-09"
    assert context([106.0] * 7, period, episode_timeout_sessions=1)[key].value is None


def test_target_warmup_is_independent() -> None:
    bars = [
        FeatureBar(
            session_date=date(2024, 1, 1), open=106, high=107, low=105, close=106, volume=100
        )
    ] * 10
    assert (
        bounce_context(bars, [None] * 10, 200, FeatureConfig())["ema200_advance_episode"].status
        == "WARMUP"
    )


def test_touch_uses_each_bars_target_and_inclusive_band() -> None:
    closes = [106.0] * 7 + [100.507]
    result = context(closes, 50)["ema50_advance_episode"].value
    assert result["touch_count"] == 1
    assert result["cluster_low"] == pytest.approx(100.407)
    # The low sits above the old 100.0 target's band but inside the current target band.
    bars = [
        FeatureBar(
            session_date=date(2024, 1, 1) + timedelta(days=i),
            open=c,
            close=c,
            high=c,
            low=c,
            volume=100,
        )
        for i, c in enumerate(closes)
    ]
    targets = [100 + i * 0.001 for i in range(len(bars))]
    bars[-1].low = targets[-1] * 1.005
    bars[-1].high = bars[-1].low
    assert bounce_context(bars, targets, 50, FeatureConfig())["ema50_touch_count"].value == 1


def test_shared_config_rejects_nonfinite_or_invalid_thresholds() -> None:
    from pydantic import ValidationError

    for overrides in (
        {"advance_close_count": 0},
        {"touch_band_pct": float("nan")},
        {"episode_retire_distance_pct": 100},
        {"reaction_sessions": -1},
    ):
        with pytest.raises(ValidationError):
            FeatureConfig(**overrides)
