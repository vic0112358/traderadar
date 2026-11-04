from datetime import date
from unittest.mock import Mock

import pandas as pd
import pytest
from pydantic import ValidationError

from traderadar.providers import DailyBar, ProviderError, YFinanceProvider
from traderadar.providers.nasdaq import NasdaqTraderProvider, parse_directory

HEADER = (
    "Symbol|Security Name|Market Category|Test Issue|Financial Status|Round Lot Size|ETF|NextShares"
)
ROWS = [
    "ABC|ABC Common Stock|Q|N|N|100|N|N",
    "TEST|Test Common Stock|Q|Y|N|100|N|N",
    "ABCW|ABC Warrants|Q|N|N|100|N|N",
    "ETF|Some Fund ETF|Q|N|N|100|Y|N",
]
SOURCE = "\n".join([HEADER, *ROWS, "File Creation Time: 1010202617:03|||||||"])


def test_directory_filters_and_unknown_etf_flags():
    listings = parse_directory(SOURCE, nasdaq=True)
    assert [item.symbol for item in listings] == ["ABC", "ETF"]
    assert listings[1].leveraged is None
    assert listings[1].inverse is None
    assert listings[0].leveraged is False


@pytest.mark.parametrize("source", [SOURCE.rsplit("\n", 1)[0], "bad\nrow\nFile Creation Time: x"])
def test_incomplete_directory_is_rejected(source):
    with pytest.raises(ProviderError):
        parse_directory(source, nasdaq=True)


def test_both_sources_required():
    client = Mock()
    client.get.side_effect = [Mock(text=SOURCE), Mock(text="broken")]
    with pytest.raises(ProviderError):
        NasdaqTraderProvider(client=client).fetch_listings()
    assert client.get.call_count == 2


@pytest.mark.parametrize(
    "changes", [{"high": 9}, {"low": 12}, {"close": float("nan")}, {"volume": -1}, {"volume": 1.5}]
)
def test_bar_validation(changes):
    values = dict(session_date=date(2026, 10, 9), open=10, high=12, low=9, close=11, volume=10)
    with pytest.raises(ValidationError):
        DailyBar(**(values | changes))


@pytest.mark.parametrize("ticker_first", [True, False])
def test_yahoo_multiindex_partial_failure(tmp_path, ticker_first):
    columns = pd.MultiIndex.from_product(
        [["ABC", "BAD"], ["Open", "High", "Low", "Close", "Volume", "Adj Close"]]
    )
    frame = pd.DataFrame(
        [[10, 12, 9, 11, 50, 10.5] + [float("nan")] * 6],
        index=pd.to_datetime(["2026-10-09"]),
        columns=columns,
    )
    if not ticker_first:
        frame.columns = frame.columns.swaplevel()
    download = Mock(return_value=frame)
    result = YFinanceProvider(cache_dir=tmp_path, downloader=download).fetch_daily_bars(
        ["ABC", "BAD"], date(2026, 10, 1), date(2026, 10, 10)
    )
    assert result.bars["ABC"][0].adjusted_close == 10.5
    assert "BAD" in result.errors
    assert download.call_args.kwargs["auto_adjust"] is False
    assert download.call_args.kwargs["actions"] is True
    assert download.call_args.kwargs["end"] == "2026-10-10"


def test_invalid_symbol_is_atomic_and_other_symbol_survives(tmp_path):
    columns = pd.MultiIndex.from_product(
        [["ABC", "BAD"], ["Open", "High", "Low", "Close", "Volume"]]
    )
    frame = pd.DataFrame(
        [[10, 12, 9, 11, 50, 10, 8, 9, 11, 50]],
        index=pd.to_datetime(["2026-10-09"]),
        columns=columns,
    )
    result = YFinanceProvider(cache_dir=tmp_path, downloader=Mock(return_value=frame)).fetch_bars(
        ["ABC", "BAD"], date(2026, 10, 1), date(2026, 10, 10)
    )
    assert set(result.bars) == {"ABC"}
    assert set(result.errors) == {"BAD"}


def test_directory_symbols_are_not_stable_provider_ids():
    assert all(item.provider_id is None for item in parse_directory(SOURCE, nasdaq=True))


def test_american_depositary_equity_is_supported():
    source = SOURCE.replace("ABC Common Stock", "ABC American Depositary Shares")
    assert parse_directory(source, nasdaq=True)[0].symbol == "ABC"


@pytest.mark.parametrize("name", ["Short Duration Bond ETF", "Ultra Short-Term Bond ETF"])
def test_bond_duration_words_do_not_confirm_direction_or_leverage(name):
    source = SOURCE.replace("Some Fund ETF", name)
    listing = parse_directory(source, nasdaq=True)[1]
    assert listing.leveraged is None
    assert listing.inverse is None


@pytest.mark.parametrize(
    ("name", "leveraged", "inverse"),
    [
        ("Daily 3x Bull ETF", True, None),
        ("Daily 2x Bear ETF", True, True),
        ("Explicit Inverse ETF", None, True),
    ],
)
def test_explicit_direction_and_leverage_markers(name, leveraged, inverse):
    source = SOURCE.replace("Some Fund ETF", name)
    listing = parse_directory(source, nasdaq=True)[1]
    assert listing.leveraged is leveraged
    assert listing.inverse is inverse


def test_new_directory_exchange_code_preserved_without_guessing() -> None:
    text = (
        "ACT Symbol|Security Name|Exchange|Test Issue|ETF\n"
        "DDS|Dillards Common Stock|F|N|N\n"
        "File Creation Time: 1010202612:00||||\n"
    )
    record = parse_directory(text, nasdaq=False)[0]
    assert record.exchange == "NASDAQ_DIRECTORY:F"
    assert record.symbol == "DDS"
