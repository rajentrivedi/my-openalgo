"""Tests for deterministic intraday exit rules."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest

from research.src.entries import Entry
from research.src.exits import EXIT_SPECS, ExitEvent, evaluate_exit

IST = "Asia/Kolkata"

SPEC_KEYS = {
    "stop_pct",
    "atr_period",
    "atr_mult",
    "target_r",
    "trailing_r",
    "ema_exit_period",
    "vwap_loss_exit",
    "time_exit",
    "eod_exit",
}

EXIT_KEYS = {
    "fixed_1r",
    "fixed_1_5r",
    "fixed_2r",
    "fixed_2_5r",
    "fixed_3r",
    "atr_stop",
    "orb_opposite_stop",
    "previous_candle_stop",
    "vwap_stop",
    "trailing_stop",
    "ema_exit",
    "time_exit",
    "eod_exit",
}


# --- brief-mandated review-focus tests -------------------------------------


def _entry(direction="long"):
    return Entry(
        "id",
        "X",
        "2026-01-01",
        direction,
        "r",
        pd.Timestamp("2026-01-01 09:30", tz="Asia/Kolkata"),
        100.0,
        99.0,
        102.0,
    )


def test_stop_wins_when_both_touched_in_one_bar():
    bar = pd.Series({"open": 100.0, "high": 103.0, "low": 98.5, "close": 101.0})
    ev = evaluate_exit(_entry(), bar, {"target_r": 2.0})
    assert ev is not None and ev.reason == "stop" and ev.price == 99.0


def test_target_hit_fills_at_target_price():
    bar = pd.Series({"open": 100.0, "high": 103.0, "low": 99.5, "close": 102.5})
    ev = evaluate_exit(_entry(), bar, {"target_r": 2.0})
    assert ev is not None and ev.reason == "target" and ev.price == 102.0


# --- synthetic helpers ------------------------------------------------------


def _short_entry() -> Entry:
    """Short geometry: stop above price, target below price."""
    return Entry(
        "s",
        "X",
        "2026-01-01",
        "short",
        "r",
        pd.Timestamp("2026-01-01 09:30", tz=IST),
        100.0,
        101.0,
        98.0,
    )


def _bar(
    open_: float = 100.0,
    high: float = 100.5,
    low: float = 99.5,
    close: float = 100.0,
    when: str | None = None,
    **extra: float,
) -> pd.Series:
    bar = pd.Series({"open": open_, "high": high, "low": low, "close": close, **extra})
    if when is not None:
        bar.name = pd.Timestamp(when, tz=IST)
    return bar


# --- interface contract -----------------------------------------------------


def test_exit_event_frozen_with_exact_fields():
    event = ExitEvent("stop", 99.0, pd.Timestamp("2026-01-01 09:31", tz=IST))
    with pytest.raises(FrozenInstanceError):
        event.price = 100.0
    assert set(event.__dataclass_fields__) == {"reason", "price", "timestamp"}


def test_reference_level_variants_are_excluded_from_evaluation():
    """No ORB/previous-candle reference level reaches the engine: do not claim a test."""
    from research.src.exits import EVALUATED_EXITS, UNEVALUATED_EXITS

    assert set(UNEVALUATED_EXITS) == {"orb_opposite_stop", "previous_candle_stop"}
    assert set(EVALUATED_EXITS) == EXIT_KEYS - set(UNEVALUATED_EXITS)


def test_exit_specs_cover_all_variants_with_documented_keys():
    assert set(EXIT_SPECS) == EXIT_KEYS
    assert all(set(spec) <= SPEC_KEYS for spec in EXIT_SPECS.values())
    assert [
        EXIT_SPECS[name]["target_r"]
        for name in ("fixed_1r", "fixed_1_5r", "fixed_2r", "fixed_2_5r", "fixed_3r")
    ] == [1.0, 1.5, 2.0, 2.5, 3.0]
    assert EXIT_SPECS["atr_stop"]["atr_period"] == 14
    assert EXIT_SPECS["trailing_stop"]["trailing_r"] > 0
    assert EXIT_SPECS["ema_exit"]["ema_exit_period"] > 0
    assert EXIT_SPECS["time_exit"]["time_exit"] > 0
    assert EXIT_SPECS["eod_exit"]["eod_exit"]


@pytest.mark.parametrize("name", sorted(EXIT_KEYS))
def test_every_preset_is_usable_on_a_quiet_bar(name):
    quiet = _bar(when="2026-01-01 09:31")
    assert evaluate_exit(_entry(), quiet, EXIT_SPECS[name]) is None


# --- stop / target discipline ------------------------------------------------


def test_short_geometry_inverts_stop_and_target():
    stop_bar = pd.Series({"open": 100.0, "high": 102.0, "low": 97.5, "close": 98.5})
    event = evaluate_exit(_short_entry(), stop_bar, {})
    assert event is not None and event.reason == "stop" and event.price == 101.0

    target_bar = pd.Series({"open": 100.0, "high": 100.5, "low": 97.5, "close": 98.5})
    event = evaluate_exit(_short_entry(), target_bar, {})
    assert event is not None and event.reason == "target" and event.price == 98.0


def test_target_r_overrides_entry_target():
    bar = _bar(high=101.5, low=99.6, close=101.0)
    event = evaluate_exit(_entry(), bar, {"target_r": 1.0})
    assert event is not None and event.reason == "target" and event.price == 101.0


def test_atr_stop_uses_bar_atr_and_multiplier():
    bar = _bar(low=96.5, atr14=1.5)
    event = evaluate_exit(_entry(), bar, {"atr_period": 14, "atr_mult": 1.0})
    assert event is not None and event.reason == "stop" and event.price == 98.5


def test_atr_stop_replaces_wider_inherited_stop():
    """The ATR preset must use the bar's ATR even when the inherited stop is far away."""
    entry = Entry(
        "id",
        "X",
        "2026-01-01",
        "long",
        "r",
        pd.Timestamp("2026-01-01 09:30", tz=IST),
        100.0,
        97.0,
        102.0,
    )
    bar = _bar(low=96.5, atr14=0.5)
    event = evaluate_exit(entry, bar, EXIT_SPECS["atr_stop"])
    assert event is not None and event.reason == "stop" and event.price == 99.5


def test_stop_pct_replaces_inherited_stop():
    bar = _bar(low=98.0)
    event = evaluate_exit(_entry(), bar, {"stop_pct": 2.0})
    assert event is not None and event.reason == "stop" and event.price == 98.0


def test_trailing_stop_tightens_but_never_widens():
    up = _bar(high=104.5, low=103.0, close=104.0)
    event = evaluate_exit(_entry(), up, {"trailing_r": 1.0})
    assert event is not None and event.reason == "trailing_stop" and event.price == 103.0

    down = _bar(high=100.5, low=98.5, close=99.0)
    event = evaluate_exit(_entry(), down, {"trailing_r": 1.0})
    assert event is not None and event.reason == "stop" and event.price == 99.0


def test_stop_wins_over_other_exit_signals_on_same_bar():
    bar = _bar(
        open_=100.0,
        high=101.0,
        low=98.0,
        close=98.5,
        ema9=100.0,
        vwap=100.5,
        when="2026-01-01 10:00",
    )
    event = evaluate_exit(
        _entry(),
        bar,
        {"ema_exit_period": 9, "vwap_loss_exit": True, "time_exit": 30, "target_r": 2.0},
    )
    assert event is not None and event.reason == "stop" and event.price == 99.0


# --- chronological discipline ------------------------------------------------


def test_no_exit_before_entry_timestamp():
    before = _bar(low=98.0, when="2026-01-01 09:29")
    assert evaluate_exit(_entry(), before, {}) is None

    after = _bar(low=98.0, when="2026-01-01 09:31")
    event = evaluate_exit(_entry(), after, {})
    assert event is not None and event.reason == "stop" and event.price == 99.0


def test_no_overnight_holding():
    tomorrow = _bar(low=98.0, when="2026-01-02 09:31")
    assert evaluate_exit(_entry(), tomorrow, {}) is None


def test_timestampless_bar_falls_back_to_entry_timestamp():
    bar = pd.Series({"open": 100.0, "high": 103.0, "low": 98.5, "close": 101.0})
    event = evaluate_exit(_entry(), bar, {"target_r": 2.0})
    assert event is not None and event.timestamp == _entry().timestamp


# --- deferred-fill and EOD exits ---------------------------------------------


def test_time_exit_defers_fill_to_next_bar_open():
    before = _bar(open_=101.0, high=101.8, low=100.5, close=101.5, when="2026-01-01 09:59")
    assert evaluate_exit(_entry(), before, {"time_exit": 30}) is None

    signal = _bar(open_=101.0, high=101.8, low=100.5, close=101.5, when="2026-01-01 10:00")
    event = evaluate_exit(_entry(), signal, {"time_exit": 30})
    assert event is not None and event.reason == "time_exit"
    assert np.isnan(event.price)
    assert event.timestamp == pd.Timestamp("2026-01-01 10:00", tz=IST)


def test_eod_exit_fills_at_1529_close():
    before = _bar(open_=100.2, high=101.0, low=100.0, close=100.4, when="2026-01-01 15:28")
    assert evaluate_exit(_entry(), before, {"eod_exit": True}) is None

    due = _bar(open_=100.2, high=101.0, low=100.0, close=100.5, when="2026-01-01 15:29")
    event = evaluate_exit(_entry(), due, {"eod_exit": True})
    assert event is not None and event.reason == "eod" and event.price == 100.5
    assert event.timestamp == pd.Timestamp("2026-01-01 15:29", tz=IST)


def test_ema_exit_defers_fill_in_both_directions():
    long_bar = _bar(
        open_=99.5, high=100.0, low=99.2, close=98.0, ema9=99.0, when="2026-01-01 10:00"
    )
    event = evaluate_exit(_entry(), long_bar, {"ema_exit_period": 9})
    assert event is not None and event.reason == "ema_exit" and np.isnan(event.price)
    assert event.timestamp == pd.Timestamp("2026-01-01 10:00", tz=IST)

    short_bar = _bar(
        open_=100.5, high=100.9, low=99.5, close=100.8, ema9=100.0, when="2026-01-01 10:00"
    )
    event = evaluate_exit(_short_entry(), short_bar, {"ema_exit_period": 9})
    assert event is not None and event.reason == "ema_exit" and np.isnan(event.price)


def test_vwap_loss_exit_defers_fill_only_on_losing_side_of_vwap():
    losing = _bar(open_=99.8, high=100.2, low=99.5, close=99.0, vwap=100.5, when="2026-01-01 10:00")
    event = evaluate_exit(_entry(), losing, {"vwap_loss_exit": True})
    assert event is not None and event.reason == "vwap_exit" and np.isnan(event.price)
    assert event.timestamp == pd.Timestamp("2026-01-01 10:00", tz=IST)

    above_vwap = _bar(
        open_=99.8, high=100.2, low=99.5, close=99.5, vwap=98.0, when="2026-01-01 10:00"
    )
    assert evaluate_exit(_entry(), above_vwap, {"vwap_loss_exit": True}) is None


def test_vwap_loss_boolean_true_has_no_minimum_loss_threshold():
    shallow = _bar(
        open_=99.8, high=100.2, low=99.4, close=99.5, vwap=100.5, when="2026-01-01 10:00"
    )
    event = evaluate_exit(_entry(), shallow, {"vwap_loss_exit": True})
    assert event is not None and event.reason == "vwap_exit" and np.isnan(event.price)
    # A numeric 1% threshold must not fire on a 0.5% losing-side move.
    assert evaluate_exit(_entry(), shallow, {"vwap_loss_exit": 1.0}) is None


def test_vwap_loss_numeric_threshold_requires_minimum_loss():
    wide_stop = Entry(
        "id",
        "X",
        "2026-01-01",
        "long",
        "r",
        pd.Timestamp("2026-01-01 09:30", tz=IST),
        100.0,
        97.0,
        102.0,
    )
    shallow = _bar(
        open_=99.8, high=100.2, low=99.4, close=99.5, vwap=100.5, when="2026-01-01 10:00"
    )
    assert evaluate_exit(wide_stop, shallow, {"vwap_loss_exit": 1.0}) is None

    deep = _bar(open_=99.0, high=100.2, low=98.7, close=98.8, vwap=100.5, when="2026-01-01 10:00")
    event = evaluate_exit(wide_stop, deep, {"vwap_loss_exit": 1.0})
    assert event is not None and event.reason == "vwap_exit" and np.isnan(event.price)


def test_no_slippage_or_fees_applied_to_exit_fill():
    bar = pd.Series({"open": 100.0, "high": 103.0, "low": 98.5, "close": 101.0})
    event = evaluate_exit(_entry(), bar, {"target_r": 2.0})
    assert event is not None and event.price == 99.0
