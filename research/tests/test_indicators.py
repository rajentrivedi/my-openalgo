"""Tests for intraday indicators and close-labelled bar resampling."""

import pandas as pd
import pytest
from conftest import DB_PATH

from research.src.data_loader import load_session_bars
from research.src.indicators import (
    add_atr,
    add_ema,
    add_rsi,
    add_vwap,
    opening_range,
    resample_bars,
)


@pytest.fixture
def tiny_bars() -> pd.DataFrame:
    """Six synthetic 1m bars; high/low are exactly close +/- 1."""
    idx = pd.date_range("2024-11-29 09:15", periods=6, freq="min", tz="Asia/Kolkata")
    return pd.DataFrame(
        {
            "open": [10, 11, 12, 13, 14, 15],
            "high": [11, 12, 13, 14, 15, 16],
            "low": [9, 10, 11, 12, 13, 14],
            "close": [10, 11, 12, 13, 14, 15],
            "volume": [100, 200, 300, 400, 500, 600],
        },
        index=idx,
    )


def test_vwap_anchored_at_open(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    bars = add_vwap(sessions[("KFINTECH", "2024-11-29")])
    assert bars.vwap.iloc[0] == pytest.approx(
        (bars.high.iloc[0] + bars.low.iloc[0] + bars.close.iloc[0]) / 3
    )


def test_15m_resample_closes_at_0929(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    r15 = resample_bars(sessions[("KFINTECH", "2024-11-29")], 15)
    assert r15.index[0].strftime("%H:%M") == "09:29"


def test_first_15m_bar_covers_the_0929_signal_bar(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    bars = sessions[("KFINTECH", "2024-11-29")]
    r15 = resample_bars(bars, 15)
    assert r15["volume"].iloc[0] == pytest.approx(bars["volume"].iloc[:15].sum())
    assert r15["volume"].iloc[0] == pytest.approx(sample_signals.iloc[0]["volume"])


def test_opening_range_matches_first_15_bars(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    b = sessions[("KFINTECH", "2024-11-29")]
    assert opening_range(b, 15) == (b.high.iloc[:15].max(), b.low.iloc[:15].min())


def test_vwap_is_cumulative_and_handles_zero_volume(tiny_bars):
    result = add_vwap(tiny_bars)
    assert "vwap" not in tiny_bars.columns
    assert result["vwap"].iloc[0] == pytest.approx(10.0)
    # Second bar's typical price is 11; cumulative weighted average.
    assert result["vwap"].iloc[1] == pytest.approx((10 * 100 + 11 * 200) / 300)

    zero_volume = tiny_bars.copy()
    zero_volume.iloc[1, zero_volume.columns.get_loc("volume")] = 0
    assert add_vwap(zero_volume)["vwap"].iloc[1] == pytest.approx(10.0)


def test_5m_resample_aggregates_ohlcv_by_close_label(tiny_bars):
    result = resample_bars(tiny_bars, 5)
    assert list(result.columns) == ["open", "high", "low", "close", "volume"]
    assert result.index[0].strftime("%H:%M") == "09:19"
    assert result.iloc[0].to_dict() == {
        "open": 10,
        "high": 15,
        "low": 9,
        "close": 14,
        "volume": 1500,
    }
    assert result.index[1].strftime("%H:%M") == "09:24"
    assert result.iloc[1]["close"] == 15


def test_resample_does_not_fabricate_empty_bins():
    idx = pd.date_range("2024-11-29 09:15", periods=11, freq="min", tz="Asia/Kolkata")
    bars = pd.DataFrame(
        {
            "open": range(10, 21),
            "high": range(11, 22),
            "low": range(9, 20),
            "close": range(10, 21),
            "volume": [100] * 11,
        },
        index=idx,
    )
    missing = [f"09:{minute:02d}" for minute in range(20, 25)]
    bars = bars[~bars.index.strftime("%H:%M").isin(missing)]
    result = resample_bars(bars, 5)
    assert result["close"].notna().all()
    assert len(result) == 2
    assert result.index.strftime("%H:%M").tolist() == ["09:19", "09:29"]


def test_add_ema_uses_recursive_ewm(tiny_bars):
    result = add_ema(tiny_bars, [2, 3])
    assert "ema2" not in tiny_bars.columns
    assert {"ema2", "ema3"} <= set(result.columns)
    # span=2 means alpha = 2/(2+1), not 1/2.
    assert result["ema2"].iloc[0] == pytest.approx(10.0)
    assert result["ema2"].iloc[1] == pytest.approx(10 + (11 - 10) * 2 / 3)
    assert result["ema2"].iloc[2] == pytest.approx(
        10 + (11 - 10) * 2 / 3 + (12 - (10 + (11 - 10) * 2 / 3)) * 2 / 3
    )


def test_add_rsi_wilder_with_zero_loss_and_zero_gain(tiny_bars):
    result = add_rsi(tiny_bars, 3)
    assert "rsi3" not in tiny_bars.columns
    # The first close has no delta, so period=3 needs four bars to warm up.
    assert result["rsi3"].iloc[:3].isna().all()
    assert result["rsi3"].iloc[3:].eq(100.0).all()

    falling = tiny_bars.copy()
    falling["close"] = [15, 14, 13, 12, 11, 10]
    assert add_rsi(falling, 3)["rsi3"].iloc[3:].eq(0.0).all()

    mixed = tiny_bars.copy()
    mixed["close"] = [10, 11, 12, 11, 12, 11]
    # At 09:18: avg gain 2/3, avg loss 1/3 -> RSI = 100 - 100/(1+2) = 66.67.
    assert add_rsi(mixed, 3)["rsi3"].iloc[3] == pytest.approx(200 / 3)


def test_add_atr_uses_wilder_true_range(tiny_bars):
    result = add_atr(tiny_bars, 3)
    assert "atr3" not in tiny_bars.columns
    assert result["atr3"].iloc[:2].isna().all()
    assert result["atr3"].iloc[2:].eq(2.0).all()
