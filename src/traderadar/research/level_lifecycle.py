"""Active-level research view; consumers choose relevance independently of target selection."""

from collections.abc import Sequence
from typing import Any

from traderadar.features.contracts import FeatureBar

from .contracts import ActiveLevel
from .smc_sequences import replay_sequences


def replay_active_levels(bars: Sequence[FeatureBar], **kwargs: Any) -> tuple[ActiveLevel, ...]:
    return replay_sequences(bars, **kwargs).levels
