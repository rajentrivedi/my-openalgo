"""Tests for the scanner-signal loader and the cached 1-minute session loader."""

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
