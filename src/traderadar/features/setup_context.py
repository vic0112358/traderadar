"""Causal daily advance episodes, retest clusters and confirmed swing evidence."""

from typing import Any

from .contracts import FeatureBar, FeatureConfig, FeatureValue
from .trend import ema, missing, ready, slope


def bounce_context(
    prices: list[FeatureBar], series: list[float | None], period: int, config: FeatureConfig
) -> dict[str, FeatureValue]:
    """Derive one target independently from its own initialized contiguous history."""
    count = len(prices)
    episode: dict[str, Any] | None = None
    run = 0
    touching = False
    last_touch: int | None = None
    retired = False
    for i, (bar, target) in enumerate(zip(prices, series)):
        if target is None:
            continue
        close = float(bar.close)  # type: ignore[arg-type]
        window = series[max(0, i - 4) : i + 1]
        rising = len(window) == 5 and all(v is not None for v in window)
        rising = rising and slope([float(v) for v in window if v is not None]) > 0
        if episode and (
            i - episode["armed_index"] > config.episode_timeout_sessions
            or close < target * (1 - config.episode_retire_distance_pct / 100)
        ):
            episode = None
            touching = False
            last_touch = None
            run = 0
            retired = True
            # Retirement cannot also count toward a new advance.
            continue
        if episode is None:
            run = run + 1 if close >= target * (1 + config.advance_distance_pct / 100) else 0
            if run >= config.advance_close_count and rising:
                origin = prices[i - config.advance_close_count + 1].session_date.isoformat()
                known = bar.session_date.isoformat()
                episode = dict(
                    active=True,
                    episode_id=f"EMA{period}:{origin}:{known}",
                    origin=origin,
                    origin_session=origin,
                    known_at=known,
                    armed_index=i,
                    touch_count=0,
                    touch_session_count=0,
                    cluster_start=None,
                    cluster_end=None,
                    cluster_index=None,
                    cluster_low=None,
                    cluster_low_session=None,
                )
                retired = False
                run = 0
            continue
        touch = (
            float(bar.low) <= target * (1 + config.touch_band_pct / 100)  # type: ignore[arg-type]
            and float(bar.high) >= target * (1 - config.touch_band_pct / 100)  # type: ignore[arg-type]
        )
        if touch:
            if not touching:
                episode["touch_count"] += 1
                episode["cluster_start"] = bar.session_date.isoformat()
                episode["cluster_index"] = i
                episode["cluster_low"] = bar.low
                episode["cluster_low_session"] = bar.session_date.isoformat()
            if bar.low < episode["cluster_low"]:
                episode["cluster_low"] = bar.low
                episode["cluster_low_session"] = bar.session_date.isoformat()
            episode["cluster_end"] = bar.session_date.isoformat()
            episode["touch_session_count"] += 1
            last_touch = i
        touching = touch
    key = f"ema{period}"
    if episode is None:
        # A retired episode is observable absence; an unarmed cache is unknown history.
        state = (
            ready(None, count)
            if retired
            else missing(
                count, period + 4 + config.advance_close_count - 1, "EPISODE_HISTORY_UNKNOWN"
            )
        )
        return {
            name: state.model_copy(deep=True)
            for name in (
                key + "_advance_episode",
                f"bars_since_{key}_touch",
                key + "_first_retest",
                key + "_touch_count",
                key + "_touch_session_count",
                key + "_bounce_confirmation",
            )
        }
    cluster_index = episode.pop("cluster_index")
    armed_index = episode.pop("armed_index")
    cluster_age = count - 1 - cluster_index if cluster_index is not None else None
    episode.update(
        age_sessions=count - 1 - armed_index,
        age=count - 1 - armed_index,
        cluster_age=cluster_age,
        first_retest=episode["touch_count"] == 1,
        cluster_number=episode["touch_count"],
        in_reaction_window=cluster_age is not None and cluster_age <= config.reaction_sessions,
        touching=touching,
    )
    return {
        key + "_bounce_confirmation": missing(count, 32, "MOMENTUM_CONFIRMATION_UNKNOWN"),
        key + "_advance_episode": ready(episode, count),
        f"bars_since_{key}_touch": ready(count - 1 - last_touch if last_touch else None, count),
        key + "_first_retest": ready(episode["first_retest"], count),
        key + "_touch_count": ready(episode["touch_count"], count),
        key + "_touch_session_count": ready(episode["touch_session_count"], count),
    }


def setup_context(
    prices: list[FeatureBar], config: FeatureConfig, values: dict[str, FeatureValue]
) -> dict[str, FeatureValue]:
    out: dict[str, FeatureValue] = {}
    closes = [float(b.close) for b in prices if b.close is not None]
    for period in (50, 100, 200):
        key = f"ema{period}"
        out.update(bounce_context(prices, ema(closes, period), period, config))
        out[f"distance_{key}_pct"] = values[key + "_distance_pct"].model_copy(deep=True)
        out[f"approach_velocity_{key}"] = values[key + "_approach_velocity"].model_copy(deep=True)
        if out[key + "_advance_episode"].value is not None:
            k, previous = values["stochrsi_k3"], values["stochrsi_k3_previous"]
            cross = values["stochrsi_kd_event"]
            recovery: bool | None = None
            if k.status == previous.status == "READY":
                recovery = k.value > previous.value
            if cross.status == "READY" and cross.value is not None:
                recovery = recovery or (
                    cross.value["direction"] == "BULLISH" and cross.value["age_sessions"] <= 5
                )
            if prices and values[key].status == "READY" and recovery is not None:
                out[key + "_bounce_confirmation"] = ready(
                    prices[-1].close > prices[-1].open  # type: ignore[operator]
                    and prices[-1].close >= values[key].value
                    and recovery,
                    len(prices),
                )
            else:
                out[key + "_bounce_confirmation"] = missing(
                    len(prices), 32, "MOMENTUM_CONFIRMATION_UNKNOWN"
                )
    confirmed = values.get("confirmed_high")
    out["prior_swing_high"] = (
        confirmed.model_copy(deep=True)
        if confirmed
        else missing(len(prices), config.pivot_left + config.pivot_right + 1)
    )
    if out["prior_swing_high"].value:
        reference = out["prior_swing_high"].value
        reference["session_date"] = reference["pivot_session"]
    return out
