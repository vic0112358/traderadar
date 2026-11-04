"""Lazy Yahoo adapter; all Yahoo-owned caches are configured before Ticker use."""

from pathlib import Path
from typing import Any, Protocol


class LongDatedProvider(Protocol):
    def expirations(self, symbol: str) -> list[str]: ...
    def calls(self, symbol: str, expiry: str) -> list[dict[str, Any]]: ...


class YahooLongDatedProvider:
    def __init__(self, cache_dir: Path):
        resolved = Path(cache_dir).expanduser().resolve()
        if not resolved.is_relative_to(Path.cwd().resolve()) or "Library" in resolved.parts:
            raise ValueError("Yahoo cache must stay in a project-local directory")
        self.cache_dir = resolved
        self._current_symbol: str | None = None
        self._current_ticker: Any = None

    def _ticker(self, symbol: str) -> Any:
        normalized = symbol.replace(".", "-")
        if self._current_symbol == normalized and self._current_ticker is not None:
            return self._current_ticker
        import yfinance as yf  # type: ignore[import-untyped]

        self.cache_dir.mkdir(parents=True, exist_ok=True)
        yf.set_tz_cache_location(str(self.cache_dir))
        ticker = yf.Ticker(normalized)
        self._current_symbol = normalized
        self._current_ticker = ticker
        return ticker

    def expirations(self, symbol: str) -> list[str]:
        # A requested inventory refresh must bypass yfinance's in-memory expiry cache.
        self._current_symbol = None
        self._current_ticker = None
        return list(self._ticker(symbol).options)

    def calls(self, symbol: str, expiry: str) -> list[dict[str, Any]]:
        return list(self._ticker(symbol).option_chain(expiry).calls.to_dict("records"))
