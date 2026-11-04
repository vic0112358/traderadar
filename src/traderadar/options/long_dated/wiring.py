"""Production wiring; constructing the cached gate performs no network calls."""

from collections.abc import Callable
from contextlib import AbstractContextManager

from sqlalchemy.orm import Session

from traderadar.config import Settings
from traderadar.options.long_dated.service import LongDatedEligibilityService


def build_gate(
    settings: Settings, sessions: Callable[[], AbstractContextManager[Session]]
) -> LongDatedEligibilityService:
    return LongDatedEligibilityService(
        sessions,
        policy=settings.long_dated_options,
        artifact_root=settings.data_dir / "options" / "eligibility",
    )
