"""Tests for chronological splits, walk-forward folds and the validation gate."""

from __future__ import annotations

import copy
from dataclasses import replace

import numpy as np
import pandas as pd
import pytest

from research.src import validation
from research.src.backtest import BacktestResult, Trade
from research.src.costs import CostModel, slippage_price, trade_cost
from research.src.metrics import compute_metrics
from research.src.validation import (
    acceptance_gate,
    cost_stress_test,
    parameter_sensitivity,
    split_by_date,
    walk_forward_splits,
)

IST = "Asia/Kolkata"
CAPITAL = 10_000.0
SPLIT_KEYS = ("research", "validation", "oos")
SENSITIVITY_COLUMNS = {
    "params",
    "total_trades",
    "expectancy",
    "profit_factor",
    "max_drawdown_pct",
    "dominance_share",
    "fragile",
}


# --- local helpers -----------------------------------------------------------


def _ts(date: str, when: str) -> pd.Timestamp:
    return pd.Timestamp(f"{date} {when}", tz=IST)


def _trade(signal_id: str, date: str, pnl_net: float) -> Trade:
    """A zero-fee long whose raw prices reproduce ``pnl_net`` exactly."""
    price = 100.0
    quantity = 10
    exit_price = price + pnl_net / quantity
    return Trade(
        signal_id=signal_id,
        symbol="AAA",
        date=date,
        direction="long",
        rule="r",
        timestamp=_ts(date, "09:30"),
        price=price,
        stop=95.0,
        target=120.0,
        exit_timestamp=_ts(date, "15:29"),
        exit_price=exit_price,
        exit_reason="eod",
        pnl_gross=pnl_net,
        pnl_net=pnl_net,
        r_multiple=pnl_net / (abs(price - 95.0) * quantity),
        quantity=quantity,
        fees=0.0,
    )


def _result(trades: list[Trade]) -> BacktestResult:
    """Two equity marks per session day, starting at ``CAPITAL``."""
    levels: list[float] = [CAPITAL]
    index: list[pd.Timestamp] = []
    for date in sorted({trade.date for trade in trades}):
        index.append(_ts(date, "09:15"))
        levels.append(levels[-1])
        index.append(_ts(date, "15:29"))
        pnl = sum(trade.pnl_net for trade in trades if trade.date == date)
        levels.append(levels[-1] + pnl)
    curve = pd.Series(levels[1:], index=pd.DatetimeIndex(index), dtype=float, name="equity")
    return BacktestResult(trades=trades, equity_curve=curve, blocked_entries=pd.DataFrame())


def _direct_recost_expectancy(
    result: BacktestResult, multiplier: float, *, include_fees: bool = True
) -> float:
    """Independent re-cost with the pinned primitives at scaled friction."""
    base = CostModel.from_config(validation._config())
    model = replace(
        base,
        slippage_bps=base.slippage_bps * multiplier,
        spread_bps=base.spread_bps * multiplier,
    )
    nets: list[float] = []
    for trade in result.trades:
        short = str(trade.direction).lower() == "short"
        entry_side = "sell" if short else "buy"
        exit_side = "buy" if short else "sell"
        quantity = int(trade.quantity)
        entry_fill = slippage_price(model, float(trade.price), entry_side)
        exit_fill = slippage_price(model, float(trade.exit_price), exit_side)
        price_pnl = (
            (entry_fill - exit_fill) * quantity if short else (exit_fill - entry_fill) * quantity
        )
        fees = (
            trade_cost(model, entry_side, entry_fill, quantity)
            + trade_cost(model, exit_side, exit_fill, quantity)
            if include_fees
            else 0.0
        )
        nets.append(price_pnl - fees)
    return float(np.mean(nets))


@pytest.fixture
def backtest_result_fixture() -> BacktestResult:
    """Brief fixture: three zero-fee long wins and one loss, one per date."""
    return _result(
        [
            _trade("a", "2026-01-01", 100.0),
            _trade("b", "2026-01-02", 200.0),
            _trade("c", "2026-01-03", 300.0),
            _trade("d", "2026-01-04", -50.0),
        ]
    )


# --- brief-mandated review-focus tests ---------------------------------------


def test_split_boundaries_do_not_overlap():
    df = pd.DataFrame({"date": sorted(pd.date_range("2026-01-01", periods=10).astype(str))})
    parts = split_by_date(df)
    assert set(parts) == {"research", "validation", "oos"}
    assert not set(parts["research"].date) & set(parts["oos"].date)


def test_acceptance_gate_fails_on_low_trade_count():
    ok, reasons = acceptance_gate(
        {"oos_trades": 12, "profit_factor": 2.0, "max_drawdown_pct": 5.0}, 0.1, 0.5
    )
    assert not ok and any("trades" in r for r in reasons)


def test_cost_stress_test_degrades_expectancy(backtest_result_fixture):
    out = cost_stress_test(backtest_result_fixture, [1.0, 2.0, 3.0])
    assert list(out.multiplier) == [1.0, 2.0, 3.0]
    assert out.expectancy.is_monotonic_decreasing


# --- additional coverage -----------------------------------------------------


def test_split_by_date_assigns_each_date_once_and_preserves_rows():
    dates = sorted(pd.date_range("2026-01-01", periods=10).astype(str))
    df = pd.DataFrame(
        {
            "date": [date for date in dates for _ in range(2)],
            "symbol": [f"S{i}" for i in range(20)],
        },
        index=pd.Index(range(100, 120), name="row"),
    )
    parts = split_by_date(df)
    assert [len(parts[key]) for key in SPLIT_KEYS] == [12, 4, 4]
    assert set().union(*(set(parts[key].date) for key in SPLIT_KEYS)) == set(dates)
    assert {index for part in parts.values() for index in part.index} == set(df.index)
    assert list(parts["research"].columns) == list(df.columns)


def test_split_by_date_rejects_bad_fractions():
    df = pd.DataFrame({"date": ["2026-01-01", "2026-01-02"]})
    with pytest.raises(ValueError, match="fractions"):
        split_by_date(df, (0.5, 0.2, 0.2))
    with pytest.raises(ValueError, match="fractions"):
        split_by_date(df, (0.6, 0.0, 0.4))
    with pytest.raises(ValueError, match="date"):
        split_by_date(pd.DataFrame({"when": ["2026-01-01"]}))


def test_walk_forward_splits_are_rolling_with_non_overlapping_tests():
    dates = [f"2026-01-{day:02d}" for day in range(1, 11)]
    assert walk_forward_splits(dates, train_days=3, test_days=2) == [
        (dates[0:3], dates[3:5]),
        (dates[2:5], dates[5:7]),
        (dates[4:7], dates[7:9]),
    ]
    folds = walk_forward_splits(dates, train_days=3, test_days=2)
    tests = [set(test) for _, test in folds]
    assert all(tests[i].isdisjoint(tests[j]) for i in range(len(tests)) for j in range(i))


def test_walk_forward_splits_validate_window_sizes():
    dates = ["2026-01-01", "2026-01-02"]
    with pytest.raises(ValueError):
        walk_forward_splits(dates, train_days=0, test_days=1)
    with pytest.raises(ValueError):
        walk_forward_splits(dates, train_days=1, test_days=0)
    assert walk_forward_splits(dates, train_days=1, test_days=1) == [(dates[:1], dates[1:])]


def test_acceptance_gate_passes_when_all_five_conditions_hold():
    ok, reasons = acceptance_gate(
        {"oos_trades": 40, "profit_factor": 1.5, "max_drawdown_pct": 8.0}, 0.2, 10.0
    )
    assert ok and reasons == []


def test_acceptance_gate_reports_every_failed_condition():
    ok, reasons = acceptance_gate(
        {"oos_trades": 12, "profit_factor": 1.1, "max_drawdown_pct": 12.0}, -0.1, -5.0
    )
    assert not ok and len(reasons) == 5
    assert any("trades" in r for r in reasons)
    assert any("profit factor" in r for r in reasons)
    assert any("drawdown" in r for r in reasons)
    assert any("CI" in r for r in reasons)
    assert any("doubled" in r for r in reasons)


def test_acceptance_gate_ci_low_must_be_strictly_positive():
    good = {"oos_trades": 30, "profit_factor": 1.3, "max_drawdown_pct": 10.0}
    assert not acceptance_gate(good, 0.0, 0.01)[0]
    assert acceptance_gate(good, 1e-9, 0.01)[0]


def test_acceptance_gate_accepts_raw_compute_metrics_keys(backtest_result_fixture):
    metrics = dict(compute_metrics(backtest_result_fixture))
    metrics["total_trades"] = 40
    assert acceptance_gate(metrics, 0.1, 1.0) == (True, [])


def test_acceptance_gate_prefers_report_spelling_when_both_present():
    both = {
        "oos_trades": 40,
        "total_trades": 1,
        "profit_factor": 2.0,
        "max_drawdown_pct": 5.0,
        "max_drawdown": 99.0,
    }
    assert acceptance_gate(both, 0.1, 1.0) == (True, [])


def test_cost_stress_test_matches_direct_recost_at_scaled_fees(backtest_result_fixture):
    out = cost_stress_test(backtest_result_fixture, [1.0, 2.0, 3.0])
    for row, multiplier in zip(out.itertuples(), (1.0, 2.0, 3.0), strict=True):
        assert row.multiplier == multiplier
        assert row.expectancy == pytest.approx(
            _direct_recost_expectancy(backtest_result_fixture, multiplier), abs=1e-9
        )


def test_cost_stress_test_recomputes_fees_on_scaled_fills(backtest_result_fixture):
    out = cost_stress_test(backtest_result_fixture, [2.0])
    without_fees = _direct_recost_expectancy(backtest_result_fixture, 2.0, include_fees=False)
    assert out.expectancy.iloc[0] < without_fees


def test_cost_stress_test_uses_configured_gate_multiplier(monkeypatch, backtest_result_fixture):
    patched = copy.deepcopy(validation._config())
    patched["gate"]["slippage_multiplier"] = 4.0
    monkeypatch.setattr(validation, "_config", lambda: patched)
    out = cost_stress_test(backtest_result_fixture)
    assert list(out.multiplier) == [1.0, 4.0, 3.0]
    assert out.expectancy.iloc[1] < out.expectancy.iloc[0]
    _, reasons = acceptance_gate(
        {"total_trades": 40, "profit_factor": 1.5, "max_drawdown": 5.0}, 0.1, -1.0
    )
    assert any("4x" in reason for reason in reasons)


def test_cost_stress_test_empty_result_is_nan():
    out = cost_stress_test(_result([]), [1.0, 2.0])
    assert list(out.multiplier) == [1.0, 2.0]
    assert out.expectancy.isna().all()


def test_parameter_sensitivity_flags_single_dominant_level():
    results = {
        "vol_ratio=1.5": _result([_trade("a", "2026-01-01", 100.0) for _ in range(4)]),
        "vol_ratio=2.0": _result(
            [
                _trade("b", "2026-01-01", 10.0),
                _trade("c", "2026-01-02", 10.0),
                _trade("d", "2026-01-03", -5.0),
            ]
        ),
        "vol_ratio=2.5": _result(
            [_trade("e", "2026-01-01", -5.0), _trade("f", "2026-01-02", -5.0)]
        ),
    }
    frame = parameter_sensitivity(results)
    assert set(frame.columns) == SENSITIVITY_COLUMNS
    assert list(frame.params) == list(results)
    dominant = frame.loc[frame.params == "vol_ratio=1.5"].iloc[0]
    assert bool(dominant.fragile) is True
    assert dominant.dominance_share == pytest.approx(400.0 / 415.0)
    assert not frame.loc[frame.params != "vol_ratio=1.5", "fragile"].any()


def test_parameter_sensitivity_balanced_levels_not_fragile():
    results = {
        f"rsi={level}": _result([_trade(str(level), "2026-01-01", 10.0)]) for level in (50, 60, 70)
    }
    frame = parameter_sensitivity(results)
    assert not frame.fragile.any()
    assert frame.dominance_share.eq(1.0 / 3.0).all()


def test_parameter_sensitivity_empty_mapping():
    frame = parameter_sensitivity({})
    assert frame.empty
    assert set(frame.columns) == SENSITIVITY_COLUMNS
