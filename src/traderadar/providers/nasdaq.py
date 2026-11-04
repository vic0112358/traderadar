"""Nasdaq Trader's public, complete symbol-directory snapshots.

Field definitions: https://www.nasdaqtrader.com/trader.aspx?id=symboldirdefs
Reject incomplete snapshots before any listing reconciliation can run.
"""

import csv
import io
import re
from typing import Any

from traderadar.errors import TradeRadarError
from traderadar.providers.contracts import Listing


class ProviderError(TradeRadarError):
    """Provider transport or data integrity failure."""


EXCHANGES = {"A": "NYSE American", "N": "NYSE", "P": "NYSE Arca", "Z": "Cboe", "V": "IEX"}


def parse_directory(text: str, *, nasdaq: bool) -> list[Listing]:
    lines = text.strip().splitlines()
    if len(lines) < 3 or not lines[-1].startswith("File Creation Time:"):
        raise ProviderError("Incomplete Nasdaq directory: missing creation-time footer")
    symbol_key = "Symbol" if nasdaq else "ACT Symbol"
    required = {symbol_key, "Security Name", "Test Issue", "ETF"}
    if not nasdaq:
        required.add("Exchange")
    reader = csv.DictReader(io.StringIO("\n".join(lines[:-1])), delimiter="|")
    if not required.issubset(reader.fieldnames or []):
        raise ProviderError("Unexpected Nasdaq directory header")
    result = []
    for row in reader:
        if None in row or any(row.get(key) is None for key in required):
            raise ProviderError("Malformed Nasdaq directory row")
        if row["Test Issue"] not in {"Y", "N"} or row["ETF"] not in {"Y", "N"}:
            raise ProviderError("Unknown Nasdaq test/ETF classification")
        if row["Test Issue"] == "Y":
            continue
        name = row["Security Name"]
        is_etf = row["ETF"] == "Y"
        # Warrants and packaged units often mention the underlying common stock.
        # Exclude those instruments before matching supported equity descriptions.
        if not is_etf and re.search(
            r"\bwarrants?\b|\bunits?\s*,?\s*each\s+consisting\b", name, re.IGNORECASE
        ):
            continue
        # Keep every other non-ETF listing; drop preferred/preference shares,
        # notes, debentures and rights, which are not common equity.
        # "Preferred" in an issuer name (e.g. Preferred Bank - Common Stock) is
        # tolerated when the name explicitly says common stock/shares.
        if not is_etf and re.search(r"\b(notes?|debentures?|rights?)\b", name, re.IGNORECASE):
            continue
        if (
            not is_etf
            and re.search(r"\b(preferred|preference)\b", name, re.IGNORECASE)
            and not re.search(r"\bcommon (stock|shares)\b", name, re.IGNORECASE)
        ):
            continue
        symbol = row[symbol_key].strip()
        code = row.get("Exchange", "").strip()
        # Preserve new source codes explicitly rather than guessing a venue or
        # rejecting an otherwise complete directory when Nasdaq adds a market.
        exchange = "NASDAQ" if nasdaq else EXCHANGES.get(code, f"NASDAQ_DIRECTORY:{code}")
        if not nasdaq and not re.fullmatch(r"[A-Z]", code):
            raise ProviderError("Invalid directory exchange code")
        if not symbol or not exchange:
            raise ProviderError("Unknown exchange or empty directory symbol")
        leveraged = True if re.search(r"\b(leveraged|[234]x)\b", name, re.I) else None
        inverse = (
            True
            if re.search(r"\binverse\b", name, re.I)
            or (leveraged and re.search(r"\bbear\b", name, re.I))
            else None
        )
        result.append(
            Listing(
                symbol=symbol,
                name=name,
                exchange=exchange,
                asset_type="etf" if is_etf else "stock",
                leveraged=leveraged if is_etf else False,
                inverse=inverse if is_etf else False,
                provider_id=None,
            )
        )
    if not result:
        raise ProviderError("Directory contains no supported securities")
    return result


class NasdaqTraderProvider:
    def __init__(self, *, client: Any = None, timeout: float = 30) -> None:
        self.client = client
        self.timeout = timeout

    def fetch_listings(self) -> list[Listing]:
        import httpx

        client = self.client or httpx.Client(timeout=self.timeout, follow_redirects=True)
        try:
            records = []
            for filename, nasdaq in [("nasdaqlisted.txt", True), ("otherlisted.txt", False)]:
                response = client.get(f"https://www.nasdaqtrader.com/dynamic/SymDir/{filename}")
                response.raise_for_status()
                records.extend(parse_directory(response.text, nasdaq=nasdaq))
            unique: dict[str, Listing] = {}
            for record in records:
                if record.symbol in unique and unique[record.symbol] != record:
                    raise ProviderError(f"Conflicting directory symbol: {record.symbol}")
                unique[record.symbol] = record
            return sorted(unique.values(), key=lambda item: item.symbol)
        except httpx.HTTPError as exc:
            raise ProviderError(f"Nasdaq directory request failed: {exc}") from exc
        finally:
            if self.client is None:
                client.close()

    fetch_securities = fetch_listings
