"""Validated provider records and injectable provider interfaces."""

from datetime import date
from typing import Literal, Protocol, Self

from pydantic import BaseModel, ConfigDict, Field, model_validator

from traderadar.data_quality.contracts import ProviderReceipt, QualityIssue


class Listing(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    symbol: str = Field(min_length=1)
    exchange: str = Field(min_length=1)
    asset_type: Literal["stock", "etf"]
    name: str | None = None
    leveraged: bool | None = None
    inverse: bool | None = None
    provider_id: str | None = None


class DailyBar(BaseModel):
    session_date: date
    open: float = Field(gt=0, allow_inf_nan=False)
    high: float = Field(gt=0, allow_inf_nan=False)
    low: float = Field(gt=0, allow_inf_nan=False)
    close: float = Field(gt=0, allow_inf_nan=False)
    volume: int = Field(ge=0)
    adjusted_close: float | None = Field(default=None, gt=0, allow_inf_nan=False)
    dividends: float = Field(default=0, ge=0, allow_inf_nan=False)
    splits: float = Field(default=0, ge=0, allow_inf_nan=False)

    @model_validator(mode="after")
    def valid_range(self) -> Self:
        if self.low > min(self.open, self.close) or self.high < max(self.open, self.close):
            raise ValueError("OHLC prices fall outside low/high range")
        return self


class PriceBatch(BaseModel):
    receipts: list[ProviderReceipt] = Field(default_factory=list)
    issues: list[QualityIssue] = Field(default_factory=list)
    bars: dict[str, list[DailyBar]] = Field(default_factory=dict)
    errors: dict[str, str] = Field(default_factory=dict)


class ListingsProvider(Protocol):
    def fetch_listings(self) -> list[Listing]: ...


class PricesProvider(Protocol):
    def fetch_daily_bars(self, symbols: list[str], start: date, end: date) -> PriceBatch: ...
