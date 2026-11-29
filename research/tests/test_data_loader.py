"""Tests for the scanner-signal loader and the cached 1-minute session loader."""

import duckdb
import pandas as pd
from conftest import DB_PATH, SCANNER_CSV

from research.src.data_loader import load_scanner_signals, load_session_bars


def test_load_scanner_signals_adds_id_without_mutating_values(sample_signals):
    df = load_scanner_signals(SCANNER_CSV)
    assert len(df) == 2530
    assert df.iloc[0]["signal_id"] == "2024-11-29|KFINTECH"
    assert df.iloc[0]["ltp"] == sample_signals.iloc[0]["ltp"]


def test_session_bars_have_ist_index_and_expected_columns(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    key = ("KFINTECH", "2024-11-29")
    bars = sessions[key]
    assert str(bars.index.tz) == "Asia/Kolkata"
    assert list(bars.columns) == ["open", "high", "low", "close", "volume"]
    assert (bars.index.strftime("%H:%M") == "09:15").sum() == 1
    assert (tmp_path / "bars_1m_KFINTECH_2024.parquet").exists()


def test_prior_session_volume_lookup_includes_non_signal_trading_days(tmp_path):
    """The lookup reads cached symbol-years, so a prior non-signal day is visible."""
    from research.src.data_loader import prior_session_volume_lookup

    index = pd.to_datetime(
        [
            "2026-01-02 09:15",
            "2026-01-02 09:29",
            "2026-01-02 10:00",
            "2026-01-03 09:15",
            "2026-01-03 09:29",
        ]
    ).tz_localize("Asia/Kolkata")
    frame = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": [10, 20, 100, 5, 7]},
        index=index,
    )
    frame.to_parquet(tmp_path / "bars_1m_X_2026.parquet")
    signals = pd.DataFrame({"symbol": ["X"], "date": ["2026-01-03"]})

    lookup = prior_session_volume_lookup(signals, DB_PATH, tmp_path)

    assert set(lookup["X"]) == {"2026-01-02", "2026-01-03"}
    assert lookup["X"]["2026-01-02"] == (30.0, 130.0)
    assert lookup["X"]["2026-01-03"] == (12.0, 12.0)


def test_partial_source_session_is_returned_unchanged_without_padding(tmp_path):
    """A source session with missing minutes must not be padded to 375 bars."""
    signals = pd.DataFrame({"symbol": ["FORCEMOT"], "date": ["2025-01-21"]})
    bars = load_session_bars(signals, DB_PATH, tmp_path)[("FORCEMOT", "2025-01-21")]

    connection = duckdb.connect(str(DB_PATH), read_only=True)
    try:
        connection.execute("SET timezone = 'Asia/Kolkata'")
        source = connection.execute(
            """
            SELECT open, high, low, close, volume
            FROM market_data
            WHERE symbol = 'FORCEMOT'
              AND interval = '1m'
              AND exchange = 'NSE'
              AND to_timestamp(timestamp)::date = DATE '2025-01-21'
            ORDER BY timestamp
            """,
        ).fetchdf()
    finally:
        connection.close()

    assert len(source) == 327
    assert len(bars) == 327
    assert bars.index.is_unique
    pd.testing.assert_frame_equal(bars.reset_index(drop=True), source)

    grid = pd.date_range("2025-01-21 09:15", "2025-01-21 15:29", freq="1min", tz="Asia/Kolkata")
    assert len(grid) == 375
    assert len(grid.difference(bars.index)) == 48
