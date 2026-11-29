"""Tests for deterministic long/short intraday entry rules."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest
from conftest import DB_PATH

from research.src.data_loader import load_session_bars
from research.src.entries import ENTRY_RULES, Entry, generate_entry
from research.src.indicators import resample_bars

IST = "Asia/Kolkata"

RULE_KEYS = {
    "name",
    "direction",
    "timeframe_minutes",
    "trigger",
    "vwap_required",
    "volume_multiple",
    "latest_entry_time",
    "max_distance_from_vwap_pct",
    "max_distance_from_breakout_pct",
}

PRESET_KEYS = {
    "momentum_continuation",
    "orb_5",
    "orb_15",
    "orb_30",
    "orb_45",
    "orb_60",
    "vwap_pullback",
    "ema_pullback_5m_9",
    "ema_pullback_5m_10",
    "ema_pullback_5m_15",
    "ema_pullback_5m_20",
    "ema_pullback_15m_9",
    "ema_pullback_15m_10",
    "ema_pullback_15m_15",
    "ema_pullback_15m_20",
    "failed_breakout_long",
    "failed_breakout_short",
    "reversal_below_vwap",
}


# --- brief-mandated review-focus tests -------------------------------------


def test_short_stop_target_geometry(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    sig = sample_signals.iloc[0]
    entry = generate_entry(
        sig, sessions[(sig.symbol, sig.date)], ENTRY_RULES["failed_breakout_short"]
    )
    if entry is not None:
        assert entry.direction == "short"
        assert entry.stop > entry.price
        assert entry.target < entry.price


def test_entry_never_uses_pre_signal_bar(sample_signals, tmp_path):
    sessions = load_session_bars(sample_signals.head(1), DB_PATH, tmp_path)
    sig = sample_signals.iloc[0]
    entry = generate_entry(sig, sessions[(sig.symbol, sig.date)], ENTRY_RULES["orb_15"])
    if entry is not None:
        assert entry.timestamp.strftime("%H:%M") >= "09:30"


# --- synthetic helpers ------------------------------------------------------


def _frame(closes: list[float], volume: float = 1000.0) -> pd.DataFrame:
    """Build 1m bars whose open is the prior close and whose high/low bracket it."""
    opens = [closes[0], *closes[:-1]]
    highs = [max(o, c) + 0.5 for o, c in zip(opens, closes, strict=True)]
    lows = [min(o, c) - 0.5 for o, c in zip(opens, closes, strict=True)]
    index = pd.date_range("2024-11-29 09:15", periods=len(closes), freq="min", tz=IST)
    return pd.DataFrame(
        {
            "open": opens,
            "high": highs,
            "low": lows,
            "close": closes,
            "volume": [volume] * len(closes),
        },
        index=index,
    )


def _frame_with_gap(closes: list[float], gap_index: int, gap_open: float) -> pd.DataFrame:
    """Build bars whose next-bucket open gaps far from the trigger-bar close."""
    frame = _frame(closes)
    columns = frame.columns
    close = frame.iloc[gap_index]["close"]
    frame.iloc[gap_index, columns.get_loc("open")] = gap_open
    frame.iloc[gap_index, columns.get_loc("high")] = max(gap_open, close) + 0.5
    frame.iloc[gap_index, columns.get_loc("low")] = min(gap_open, close) - 0.5
    return frame


def _rise() -> list[float]:
    return np.linspace(100, 190, 90).round(2).tolist()


def _dip() -> list[float]:
    parts = [
        np.linspace(100, 114, 15),
        np.linspace(113, 85, 15),
        np.linspace(87, 110, 15),
        np.linspace(112, 130, 30),
    ]
    return np.concatenate(parts).round(2).tolist()


def _spike() -> list[float]:
    parts = [
        np.linspace(100, 114, 15),
        np.linspace(116, 130, 15),
        np.linspace(128, 86, 15),
        np.linspace(84, 70, 30),
    ]
    return np.concatenate(parts).round(2).tolist()


def _signal(bars: pd.DataFrame, symbol: str = "X") -> pd.Series:
    return pd.Series(
        {
            "date": "2024-11-29",
            "symbol": symbol,
            "ltp": float(bars["close"].iloc[-1]),
            "volume": float(bars["volume"].sum()),
            "signal_id": f"2024-11-29|{symbol}",
        }
    )


def _entry(preset: str, closes: list[float], **overrides):
    frame = _frame(closes)
    rule = dict(ENTRY_RULES[preset], **overrides)
    return generate_entry(_signal(frame), frame, rule), frame, rule


# --- interface contract -----------------------------------------------------


def test_entry_rule_presets_have_exact_keys():
    assert set(ENTRY_RULES) == PRESET_KEYS
    assert all(set(rule) == RULE_KEYS for rule in ENTRY_RULES.values())


def test_entry_is_frozen_dataclass_with_exact_fields():
    entry = Entry(
        "id",
        "X",
        "2024-11-29",
        "long",
        "r",
        pd.Timestamp("2024-11-29 09:30", tz=IST),
        100.0,
        99.0,
        102.0,
    )
    with pytest.raises(FrozenInstanceError):
        entry.price = 101.0
    assert set(entry.__dataclass_fields__) == {
        "signal_id",
        "symbol",
        "date",
        "direction",
        "rule",
        "timestamp",
        "price",
        "stop",
        "target",
    }


# --- fill discipline --------------------------------------------------------


def test_entry_fills_at_next_bar_open_not_candle_extreme():
    entry, frame, rule = _entry("orb_15", _rise())
    assert entry is not None
    fifteen = resample_bars(frame, rule["timeframe_minutes"])
    fill_label = entry.timestamp + pd.Timedelta(minutes=rule["timeframe_minutes"] - 1)
    next_index = fifteen.index.get_loc(fill_label)
    next_bar = fifteen.iloc[next_index]
    assert fifteen.iloc[next_index - 1]["close"] > fifteen["close"].iloc[0]
    assert entry.price == pytest.approx(next_bar["open"])
    assert entry.price != pytest.approx(next_bar["high"])
    assert entry.price != pytest.approx(next_bar["low"])
    assert entry.timestamp.strftime("%H:%M") >= "09:30"


def test_latest_entry_time_blocks_late_fill():
    entry, _, _ = _entry("orb_15", _rise(), latest_entry_time="09:44")
    assert entry is None


def test_max_distance_from_vwap_pct_blocks_far_entry():
    entry, _, _ = _entry("momentum_continuation", _rise(), max_distance_from_vwap_pct=0.01)
    assert entry is None


def test_max_distance_from_breakout_pct_blocks_far_entry():
    entry, _, _ = _entry("orb_15", _rise(), max_distance_from_breakout_pct=0.01)
    assert entry is None


def test_5m_trigger_never_uses_pre_signal_bar():
    # The 09:24 5m bar closes above ORB_5; the 09:29 bar and later do not.
    # Only a pre-signal bar would fire, so no entry is allowed.
    closes = [100.0, 101.0, 102.0, 103.0, 104.0] + [106.0] * 5 + [104.0] * 80
    entry, _, _ = _entry("orb_5", closes)
    assert entry is None


# --- trigger-side gates must not depend on the fill bar ----------------------


def test_vwap_distance_filter_uses_trigger_close_not_fill_open():
    # The trigger close (100.29) is within 0.5% of trigger-bar VWAP (~100.15),
    # but the fill open gaps to 200. Firing must be decided by the trigger bar.
    closes = [100.0 + 0.01 * i for i in range(90)]
    frame = _frame_with_gap(closes, gap_index=30, gap_open=200.0)
    rule = dict(ENTRY_RULES["momentum_continuation"], max_distance_from_vwap_pct=0.5)
    entry = generate_entry(_signal(frame), frame, rule)
    assert entry is not None
    assert entry.price == pytest.approx(200.0)


def test_breakout_distance_filter_uses_trigger_close_not_fill_open():
    # ORB high is 101.20; trigger close is 101.45 (within 1%) while the fill
    # open gaps to 200. The next-bar open must not veto the entry.
    closes = [100.0 + 0.05 * i for i in range(15)]
    closes += [100.75 + 0.05 * i for i in range(15)]
    closes += [101.45] * 60
    frame = _frame_with_gap(closes, gap_index=30, gap_open=200.0)
    rule = dict(ENTRY_RULES["orb_15"], max_distance_from_breakout_pct=1.0)
    entry = generate_entry(_signal(frame), frame, rule)
    assert entry is not None
    assert entry.price == pytest.approx(200.0)


def test_vwap_required_blocks_orb_and_failed_breakout_on_wrong_side():
    # ORB long: price clears ORB high (100.50) at 101 but sits below VWAP
    # (~111) because earlier bars carried very tall highs.
    orb_frame = _frame([100.0] * 30 + [101.0] * 60)
    orb_frame.iloc[15:30, orb_frame.columns.get_loc("high")] = 200.0
    orb_rule = dict(ENTRY_RULES["orb_15"], vwap_required=True)
    assert generate_entry(_signal(orb_frame), orb_frame, orb_rule) is None
    assert (
        generate_entry(_signal(orb_frame), orb_frame, dict(orb_rule, vwap_required=False))
        is not None
    )

    # Failed-breakout short: price fails back below ORB high (100.50) at 100
    # but remains above VWAP (~90), so a short must be refused.
    failed_frame = _frame([100.0] * 15 + [102.0] * 15 + [100.0] * 60)
    failed_frame.iloc[15:30, failed_frame.columns.get_loc("low")] = 1.0
    short_rule = dict(ENTRY_RULES["failed_breakout_short"], vwap_required=True)
    assert generate_entry(_signal(failed_frame), failed_frame, short_rule) is None
    assert (
        generate_entry(_signal(failed_frame), failed_frame, dict(short_rule, vwap_required=False))
        is not None
    )


def test_vwap_required_allows_correct_side_orb_and_failed_breakout():
    rise_frame = _frame(_rise())
    orb_rule = dict(ENTRY_RULES["orb_15"], vwap_required=True)
    assert generate_entry(_signal(rise_frame), rise_frame, orb_rule) is not None

    spike_frame = _frame(_spike())
    short_rule = dict(ENTRY_RULES["failed_breakout_short"], vwap_required=True)
    assert generate_entry(_signal(spike_frame), spike_frame, short_rule) is not None


@pytest.mark.parametrize(
    ("preset", "closes", "direction", "overrides"),
    [
        ("orb_15", _rise(), "long", {}),
        ("momentum_continuation", _rise(), "long", {}),
        ("vwap_pullback", _dip(), "long", {}),
        ("ema_pullback_15m_9", _dip(), "long", {}),
        ("failed_breakout_long", _dip(), "long", {}),
        ("failed_breakout_short", _spike(), "short", {}),
        ("reversal_below_vwap", _spike(), "short", {}),
        ("ema_pullback_15m_9", _spike(), "short", {"direction": "short"}),
        ("momentum_continuation", _spike(), "short", {"direction": "short"}),
        ("orb_15", _spike(), "short", {"direction": "short"}),
    ],
)
def test_all_triggers_support_long_and_short(preset, closes, direction, overrides):
    entry, _, rule = _entry(preset, closes, **overrides)
    assert entry is not None, f"{preset} did not fire"
    assert entry.direction == direction
    assert entry.rule == rule["name"]
    assert entry.timestamp.strftime("%H:%M") >= "09:30"
    if direction == "long":
        assert entry.stop < entry.price < entry.target
    else:
        assert entry.stop > entry.price > entry.target
