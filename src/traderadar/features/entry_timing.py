"""Price-only first-reversal clocks; oscillator confirmation is a separate fact."""

from typing import Any

from .contracts import FeatureBar, FeatureConfig, FeatureValue
from .smc import Price, atr_series, valid_prices
from .trend import ema, missing, ready


def entry_timing(
    prices: list[FeatureBar], config: FeatureConfig, values: dict[str, FeatureValue]
) -> dict[str, FeatureValue]:
    return _entry_timing(valid_prices(prices), config, values)


def _entry_timing(
    prices: list[Price], config: FeatureConfig, values: dict[str, FeatureValue]
) -> dict[str, FeatureValue]:
    n = len(prices)
    out = {}
    atrs = atr_series(prices)
    # Confirmed highs are reconstructed from dated prefixes, independent of latest candidates.
    targets = []
    left, right = config.pivot_left, config.pivot_right
    for origin in range(left, n - right):
        high = prices[origin].high
        surrounding = prices[origin - left : origin] + prices[origin + 1 : origin + right + 1]
        if all(high > b.high for b in surrounding):
            known = origin + right
            targets.append((known, high, prices[known].session_date.isoformat()))
    for period in (20, 50, 100, 200, None):
        key = f"ema{period}_entry_timing" if period else "breakout20_entry_timing"
        required = period or 21
        if n < required:
            out[key] = missing(n, required)
            continue
        means: list[Any] = ema([b.close for b in prices], period) if period else [None] * n
        episode: dict[str, Any] | None = None
        rearmed = False
        advance_count = 0
        for i, bar in enumerate(prices):
            if period:
                reference = means[i]
                if reference is None:
                    continue
                band = reference * config.touch_band_pct / 100
                touch = bar.low <= reference + band and bar.high >= reference - band
                reversal = bar.close > bar.open and bar.close >= reference
            else:
                if i < 20:
                    continue
                reference = max(b.high for b in prices[i - 20 : i])
                trigger = reference * (1 + config.breakout_buffer_pct / 100)
                touch = prices[i - 1].close <= trigger < bar.close
                reversal = touch
            if episode:
                if not episode["invalidated"] and bar.close < episode["invalidation_price"]:
                    episode["invalidated"] = True
                    episode["invalidation_session"] = bar.session_date.isoformat()
                advance_reference = reference if period else episode["reference_price"]
                advanced = bar.close >= advance_reference * (1 + config.advance_distance_pct / 100)
                advance_count = advance_count + 1 if advanced and (not period or not touch) else 0
                if advance_count >= config.advance_close_count:
                    rearmed = True
                expired = i - episode["touch_index"] >= config.episode_timeout_sessions
                if (
                    (episode["invalidated"] or expired)
                    and not touch
                    and bar.close > reference * (1 + config.episode_retire_distance_pct / 100)
                ):
                    rearmed = True
            separate_touch = (
                not period
                or i > 0
                and means[i - 1] is not None
                and prices[i - 1].low > means[i - 1] * (1 + config.touch_band_pct / 100)
            )
            if touch and (episode is None or rearmed and separate_touch):
                episode = dict(
                    touch_index=i,
                    touch_session=bar.session_date.isoformat(),
                    confirmation_index=None,
                    confirmation_session=None,
                    confirmation_price=None,
                    pullback_low=bar.low,
                    reference_price=reference,
                    invalidation_price=bar.low - (atrs[i] or 0) * 0.5 if period else reference,
                    invalidated=False,
                    invalidation_session=None,
                    target_price=None,
                    target_known_at=None,
                )
                rearmed = False
                advance_count = 0
            if not episode or episode["invalidated"]:
                continue
            if episode["confirmation_index"] is None:
                episode["pullback_low"] = min(episode["pullback_low"], bar.low)
                if reversal:
                    episode.update(
                        confirmation_index=i,
                        confirmation_session=bar.session_date.isoformat(),
                        confirmation_price=bar.close,
                    )
                    target = min(
                        (
                            t
                            for t in targets
                            if t[0] < i and i - t[0] < config.candidate_age and t[1] > bar.close
                        ),
                        key=lambda t: t[1],
                        default=None,
                    )
                    if target:
                        episode.update(target_price=target[1], target_known_at=target[2])
        bar = prices[-1]
        atr = atrs[-1]
        reference = means[-1] if period else max(b.high for b in prices[-21:-1])
        result: dict[str, Any]
        if episode is None:
            stage = (
                "APPROACHING"
                if period
                and n > period
                and abs(bar.close - reference) < abs(prices[-2].close - means[-2])
                else "UNKNOWN"
            )
            result = dict(
                stage=stage,
                touch_session=None,
                touch_age=None,
                confirmation_session=None,
                confirmation_age=None,
                confirmation_price=None,
                move_since_confirmation_pct=None,
                move_since_confirmation_atr=None,
                pullback_low=None,
                rebound_from_low_atr=None,
                invalidation_price=None,
                target_price=None,
                target_known_at=None,
                reward_risk=None,
                headroom_atr=None,
            )
        else:
            result = {k: v for k, v in episode.items() if not k.endswith("_index")}
            confirmation = episode["confirmation_price"]
            age = n - 1 - episode["confirmation_index"] if confirmation is not None else None
            gain = (bar.close - confirmation) / atr if confirmation is not None and atr else None
            stage = (
                "INVALIDATED"
                if episode["invalidated"]
                else "AT_SUPPORT"
                if confirmation is None
                else "EARLY_REVERSAL"
                if age is not None
                and age <= config.timing_fresh_sessions
                and gain is not None
                and gain <= config.timing_max_extension_atr
                else "RECOVERED"
                if gain is not None and gain <= config.timing_max_extension_atr
                else "EXTENDED"
            )
            target = episode["target_price"]
            reward = target - bar.close if target is not None else None
            risk = bar.close - episode["invalidation_price"]
            result.update(
                stage=stage,
                touch_age=n - 1 - episode["touch_index"],
                confirmation_age=age,
                move_since_confirmation_pct=100 * (bar.close / confirmation - 1)
                if confirmation
                else None,
                move_since_confirmation_atr=gain,
                rebound_from_low_atr=(bar.close - episode["pullback_low"]) / atr if atr else None,
                headroom_atr=reward / atr if reward is not None and atr else None,
                reward_risk=reward / risk if reward is not None and risk > 0 else None,
            )
        result["ema_extension_atr"] = (bar.close - reference) / atr if atr and period else None
        out[key] = ready(result, n, required)
    return out
