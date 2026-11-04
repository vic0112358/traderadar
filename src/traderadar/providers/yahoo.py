"""Yahoo split-adjusted, dividend-unadjusted OHLC; retries belong to the ingestion service.

Download semantics: https://github.com/ranaroussi/yfinance/blob/main/yfinance/multi.py
"""

from datetime import date, datetime
from importlib.metadata import version
from pathlib import Path
from typing import Any
from uuid import uuid4
from zoneinfo import ZoneInfo

from traderadar.data_quality.contracts import (
    ProviderReceipt,
    QualityIssue,
    classify_row,
    source_value,
)
from traderadar.providers.contracts import DailyBar, PriceBatch


class YFinanceProvider:
    def __init__(
        self,
        *,
        cache_dir: Path,
        batch_size: int = 50,
        threads: int = 4,
        timeout: float = 30,
        downloader: Any = None,
        receipt_sink: Any = None,
        calendar: Any = None,
        retain_successful_payloads: bool = False,
    ) -> None:
        if batch_size < 1 or not 1 <= threads <= 32:
            raise ValueError("batch_size must be positive and threads between 1 and 32")
        self.artifacts: Any = None
        self.cache_dir = Path(cache_dir)
        self.batch_size, self.threads, self.timeout = batch_size, threads, timeout
        self.downloader = downloader
        self.receipt_sink, self.calendar = receipt_sink, calendar
        self.retain_successful_payloads = retain_successful_payloads

    def fetch_daily_bars(self, symbols: list[str], start: date, end: date) -> PriceBatch:
        import pandas as pd  # type: ignore[import-untyped]

        if start >= end:
            raise ValueError("end must be later than start (exclusive)")
        downloader = self.downloader
        if downloader is None:
            import yfinance as yf  # type: ignore[import-untyped]

            self.cache_dir.mkdir(parents=True, exist_ok=True)
            yf.set_tz_cache_location(str(self.cache_dir))
            downloader = yf.download
        result = PriceBatch()
        symbols = list(dict.fromkeys(symbols))
        for offset in range(0, len(symbols), self.batch_size):
            batch = symbols[offset : offset + self.batch_size]
            aliases = {symbol: symbol.replace(".", "-") for symbol in batch}
            attempt_id = str(uuid4())
            parameters = dict(
                start=start.isoformat(),
                end=end.isoformat(),
                interval="1d",
                auto_adjust=False,
                actions=True,
                threads=self.threads,
                progress=False,
                group_by="ticker",
                timeout=self.timeout,
            )

            def capture(
                symbol: str,
                alias: str,
                payload: dict[str, Any],
                issues: list[QualityIssue],
                representation: str = "library_frame",
            ) -> None:
                receipt = ProviderReceipt(
                    attempt_id=attempt_id,
                    symbol_requested=symbol,
                    symbol_alias=alias,
                    requested_start=start,
                    requested_end=end,
                    received_at=datetime.now(ZoneInfo("America/New_York")).isoformat(),
                    library_version=version("yfinance"),
                    parameters=parameters,
                    payload=payload,
                    issues=issues,
                    representation=representation,
                )
                result.receipts.append(receipt)
                result.issues.extend(issues)
                if self.receipt_sink is not None:
                    self.receipt_sink(receipt)

            try:
                frame = downloader(
                    list(aliases.values()),
                    start=start.isoformat(),
                    end=end.isoformat(),
                    interval="1d",
                    auto_adjust=False,
                    actions=True,
                    threads=self.threads,
                    progress=False,
                    group_by="ticker",
                    timeout=self.timeout,
                )
            except Exception as exc:
                result.errors.update({symbol: str(exc) for symbol in batch})
                for symbol, alias in aliases.items():
                    capture(
                        symbol,
                        alias,
                        {
                            "raw_bytes_available": False,
                            "source_unavailable": "downloader raised before exposing a frame",
                        },
                        [QualityIssue(symbol=symbol, classification="transport_provider")],
                        "unavailable",
                    )
                continue
            for symbol, alias in aliases.items():
                captured = False
                try:
                    if frame is None or frame.empty:
                        raise ValueError("No daily bars returned")
                    data = frame
                    if isinstance(frame.columns, pd.MultiIndex):
                        levels = [
                            i
                            for i in range(frame.columns.nlevels)
                            if alias in frame.columns.get_level_values(i)
                        ]
                        if not levels:
                            raise ValueError("Symbol missing from download")
                        data = frame.xs(alias, axis=1, level=levels[0])
                    elif len(batch) != 1:
                        raise ValueError("Ambiguous multi-symbol download")
                    raw_rows = [
                        dict(
                            session_date=str(timestamp),
                            **{str(key): source_value(value) for key, value in row.items()},
                        )
                        for timestamp, row in data.iterrows()
                    ]
                    issues = []
                    seen_sessions: set[str] = set()
                    for raw in raw_rows:
                        if all(
                            raw.get(key) in {None, "nan", "NaN", "<NA>"}
                            for key in ("Open", "High", "Low", "Close")
                        ):
                            continue
                        day = str(raw["session_date"])[:10]
                        if day in seen_sessions:
                            issues.append(
                                QualityIssue(
                                    symbol=symbol,
                                    classification="duplicate_conflicting_session",
                                    session_date=date.fromisoformat(day),
                                    raw_row=raw,
                                )
                            )
                        seen_sessions.add(day)
                        for issue in classify_row(
                            raw,
                            calendar=self.calendar,
                            cutoff=datetime.now(ZoneInfo("America/New_York")),
                        ):
                            issues.append(
                                QualityIssue(
                                    symbol=symbol,
                                    session_date=date.fromisoformat(day),
                                    raw_row=raw,
                                    **issue,
                                )
                            )
                    capture(
                        symbol,
                        alias,
                        {
                            "raw_bytes_available": False,
                            "representation": "library_frame",
                            "rows": raw_rows,
                        },
                        issues,
                    )
                    captured = True
                    if issues:
                        raise ValueError("Source quality failure: " + issues[0].classification)
                    bars = []
                    for timestamp, row in data.iterrows():
                        session = pd.Timestamp(timestamp).date()
                        if not start <= session < end:
                            continue
                        if all(pd.isna(row.get(key)) for key in ["Open", "High", "Low", "Close"]):
                            continue

                        def optional(key: str, default: Any = None) -> Any:
                            value = row.get(key, default)
                            return default if pd.isna(value) else value

                        bars.append(
                            DailyBar(
                                session_date=session,
                                open=row["Open"],
                                high=row["High"],
                                low=row["Low"],
                                close=row["Close"],
                                volume=row["Volume"],
                                adjusted_close=optional("Adj Close"),
                                dividends=optional("Dividends", 0),
                                splits=optional("Stock Splits", 0),
                            )
                        )
                    if not bars:
                        raise ValueError("No valid daily bars returned")
                    result.bars[symbol] = sorted(bars, key=lambda bar: bar.session_date)
                    if not self.retain_successful_payloads:
                        receipt = result.receipts[-1]
                        receipt.payload = {
                            "raw_bytes_available": False,
                            "representation": "library_frame",
                            "payload_retained": False,
                            "absence_reason": "successful_payload_retention_disabled",
                            "source_frame_sha256": receipt.content_sha256,
                            "row_count": len(raw_rows),
                        }
                except Exception as exc:
                    result.errors[symbol] = str(exc)
                    if captured and not result.receipts[-1].issues:
                        validation_issue = QualityIssue(
                            symbol=symbol,
                            classification="invalid_numeric",
                            diagnostics={"validation": "strict_daily_bar_rejected"},
                        )
                        result.receipts[-1].issues.append(validation_issue)
                        result.issues.append(validation_issue)
                    if not captured:
                        classification = (
                            "empty_response" if frame is None or frame.empty else "symbol_mapping"
                        )
                        capture(
                            symbol,
                            alias,
                            {"raw_bytes_available": False, "source_unavailable": classification},
                            [QualityIssue(symbol=symbol, classification=classification)],
                            "unavailable",
                        )
        return result

    fetch_bars = fetch_daily_bars
