"""Explicit evidence gate and frozen, regularized chronological binary model.

Never promotes live weights. Labels must be completed net-of-cost outcomes;
held-out probability verification and economic validation are distinct.
"""

from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from math import exp, isfinite, log, sqrt
from typing import Any, Literal, Self

from pydantic import Field, model_validator

from traderadar.portfolio.contracts import Record, digest, identity
from traderadar.portfolio.repository import PortfolioRepository


class CalibrationProtocol(Record):
    version: str
    feature_names: tuple[str, ...]
    min_completed: int = Field(200, ge=10)
    min_per_class: int = Field(40, ge=2)
    min_effective_clusters: int = Field(50, ge=2)
    min_per_parameter: int = Field(20, ge=2)
    min_regimes: int = Field(2, ge=1)
    min_sectors: int = Field(3, ge=1)
    min_test: int = Field(40, ge=4)
    max_probability_se: float = Field(0.10, gt=0, le=0.5)
    embargo_days: int = Field(7, ge=0)
    regularization: float = Field(1.0, gt=0)
    train_end: datetime
    validation_end: datetime
    test_end: datetime

    @model_validator(mode="after")
    def chronology(self) -> Self:
        if not self.train_end < self.validation_end < self.test_end:
            raise ValueError("chronological split cutoffs required")
        if not self.feature_names or len(set(self.feature_names)) != len(self.feature_names):
            raise ValueError("unique nonempty feature names required")
        return self


class CalibrationObservation(Record):
    id: str
    security_id: int
    cluster_id: str
    asof: datetime
    feature_known_at: datetime
    completed_at: datetime | None
    label_known_at: datetime | None
    label: Literal[0, 1] | None
    features: dict[str, float]
    regime: str
    sector: str
    net_pnl: float | None = None
    frozen_baseline_probability: float | None = Field(None, ge=0, le=1)


def assess_calibration(
    observations: Sequence[CalibrationObservation], protocol: CalibrationProtocol, *, asof: datetime
) -> tuple[
    dict[str, Any],
    tuple[list[CalibrationObservation], list[CalibrationObservation], list[CalibrationObservation]],
]:
    if asof.tzinfo is None:
        raise ValueError("aware research asof required")
    if len({o.id for o in observations}) != len(observations):
        raise ValueError("duplicate calibration observation IDs")
    valid = [
        o
        for o in observations
        if o.label is not None
        and o.completed_at is not None
        and o.label_known_at is not None
        and o.feature_known_at <= o.asof
        and o.asof <= o.completed_at <= o.label_known_at <= asof
        and o.net_pnl is not None
        and isfinite(o.net_pnl)
        and all(k in o.features and isfinite(o.features[k]) for k in protocol.feature_names)
    ]
    embargo = timedelta(days=protocol.embargo_days)
    train = [
        o
        for o in valid
        if o.completed_at is not None
        and o.label_known_at is not None
        and o.completed_at <= protocol.train_end
        and o.label_known_at <= protocol.train_end
        and o.asof <= protocol.train_end
    ]
    val = [
        o
        for o in valid
        if o.completed_at is not None
        and o.label_known_at is not None
        and o.asof > protocol.train_end + embargo
        and o.completed_at <= protocol.validation_end
        and o.label_known_at <= protocol.validation_end
    ]
    test = [
        o
        for o in valid
        if o.completed_at is not None
        and o.label_known_at is not None
        and o.asof > protocol.validation_end + embargo
        and o.completed_at <= protocol.test_end
        and o.label_known_at <= protocol.test_end
    ]
    # Purge repeated underlying/cluster exposure between cohorts to prevent clustered leakage.
    train_groups = {o.cluster_id for o in train} | {str(o.security_id) for o in train}
    val = [
        o
        for o in val
        if o.cluster_id not in train_groups and str(o.security_id) not in train_groups
    ]
    prior_groups = train_groups | {o.cluster_id for o in val} | {str(o.security_id) for o in val}
    test = [
        o
        for o in test
        if o.cluster_id not in prior_groups and str(o.security_id) not in prior_groups
    ]
    retained = train + val + test
    counts = {
        "provided": len(observations),
        "point_in_time_eligible_before_split": len(valid),
        "completed_eligible": len(retained),
        "positive": sum(o.label == 1 for o in retained),
        "negative": sum(o.label == 0 for o in retained),
        "effective_clusters": len({o.cluster_id for o in retained}),
        "regimes": len({o.regime for o in retained}),
        "sectors": len({o.sector for o in retained}),
    }
    for name, rows in [("train", train), ("validation", val), ("test", test)]:
        counts[name + "_effective_clusters"] = len({o.cluster_id for o in rows})
        counts[name + "_regimes"] = len({o.regime for o in rows})
        counts[name + "_sectors"] = len({o.sector for o in rows})
        counts[name] = len(rows)
        counts[name + "_positive"] = sum(o.label == 1 for o in rows)
        counts[name + "_negative"] = sum(o.label == 0 for o in rows)
    effective = counts["test_effective_clusters"]
    se = 0.5 / sqrt(effective) if effective else None
    reasons = []
    for name, minimum in [
        ("completed_eligible", protocol.min_completed),
        ("positive", protocol.min_per_class),
        ("negative", protocol.min_per_class),
        ("effective_clusters", protocol.min_effective_clusters),
        ("regimes", protocol.min_regimes),
        ("sectors", protocol.min_sectors),
        ("train", (len(protocol.feature_names) + 1) * protocol.min_per_parameter),
        ("test", protocol.min_test),
        ("validation", protocol.min_test),
        (
            "train_effective_clusters",
            (len(protocol.feature_names) + 1) * protocol.min_per_parameter,
        ),
        ("test_effective_clusters", protocol.min_test),
        ("test_regimes", protocol.min_regimes),
        ("test_sectors", protocol.min_sectors),
        ("train_regimes", protocol.min_regimes),
        ("train_sectors", protocol.min_sectors),
    ]:
        if counts[name] < minimum:
            reasons.append(name.upper() + "_BELOW_PROTOCOL_MINIMUM")
    if any(
        not counts[n + "_positive"] or not counts[n + "_negative"]
        for n in ("train", "validation", "test")
    ):
        reasons.append("BOTH_CLASSES_REQUIRED_IN_EACH_SPLIT")
    if se is None or se > protocol.max_probability_se:
        reasons.append("CLUSTER_ADJUSTED_PRECISION_INSUFFICIENT")
    return {
        "status": "INSUFFICIENT_EVIDENCE" if reasons else "READY_FOR_EXPERIMENT",
        "counts": counts,
        "worst_case_probability_se": se,
        "reason_codes": reasons,
        "protocol": protocol.model_dump(mode="json"),
        "automatic_promotion": False,
    }, (train, val, test)


def fit_calibration(
    observations: Sequence[CalibrationObservation], protocol: CalibrationProtocol, *, asof: datetime
) -> dict[str, Any]:
    gate, splits = assess_calibration(observations, protocol, asof=asof)
    if gate["status"] != "READY_FOR_EXPERIMENT":
        return gate
    train, val, test = splits
    names = protocol.feature_names
    means = [sum(o.features[k] for o in train) / len(train) for k in names]
    scales = [
        sqrt(sum((o.features[k] - m) ** 2 for o in train) / len(train)) or 1.0
        for k, m in zip(names, means)
    ]

    def vector(o: CalibrationObservation) -> list[float]:
        return [1.0] + [(o.features[k] - m) / s for k, m, s in zip(names, means, scales)]

    def sigmoid(z: float) -> float:
        return 1 / (1 + exp(-max(-40.0, min(40.0, z))))

    coefficients = [0.0] * (len(names) + 1)
    # Fixed protocol hyperparameters; no final-test tuning.
    vectors = [(vector(o), int(o.label or 0)) for o in train]
    for _ in range(1500):
        gradient = [0.0] * len(coefficients)
        for x, y in vectors:
            error = sigmoid(sum(a * b for a, b in zip(coefficients, x))) - y
            for j, v in enumerate(x):
                gradient[j] += error * v / len(train)
        for j in range(len(coefficients)):
            penalty = protocol.regularization * coefficients[j] / len(train) if j else 0.0
            coefficients[j] -= 0.05 * (gradient[j] + penalty)
    prior = sum(int(o.label or 0) for o in train) / len(train)

    def metrics(
        rows: Sequence[CalibrationObservation], predict: Callable[[CalibrationObservation], float]
    ) -> dict[str, Any]:
        predictions = [(max(1e-12, min(1 - 1e-12, predict(o))), int(o.label or 0)) for o in rows]
        return {
            "count": len(rows),
            "brier": sum((p - y) ** 2 for p, y in predictions) / len(rows),
            "log_loss": -sum(y * log(p) + (1 - y) * log(1 - p) for p, y in predictions) / len(rows),
            "reliability": [
                {
                    "bin": b,
                    "count": len(v),
                    "mean_probability": sum(p for p, y in v) / len(v) if v else None,
                    "observed_frequency": sum(y for p, y in v) / len(v) if v else None,
                }
                for b in range(10)
                for v in [[(p, y) for p, y in predictions if min(9, int(p * 10)) == b]]
            ],
        }

    def predict(o: CalibrationObservation) -> float:
        return sigmoid(sum(a * b for a, b in zip(coefficients, vector(o))))

    validation, heldout = metrics(val, predict), metrics(test, predict)
    baseline = metrics(test, lambda o: prior)
    frozen_rows = [o for o in test if o.frozen_baseline_probability is not None]
    verified = heldout["brier"] < baseline["brier"] and heldout["log_loss"] < baseline["log_loss"]
    result = dict(
        gate,
        status="EXPERIMENT_FITTED",
        feature_names=names,
        coefficients=coefficients,
        train_means=means,
        train_scales=scales,
        validation=validation,
        heldout=heldout,
        unchanged_train_prior_baseline=baseline,
        frozen_baseline=(
            metrics(frozen_rows, lambda o: float(o.frozen_baseline_probability or 0))
            if frozen_rows
            else None
        ),
        probability_status="HELDOUT_VERIFIED_EXPERIMENTAL"
        if verified
        else "UNVERIFIED_EXPERIMENTAL",
        calibrated=verified,
        economic_validation="NOT_ESTABLISHED",
        data_hash=digest([o.model_dump(mode="json") for o in observations]),
        split_ids={
            n: [o.id for o in rows] for n, rows in zip(("train", "validation", "test"), splits)
        },
    )
    result["id"] = identity(result)
    return result


def persist_calibration(
    observations: Sequence[CalibrationObservation],
    protocol: CalibrationProtocol,
    *,
    asof: datetime,
    trial_id: str,
    repository: PortfolioRepository,
) -> dict[str, Any]:
    """Attach an experiment to the existing research trial; never register another ledger."""
    if not trial_id:
        raise ValueError("existing research trial_id required")
    result = fit_calibration(observations, protocol, asof=asof)
    result["trial_id"] = str(trial_id)
    result["asof"] = asof.isoformat()
    result["data_hash"] = digest([o.model_dump(mode="json") for o in observations])
    result["id"] = identity(result)
    repository.write("calibration", result)
    return result
