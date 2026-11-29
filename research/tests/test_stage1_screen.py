"""Tests for the Stage 1 exploratory event screen."""

import numpy as np
import pandas as pd
import pytest
from conftest import DB_PATH

from research.src.data_loader import load_session_bars
from research.src.signal_time import UNIQUE, reconstruct_all
from research.src.stage1_screen import STAGE1_LABEL, bucket_screen, screen_events

IST = "Asia/Kolkata"
DATE = "2026-01-01"


def _session(highs, lows, closes, start="09:15") -> pd.DataFrame:
    """Build a 1m session from parallel high/low/close lists, labelled by close time."""
    index = pd.date_range(f"{DATE} {start}", periods=len(highs), freq="min", tz=IST)
    return pd.DataFrame(
        {
            "open": closes,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [100] * len(highs),
        },
        index=index,
    )


def _signals(**overrides) -> pd.DataFrame:
    """One accepted signal at 09:29 IST with the scanner columns the screen needs."""
    row = {
        "date": [DATE],
        "symbol": ["AAA"],
        "ltp": [100.0],
        "chg_pct": [2.1],
        "vol_ratio": [2.0],
        "rsi14_15m": [55.0],
        "signal_time": [pd.Timestamp(f"{DATE} 09:29", tz=IST)],
        "reconstruction_status": [UNIQUE],
    }
    row.update(overrides)
    return pd.DataFrame(row)


def test_screen_uses_only_post_signal_bars(sample_signals, tmp_path):
    sigs = reconstruct_all(
        sample_signals.head(1), load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    )
    out = screen_events(sigs, load_session_bars(sample_signals.head(1), DB_PATH, tmp_path))
    row = out.iloc[0]
    assert row.forward_return_pct > -100
    assert row.minutes_to_mfe >= 0


def test_bucket_screen_has_required_dimensions():
    df = pd.DataFrame(
        {
            "chg_pct": [2.1, 2.7],
            "vol_ratio": [2.0, 4.0],
            "rsi14_15m": [55, 75],
            "mfe_pct": [1.0, 2.0],
            "mae_pct": [-0.5, -1.0],
            "forward_return_pct": [0.5, 1.0],
        }
    )
    out = bucket_screen(df)
    assert {"chg_pct_bucket", "vol_ratio_bucket", "rsi_bucket"} <= set(out.columns)


def test_forward_metrics_ignore_pre_signal_and_signal_bars():
    """Extreme prices at 09:15-09:29 (including the 09:29 signal bar) must not leak."""
    highs = [10_000.0] * 15 + [102.0] * 7
    lows = [1.0] * 15 + [98.0] * 7
    closes = [100.0] * 15 + [101.0] * 6 + [101.5]
    bars = _session(highs, lows, closes)
    signals = _signals()

    out = screen_events(signals, {("AAA", DATE): bars})
    row = out.iloc[0]

    assert row.signal_id == f"{DATE}|AAA"
    assert row.post_signal_bars == 7
    assert row.mfe_pct == pytest.approx(2.0)
    assert row.mae_pct == pytest.approx(-2.0)
    assert row.forward_return_pct == pytest.approx(1.5)
    assert row.minutes_to_mfe == pytest.approx(1.0)
    assert row.minutes_to_mae == pytest.approx(1.0)
    assert bool(row.continues_above_signal_price) is True


def test_two_accepted_signals_share_one_session():
    """k=2 accepted rows in one (symbol,date) each get their own forward metrics."""
    bars = _session([102.0] * 22, [98.0] * 22, [101.0] * 22)
    signals = pd.concat([_signals(ltp=100.0), _signals(ltp=101.0)], ignore_index=True)

    out = screen_events(signals, {("AAA", DATE): bars})

    assert len(out) == 2
    assert out.iloc[0].forward_return_pct == pytest.approx(1.0)
    assert out.iloc[1].forward_return_pct == pytest.approx(0.0)
    assert bool(out.iloc[0].continues_above_signal_price) is True
    assert bool(out.iloc[1].continues_above_signal_price) is False


def test_handles_microsecond_resolution_bars():
    """DuckDB/parquet sessions are datetime64[us], not the default [ns]."""
    bars = _session([102.0] * 22, [98.0] * 22, [101.0] * 22)
    bars.index = bars.index.as_unit("us")

    out = screen_events(_signals(), {("AAA", DATE): bars})

    assert out.iloc[0].post_signal_bars == 7
    assert out.iloc[0].mfe_pct == pytest.approx(2.0)
    assert out.iloc[0].minutes_to_mfe == pytest.approx(1.0)


def test_screens_only_accepted_signals_without_mutating_input():
    signals = pd.concat(
        [_signals(), _signals(reconstruction_status="ambiguous"), _signals(signal_time=pd.NaT)],
        ignore_index=True,
    )
    original = signals.copy(deep=True)
    bars = _session([102.0] * 22, [98.0] * 22, [101.0] * 22)

    out = screen_events(signals, {("AAA", DATE): bars})

    pd.testing.assert_frame_equal(signals, original)
    assert len(out) == 1
    assert out.iloc[0].reconstruction_status == UNIQUE


def test_short_and_missing_sessions_are_recorded_not_fabricated():
    short = _session([101.0, 102.0], [99.0, 98.0], [101.0, 102.0], start="09:30")
    signals = pd.concat([_signals(), _signals(symbol="BBB")], ignore_index=True)

    out = screen_events(signals, {("AAA", DATE): short})

    first, missing = out.iloc[0], out.iloc[1]
    assert first.post_signal_bars == 2
    assert first.mfe_pct == pytest.approx(2.0)
    assert first.mae_pct == pytest.approx(-2.0)
    assert first.forward_return_pct == pytest.approx(2.0)
    assert missing.post_signal_bars == 0
    assert np.isnan(missing.forward_return_pct)
    assert np.isnan(missing.mfe_pct)
    assert np.isnan(missing.minutes_to_mae)
    assert bool(missing.continues_above_signal_price) is False


def test_bucket_screen_uses_config_edges_and_carries_stage1_label():
    df = pd.DataFrame(
        {
            "signal_id": [f"{DATE}|A", f"{DATE}|B", f"{DATE}|C", f"{DATE}|D"],
            "chg_pct": [2.1, 2.5, 2.7, 2.4],
            "vol_ratio": [1.4, 2.0, 5.5, 2.5],
            "rsi14_15m": [49.0, 55.0, 80.0, 65.0],
            "mfe_pct": [1.0, 2.0, 3.0, 1.5],
            "mae_pct": [-0.5, -1.0, -1.5, -0.7],
            "forward_return_pct": [0.5, 1.0, 1.5, 0.7],
            "continues_above_signal_price": [True, False, True, True],
            "signal_time": [pd.Timestamp(f"{DATE} 09:29", tz=IST)] * 4,
        }
    )

    out = bucket_screen(df)

    assert STAGE1_LABEL == "STAGE 1 — EXPLORATORY, NOT EXPECTANCY"
    assert (out["stage_label"] == STAGE1_LABEL).all()
    assert set(out["entry_hour"]) == {9}
    assert set(out["chg_pct_bucket"]) == {"2.0-2.5", "2.5-3.0"}
    buckets = set(out["vol_ratio_bucket"]) | set(out["rsi_bucket"])
    assert {"<1.5", "2-2.5", ">=5", "<50", "55-60", ">=75"} <= buckets
    assert out["n_events"].sum() == 4
    assert out["continuation_rate"].notna().all()
    assert out.attrs["stage1_label"] == STAGE1_LABEL
