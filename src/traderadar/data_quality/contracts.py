"""Lossless, JSON-safe source representations and strict diagnostic policy."""

import hashlib
import json
from datetime import UTC, date, datetime, timedelta
from decimal import Decimal, InvalidOperation
from typing import Any

from pydantic import BaseModel, Field, field_validator

from traderadar.db.models import serialize_timestamp

QUALITY_VERSION = "strict-1"


def canonical(value: Any) -> bytes:
    return json.dumps(value, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()


def source_value(value: Any) -> Any:
    if value is None:
        return None
    if isinstance(value, (str, bool)):
        return value
    if isinstance(value, dict):
        return {str(k): source_value(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [source_value(v) for v in value]
    # Strings retain library scalar precision, including Decimal and nonfinite tags.
    return str(value)


class QualityIssue(BaseModel):
    symbol: str
    classification: str
    session_date: date | None = None
    severity: str = "error"
    rule_version: str = QUALITY_VERSION
    raw_row: dict[str, Any] = Field(default_factory=dict)
    diagnostics: dict[str, Any] = Field(default_factory=dict)


class ProviderReceipt(BaseModel):
    provider: str = "yahoo"
    attempt_id: str
    symbol_requested: str
    symbol_alias: str
    requested_start: date
    requested_end: date
    received_at: str
    source_as_of: str | None = None
    representation: str = "library_frame"
    adapter_version: str = "1"
    library_version: str = "unknown"
    parameters: dict[str, Any] = Field(default_factory=dict)
    payload: dict[str, Any] = Field(default_factory=dict)
    issues: list[QualityIssue] = Field(default_factory=list)

    @field_validator("received_at", "source_as_of")
    @classmethod
    def aware(cls, value: str | None) -> str | None:
        if not value:
            return value
        instant = datetime.fromisoformat(value)
        serialized = serialize_timestamp(instant)
        if instant > datetime.now(UTC) + timedelta(minutes=5):
            raise ValueError("Source timestamps exceed the five-minute clock-skew allowance")
        return serialized

    @property
    def content_sha256(self) -> str:
        return hashlib.sha256(canonical(self.payload)).hexdigest()


def classify_row(
    raw: dict[str, Any],
    basis: str = "yahoo-split-adjusted-1",
    calendar: Any = None,
    cutoff: datetime | None = None,
) -> list[dict[str, Any]]:
    """Diagnose exact decimal bounds without changing any prices."""
    diagnostics: dict[str, Any] = {"basis": basis}
    try:
        values = {key: Decimal(str(raw[key])) for key in ("Open", "High", "Low", "Close")}
        if any(not v.is_finite() or v <= 0 for v in values.values()):
            raise ValueError("nonpositive or nonfinite OHLC")
        volume = Decimal(str(raw["Volume"]))
        if not volume.is_finite() or volume < 0 or volume != volume.to_integral_value():
            raise ValueError("invalid volume")
    except (KeyError, InvalidOperation, ValueError) as exc:
        return [{"classification": "invalid_numeric", "diagnostics": {"reason": str(exc)}}]
    o, h, low, c = (values[key] for key in ("Open", "High", "Low", "Close"))
    discrepancy = max(low - o, low - c, o - h, c - h, Decimal(0))
    issues = []
    if discrepancy:
        diagnostics.update(
            discrepancy=str(discrepancy),
            relative=str(discrepancy / c),
            basis_points=str(discrepancy / c * 10000),
            values={k: str(v) for k, v in values.items()},
        )
        issues.append({"classification": "invalid_ohlc", "diagnostics": diagnostics})
    if calendar is not None and raw.get("session_date"):
        day = date.fromisoformat(str(raw["session_date"])[:10])
        if not calendar.sessions(day, day):
            issues.append({"classification": "non_session", "diagnostics": {}})
        elif cutoff is not None and day > calendar.latest_completed_session(cutoff):
            issues.append({"classification": "future_session", "diagnostics": {}})
    return issues
