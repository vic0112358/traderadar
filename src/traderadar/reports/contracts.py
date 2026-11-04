"""Versioned report identities, distinct from securities and trade streams."""

from datetime import date, datetime
from typing import Any

from pydantic import BaseModel, Field, field_validator

from traderadar.db.models import serialize_timestamp


class ScanManifest(BaseModel):
    schema_version: str = "SCAN_MANIFEST_V1"
    scan_id: str
    calculation_id: str
    created_at: datetime
    expected_session: date
    strategy_version: str
    ranking_version: str = "FRESHNESS_MULTIPLIER_V1"
    knowledge_cutoff: datetime
    reconstructed: bool = False
    source_state: dict[str, Any]
    configuration: dict[str, Any]
    source_observation_ids: list[int]
    source_fingerprints: dict[str, str]
    scan_sha256: str
    diagnostics: dict[str, Any] = Field(default_factory=dict)

    @field_validator("created_at", "knowledge_cutoff")
    @classmethod
    def aware_stamp(cls, value: datetime) -> datetime:
        return datetime.fromisoformat(serialize_timestamp(value))


class RankingReport(BaseModel):
    schema_version: str = "RANKING_EXPORT_V1"
    report_id: str
    scan_id: str
    calculation_id: str
    expected_session: date
    ranking_version: str = "FRESHNESS_MULTIPLIER_V1"
    limit: int
    distinct_security: bool
    rows: list[dict[str, Any]]
    components: list[dict[str, Any]]
    diagnostics: dict[str, Any]
