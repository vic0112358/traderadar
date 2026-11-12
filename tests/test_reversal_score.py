from traderadar.reversal.fit import WeightModel
from traderadar.reversal.score import candidate_score, ranking_key
from traderadar.reversal.signals import SIGNAL_NAMES
from traderadar.strategies.config import LongCallConfig


def _model() -> WeightModel:
    return WeightModel(
        weights={n: 1.0 for n in SIGNAL_NAMES},
        means={n: 0.0 for n in SIGNAL_NAMES},
        scales={n: 1.0 for n in SIGNAL_NAMES},
        intercept=0.5,
        horizon=10,
        alpha=1.0,
    )


def test_default_is_not_adopted():
    assert LongCallConfig().reversal_adopted is False
    assert LongCallConfig().strategy_version == "LONG_CALL_TIMING_V3"


def test_v3_order_unchanged_when_not_adopted():
    v3_key = (1, False, -0.5, "AAA")
    assert ranking_key(LongCallConfig(), v3_key, 9.0) is v3_key
    assert ranking_key(LongCallConfig(), v3_key, None) is v3_key


def test_v4_order_used_when_adopted():
    config = LongCallConfig(reversal_adopted=True)
    better_v4_worse_v3 = ranking_key(config, (5, "ZZZ"), 2.0)
    worse_v4_better_v3 = ranking_key(config, (0, "AAA"), 1.0)
    assert better_v4_worse_v3 < worse_v4_better_v3
    assert ranking_key(config, (0, "AAA"), None)[0] == float("inf")


def test_candidate_score_is_raw_prediction_or_none():
    signals = {n: 1.0 for n in SIGNAL_NAMES}
    assert candidate_score(_model(), signals) == 0.5 + len(SIGNAL_NAMES)
    signals[SIGNAL_NAMES[0]] = None
    assert candidate_score(_model(), signals) is None
