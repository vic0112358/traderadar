"""Yahoo split-adjusted, dividend-unadjusted OHLC; retries belong to the ingestion service.

Download semantics: https://github.com/ranaroussi/yfinance/blob/main/yfinance/multi.py
"""

from datetime import date
from pathlib import Path
from typing import Any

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
    ) -> None:
        if batch_size < 1 or not 1 <= threads <= 32:
            raise ValueError("batch_size must be positive and threads between 1 and 32")
        self.cache_dir = Path(cache_dir)
        self.batch_size, self.threads, self.timeout = batch_size, threads, timeout
        self.downloader = downloader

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
                continue
            for symbol, alias in aliases.items():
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
                except Exception as exc:
                    result.errors[symbol] = str(exc)
        return result

    fetch_bars = fetch_daily_bars
