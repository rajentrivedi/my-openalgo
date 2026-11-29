"""Tests for reconstructing the scanner signal time from 1-minute bars."""

import pandas as pd
import pytest
from conftest import DB_PATH

from research.src.data_loader import load_session_bars
from research.src.signal_time import reconstruct_all, reconstruct_signal_time


@pytest.fixture
def flat_bars() -> pd.DataFrame:
    """Three bars with one price and constant cumulative volume."""
    idx = pd.date_range("2026-01-01 09:15", periods=3, freq="min", tz="Asia/Kolkata")
    return pd.DataFrame(
        {
            "open": [1, 1, 1],
            "high": [1, 1, 1],
            "low": [1, 1, 1],
            "close": [10.0, 10.0, 10.0],
            "volume": [100, 0, 0],
        },
        index=idx,
    )


def test_unique_match_at_0929(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    row = sample_signals.iloc[0]
    result = reconstruct_signal_time(row, sessions[(row.symbol, row.date)])
    assert result.status == "unique"
    assert result.matches == 1
    assert result.timestamp.strftime("%H:%M") == "09:29"


def test_ambiguous_signal_time_is_quarantined(flat_bars):
    row = pd.Series({"ltp": 10.0, "volume": 100.0})
    result = reconstruct_signal_time(row, flat_bars)
    assert result.status == "ambiguous"
    assert result.matches == 3
    assert result.timestamp is None


def test_no_match_is_quarantined(flat_bars):
    row = pd.Series({"ltp": 10.0, "volume": 999.0})
    result = reconstruct_signal_time(row, flat_bars)
    assert result.status == "no_match"
    assert result.matches == 0
    assert result.timestamp is None


def test_reconstruct_all_adds_columns_without_mutating_input(flat_bars):
    bars = flat_bars.copy()
    bars["close"] = [9.0, 10.0, 11.0]  # only the 09:16 bar matches price and volume
    df = pd.DataFrame(
        {
            "date": ["2026-01-01", "2026-01-01", pd.Timestamp("2026-01-01")],
            "symbol": ["AAA", "BBB", "AAA"],
            "ltp": [10.0, 10.0, 10.0],
            "volume": [100.0, 100.0, 100.0],
        }
    )
    original = df.copy(deep=True)
    sessions = {("AAA", "2026-01-01"): bars}

    result = reconstruct_all(df, sessions)

    pd.testing.assert_frame_equal(df, original)
    assert list(result.columns) == [*df.columns, "signal_time", "reconstruction_status"]
    assert result.loc[0, "reconstruction_status"] == "unique"
    assert result.loc[0, "signal_time"].strftime("%H:%M") == "09:16"
    assert result.loc[1, "reconstruction_status"] == "no_match"  # no session for BBB
    assert pd.isna(result.loc[1, "signal_time"])
    assert result.loc[2, "reconstruction_status"] == "unique"  # Timestamp date normalised
