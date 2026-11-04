"""Explicit local-evidence adapters. Never scan, ingest, mutate observations or use a network."""

from datetime import date
from pathlib import Path
from typing import Any

from traderadar.features.contracts import FeatureBar, FeatureConfig
from traderadar.features.levels import levels
from traderadar.market.calendar import MarketCalendar, NYSECalendar

from .common import atrs, prefix, validate
from .contracts import (
    Reference,
    RelativeStrengthSnapshot,
    SequenceSnapshot,
    ShadowConfig,
    TradeGeometrySnapshot,
    fingerprint,
)
from .relative_strength import compute_relative_context
from .repository import ResearchRepository
from .smc_sequences import replay_sequences
from .trade_geometry import compute_trade_geometry


def observation_payload(observation: Any) -> dict[str, Any]:
    """Accept persisted StrategyObservation or a copied JSON payload with its original ID."""
    raw = dict(observation) if isinstance(observation, dict) else dict(observation.payload)
    payload = dict(raw.get("assessment", raw))
    if isinstance(observation, dict):
        for name in ("observation_id", "security_id", "signal_session"):
            if name in raw:
                payload[name] = raw[name]
    else:
        payload.update(observation_id=observation.id, signal_session=observation.signal_session)
    if "security_id" not in payload:
        payload["security_id"] = raw.get("inputs", {})["security_id"]
    if payload.get("observation_id") is None:
        raise ValueError("Original immutable observation ID is required")
    return payload


def geometry_references(
    bars: list[FeatureBar],
    episode: dict[str, Any],
    *,
    config: ShadowConfig,
    calendar: MarketCalendar,
) -> tuple[Reference | None, Reference | None, tuple[Reference, ...], bool]:
    """Adapt existing strict pivots and completed prior periods with frozen source IDs."""
    if not bars or validate(bars, bars[-1].session_date, calendar=calendar):
        return None, None, (), False
    feature_config = FeatureConfig(pivot_left=config.pivot_left, pivot_right=config.pivot_right)
    values = levels(bars, bars, feature_config, atrs(bars)[-1], calendar)
    candidates = values["level_candidates"].value or []
    refs = []
    for row in candidates:
        source = row["source"]
        if source not in ("pwh", "pmh", "pivot_high"):
            continue
        known = date.fromisoformat(row["known_at"])
        # A resistance violated by a later close does not reactivate on a retracement.
        invalidated = next(
            (b.session_date for b in bars if b.session_date > known and b.close > row["price"]),
            None,
        )
        refs.append(
            Reference(
                source_id=f"{row['source_id']}:{row['pivot_session']}:{known}",
                source_type=source,
                price=row["price"],
                origin_session=row["pivot_session"],
                known_at=known,
                price_basis=bars[-1].price_basis,
                invalidated_at=invalidated,
                provenance={k: row[k] for k in ("period_start", "period_end") if k in row},
            )
        )
    target = None
    confirmation = episode.get("confirmation_session")
    confirmation = (
        date.fromisoformat(confirmation) if isinstance(confirmation, str) else confirmation
    )
    if confirmation and episode.get("target_price") is not None:
        # Legacy historical selection ignored current active lifecycle; recover from its own prefix.
        historical = levels(
            [b for b in bars if b.session_date <= confirmation],
            [b for b in bars if b.session_date <= confirmation],
            feature_config,
            None,
            calendar,
        )
        matching = [
            r
            for r in historical["level_candidates"].value or []
            if r["source"] == "pivot_high"
            and r["price"] == episode["target_price"]
            and r["known_at"] == episode.get("target_known_at")
            and date.fromisoformat(r["known_at"]) < confirmation
        ]
        if matching:
            row = min(matching, key=lambda r: (r["price"], r["known_at"], r["source_id"]))
            target = Reference(
                source_id=row["source_id"],
                source_type="pivot_high",
                price=row["price"],
                origin_session=row["pivot_session"],
                known_at=row["known_at"],
                price_basis=bars[-1].price_basis,
                provenance={
                    "eligibility": "legacy_confirmation_known_strictly_before;age_lt252",
                    "frozen": True,
                },
            )
    invalidation = None
    touch = episode.get("touch_session")
    touch = date.fromisoformat(touch) if isinstance(touch, str) else touch
    if touch and episode.get("invalidation_price") is not None:
        index = next((i for i, b in enumerate(bars) if b.session_date == touch), None)
        if index is not None:
            invalidation = Reference(
                source_id=f"episode:{touch}:invalidation",
                source_type="episode_invalidation",
                price=episode["invalidation_price"],
                origin_session=touch,
                known_at=touch,
                price_basis=bars[-1].price_basis,
                reference_atr=atrs(bars)[index],
                buffer_atr=episode.get("invalidation_buffer_atr", 0),
                provenance={
                    "construction": "original_episode_payload",
                    "buffer_unknown": "invalidation_buffer_atr" not in episode,
                },
            )
    complete = all(values[k].status == "READY" for k in ("pwh", "pmh"))
    return target, invalidation, tuple(refs), complete


class ResearchService:
    def __init__(
        self,
        root: Path,
        *,
        config: ShadowConfig | None = None,
        calendar: MarketCalendar | None = None,
        project_root: Path | None = None,
    ):
        self.repository = ResearchRepository(root, project_root=project_root)
        self.config = config or ShadowConfig()
        self.calendar = calendar or NYSECalendar()

    def geometry(
        self, run_id: str, observation: Any, bars: list[FeatureBar], **kwargs: Any
    ) -> TradeGeometrySnapshot:
        payload = observation_payload(observation)
        decision = payload.get("signal_session", payload.get("decision_session"))
        decision = date.fromisoformat(decision) if isinstance(decision, str) else decision
        if not isinstance(decision, date):
            raise ValueError("Decision session is required")
        episode = dict(payload.get("evidence", {}).get("entry_timing") or {})
        episode["selected_ema"] = payload.get("target_ema")
        selected = prefix(
            bars,
            decision,
            cutoff=kwargs.get("cutoff"),
            reconstructed=kwargs.get("reconstructed", True),
        )
        target, invalidation, refs, complete = geometry_references(
            selected, episode, config=self.config, calendar=self.calendar
        )
        snapshot = compute_trade_geometry(
            selected,
            episode,
            run_id=run_id,
            observation_id=payload["observation_id"],
            security_id=payload["security_id"],
            decision_session=decision,
            setup=payload["setup"],
            historical_target=target,
            invalidation=invalidation,
            resistance_candidates=refs,
            resistance_history_complete=complete,
            config=self.config,
            calendar=self.calendar,
            **kwargs,
        )
        self.repository.write_snapshot(snapshot)
        return snapshot

    def relative_context(self, **kwargs: Any) -> RelativeStrengthSnapshot:
        snapshot = compute_relative_context(config=self.config, calendar=self.calendar, **kwargs)
        self.repository.write_snapshot(snapshot)
        return snapshot

    def smc_sequences(self, **kwargs: Any) -> SequenceSnapshot:
        snapshot = replay_sequences(config=self.config, calendar=self.calendar, **kwargs)
        self.repository.write_snapshot(snapshot)
        return snapshot

    def capture_run(self, run_id: str, observations: list[dict[str, Any]], **metadata: Any) -> Path:
        return self.repository.write_manifest(
            run_id,
            {
                "configuration": self.config.model_dump(mode="json"),
                "configuration_fingerprint": fingerprint(self.config),
                "observations": observations,
                "eligible_denominator": len(observations),
                **metadata,
            },
        )
