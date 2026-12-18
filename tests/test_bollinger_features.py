"""Population bands, dated rejection, and strict subsequent confirmation."""

from datetime import date, timedelta
from statistics import fmean, pstdev

import pytest

from traderadar.features.bollinger import bollinger
from traderadar.features.contracts import FeatureBar


def bars(closes: list[float], *, weekly: bool = False) -> list[FeatureBar]:
    return [
        FeatureBar(
            session_date=date(2024, 1, 5) + timedelta(days=i * (7 if weekly else 1)),
            open=c,
            high=c + 0.1,
            low=c - 0.1,
            close=c,
            volume=100,
            timeframe="1w" if weekly else "1d",
        )
        for i, c in enumerate(closes)
    ]


def test_population_bands_and_normalized_location() -> None:
    closes = [float(i) for i in range(1, 21)]
    out = bollinger(bars(closes))
    middle, deviation = fmean(closes), 2 * pstdev(closes)
    assert out["bb_middle20"].value == middle
    assert out["bb_upper20"].value == pytest.approx(middle + deviation)
    assert out["bb_lower20"].value == pytest.approx(middle - deviation)
    assert out["bb_percent_b"].value == pytest.approx((20 - middle + deviation) / (2 * deviation))
    assert out["bb_bandwidth_pct"].value == pytest.approx(200 * deviation / middle)


def test_warmup_flat_and_ready_absence() -> None:
    for count in (0, 19):
        assert all(
            v.status == "WARMUP" and v.value is None
            for v in bollinger(bars([100.0] * count)).values()
        )
    flat = bollinger(bars([100.0] * 20))
    assert flat["bb_percent_b"].status == "UNDEFINED"
    assert flat["bb_bandwidth_pct"].value == 0
    data = bars([100 + i % 2 for i in range(22)])
    out = bollinger(data)["bollinger_pullback"]
    assert out.status == "READY"
    assert out.value["rejection"] is False
    assert out.value["follow_through"] is False
    assert out.value["touch_session"] is None


@pytest.mark.parametrize("weekly", [False, True])
def test_touch_follow_through_age_window_and_causality(weekly: bool) -> None:
    data = bars(
        [99.0 if i % 2 == 0 else 101.0 for i in range(19)] + [96.0, 97.0, 98.0], weekly=weekly
    )
    # A varied baseline places 99 inside its own lower band.
    data[19].open = 98
    data[19].close = 99
    data[19].low = 97.8
    data[19].high = 99.1
    data[20].open = 98.6
    data[20].close = 99
    data[20].low = 98.6
    data[20].high = 99.1
    today = bollinger(data[:20])["bollinger_pullback"].value
    assert today["rejection"] is True
    assert today["follow_through"] is None
    assert today["touch_age"] == 0
    tomorrow = bollinger(data[:21])["bollinger_pullback"].value
    assert tomorrow["follow_through"] is True
    assert tomorrow["touch_age"] == 1
    assert tomorrow["touch_session"] == data[19].session_date.isoformat()
    assert tomorrow["touch_midpoint"] == pytest.approx(98.45)
    data[21].open = data[21].close = 99
    data[21].low = 98.9
    data[21].high = 99.1
    assert bollinger(data)["bollinger_pullback"].value["rejection"] is False
    assert bollinger(data[:20])["bollinger_pullback"].value == today


def test_twenty_bars_leave_prior_touch_and_follow_through_unknown() -> None:
    data = bars([99.0 if i % 2 == 0 else 101.0 for i in range(20)])
    out = bollinger(data)
    assert out["bb_lower20"].status == "READY"
    pullback = out["bollinger_pullback"]
    assert pullback.status == "READY"
    assert pullback.value["lower_half"] is False
    assert pullback.value["rejection"] is None
    assert pullback.value["follow_through"] is None
    assert pullback.value["touch_session"] is None


def test_touch_uses_dated_band_and_requires_close_back_inside() -> None:
    data = bars([100.0] * 19 + [99.0, 80.0])
    data[19].low = 97.8
    # Prior lower band is ~99.514; 99 is outside, so no rejection.
    out = bollinger(data)["bollinger_pullback"].value
    assert out["lower_half"] is True
    assert out["rejection"] is False
    data[19].close = 99.8
    data[19].high = 100
    data[19].low = 99.5
    out = bollinger(data)["bollinger_pullback"].value
    # The prior lower band is ~99.903; its low touches even though it is far
    # above today's lower band. Closing outside still cannot reject.
    assert out["rejection"] is False
    data[19].close = 100
    data[19].low = 99.5
    out = bollinger(data)["bollinger_pullback"].value
    assert out["rejection"] is True
    assert out["follow_through"] is False


@pytest.mark.parametrize("opening,closing", [(99.0, 99.0), (99.1, 99.0), (98.0, 98.4)])
def test_follow_through_requires_bullish_body_and_midpoint(opening: float, closing: float) -> None:
    data = bars([100.0] * 20 + [closing])
    data[19].low, data[19].high = 97, 102
    data[20].open = opening
    data[20].high = max(opening, closing) + 0.1
    data[20].low = min(opening, closing) - 0.1
    assert bollinger(data)["bollinger_pullback"].value["follow_through"] is False
