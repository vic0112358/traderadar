"""Latest-session ticker union from Robinhood screen exports."""

import csv
from pathlib import Path


def latest_screen_tickers(path: Path) -> list[str]:
    """Return the sorted union of tickers across all screens on the latest date."""
    with path.open(newline="", encoding="utf-8") as handle:
        rows = list(csv.DictReader(handle, delimiter="\t"))
    if not rows:
        raise ValueError(f"No screen rows in {path}")
    latest = max(row["date"] for row in rows)
    tickers = {
        ticker.strip().upper()
        for row in rows
        if row["date"] == latest
        for ticker in (row.get("tickers") or "").split(",")
        if ticker.strip()
    }
    return sorted(tickers)
