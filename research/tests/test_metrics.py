"""Tests for net-of-cost performance metrics and per-symbol rankings."""

from __future__ import annotations

import math

import numpy as np
import pandas as pd
import pytest

from research.src.backtest import BacktestResult, Trade

IST = "Asia/Kolkata"
CAPITAL = 10_000.0


# --- local helpers -----------------------------------------------------------


def _ts(date: str, when: str) -> pd.Timestamp:
    return pd.Timestamp(f"{date} {when}", tz=IST)


def _trade(
    signal_id: str,
    symbol: str,
    date: str,
    pnl_net: float,
    *,
    r_multiple: float | None = None,
    price: float = 100.0,
    exit_price: float = 110.0,
    quantity: int = 10,
    fees: float = 0.0,
    when: str = "09:30",
    exit_when: str = "15:29",
) -> Trade:
    """A closed trade; gross is deliberately different from net where needed."""
    return Trade(
        signal_id=signal_id,
        symbol=symbol,
        date=date,
        direction="long",
        rule="r",
        timestamp=_ts(date, when),
        price=price,
        stop=95.0,
        target=120.0,
        exit_timestamp=_ts(date, exit_when),
        exit_price=exit_price,
        exit_reason="eod",
        pnl_gross=pnl_net + fees,
        pnl_net=pnl_net,
        r_multiple=(pnl_net / (abs(price - 95.0) * quantity)) if r_multiple is None else r_multiple,
        quantity=quantity,
        fees=fees,
    )


def _result(trades: list[Trade], capital: float = CAPITAL) -> BacktestResult:
    """Two equity marks per session day (open and close), starting at capital."""
    levels: list[float] = [capital]
    index: list[pd.Timestamp] = []
    for date in sorted({t.date for t in trades}):
        index.append(_ts(date, "09:15"))
        levels.append(levels[-1])
        index.append(_ts(date, "15:29"))
        pnl = sum(t.pnl_net for t in trades if t.date == date)
        levels.append(levels[-1] + pnl)
    curve = pd.Series(levels[1:], index=pd.DatetimeIndex(index), dtype=float, name="equity")
    return BacktestResult(trades=trades, equity_curve=curve, blocked_entries=pd.DataFrame())


def three_wins_one_loss() -> BacktestResult:
    """Brief fixture: three net winners and one net loser across four symbols."""
    return _result(
        [
            _trade("a", "AAA", "2026-01-01", 100.0, r_multiple=1.0),
            _trade("b", "AAA", "2026-01-02", 200.0, r_multiple=2.0),
            _trade("c", "BBB", "2026-01-03", 300.0, r_multiple=3.0),
            _trade("d", "CCC", "2026-01-04", -50.0, r_multiple=-0.5, exit_price=95.0),
        ]
    )


# --- brief-mandated review-focus tests ---------------------------------------


def test_net_metrics_on_three_wins_one_loss():
    from research.src.metrics import compute_metrics

    m = compute_metrics(three_wins_one_loss())
    assert m["expectancy"] > 0
    assert m["profit_factor"] > 1
    assert m["max_drawdown"] >= 0
    assert m["total_trades"] == 4
    assert m["winning_trades"] == 3
    assert m["losing_trades"] == 1
    assert m["win_rate"] == pytest.approx(0.75)
    assert m["avg_win"] == pytest.approx(200.0)
    assert m["avg_loss"] == pytest.approx(-50.0)
    assert m["avg_r"] == pytest.approx(1.375)
    assert m["expectancy"] == pytest.approx(137.5)
    assert m["profit_factor"] == pytest.approx(12.0)
    assert m["max_consecutive_losses"] == 1


def test_one_trade_symbol_is_insufficient_sample():
    from research.src.metrics import stock_ranking

    ranking = stock_ranking(three_wins_one_loss(), min_trades=10)
    ccc = ranking.loc[ranking["symbol"] == "CCC"].iloc[0]
    assert ccc["status"] == "insufficient_sample"
    assert pd.isna(ccc["rank"])
    assert ccc["signals"] == 1
    assert ccc["expectancy"] == pytest.approx(-50.0)
    assert ccc["wilson_low"] <= ccc["win_rate"] <= ccc["wilson_high"]
    assert set(ranking["symbol"]) == {"AAA", "BBB", "CCC"}


# --- net-only accounting and degenerate cases --------------------------------


def test_metrics_use_net_pnl_not_gross():
    from research.src.metrics import compute_metrics

    # Gross +10 but fees turn it into a net loss: must be counted as a loser.
    result = _result([_trade("a", "AAA", "2026-01-01", -5.0, fees=15.0)])
    m = compute_metrics(result)
    assert m["losing_trades"] == 1
    assert m["winning_trades"] == 0
    assert m["expectancy"] == pytest.approx(-5.0)
    assert m["profit_factor"] == pytest.approx(0.0)


def test_zero_loss_profit_factor_is_inf():
    from research.src.metrics import compute_metrics

    result = _result(
        [
            _trade("a", "AAA", "2026-01-01", 100.0),
            _trade("b", "AAA", "2026-01-02", 200.0),
        ]
    )
    m = compute_metrics(result)
    assert m["profit_factor"] == math.inf
    assert not math.isnan(m["profit_factor"])


def test_zero_trade_result_returns_all_null_metrics():
    from research.src.metrics import METRIC_KEYS, compute_metrics

    empty = BacktestResult(
        trades=[],
        equity_curve=pd.Series(dtype=float),
        blocked_entries=pd.DataFrame(),
    )
    m = compute_metrics(empty)
    assert set(m) == set(METRIC_KEYS)
    assert all(value is None for value in m.values())


def test_empty_ranking_has_expected_columns():
    from research.src.metrics import RANKING_COLUMNS, stock_ranking

    empty = BacktestResult([], pd.Series(dtype=float), pd.DataFrame())
    ranking = stock_ranking(empty)
    assert ranking.empty
    assert set(ranking.columns) == set(RANKING_COLUMNS)


# --- return, drawdown, streak and capital metrics ----------------------------


def test_returns_drawdown_and_sharpe():
    from research.src.metrics import compute_metrics

    m = compute_metrics(three_wins_one_loss())
    # Daily close levels: 10100, 10300, 10600, 10550 from a 10000 base.
    assert m["net_return"] == pytest.approx(5.5)
    assert m["max_drawdown"] == pytest.approx(50.0 / 106.0)
    assert m["best_day"] == pytest.approx(300.0 / 103.0)
    assert m["worst_day"] == pytest.approx(-50.0 / 106.0)
    assert m["avg_daily_return"] == pytest.approx(
        math.fsum([100 / 100, 200 / 101, 300 / 103, -50 / 106]) / 4
    )
    assert math.isfinite(m["sharpe"])
    assert m["sharpe"] > 0


def test_exposure_and_capital_utilisation():
    from research.src.metrics import compute_metrics

    m = compute_metrics(three_wins_one_loss())
    # Each trade is open on exactly one of the two marks on its session date.
    assert m["exposure"] == pytest.approx(0.5)
    # Every trade deploys 100 * 10 = 1000 of a 10000 base, never overlapping.
    assert m["capital_utilisation"] == pytest.approx(10.0)


def test_max_consecutive_losses_counts_longest_streak():
    from research.src.metrics import compute_metrics

    pnls = [10.0, -5.0, -6.0, 8.0, -1.0, -2.0, -3.0]
    trades = [
        _trade(str(i), "AAA", f"2026-01-{i + 1:02d}", pnl, exit_price=110 if pnl > 0 else 95)
        for i, pnl in enumerate(pnls)
    ]
    m = compute_metrics(_result(trades))
    assert m["max_consecutive_losses"] == 3


# --- ranking detail ----------------------------------------------------------


def test_ranking_ranks_sufficient_symbols_with_wilson_ci():
    from research.src.metrics import stock_ranking

    trades = []
    for i in range(12):
        trades.append(_trade(f"a{i}", "AAA", f"2026-02-{i + 1:02d}", 100.0))
    for i in range(10):
        pnl = 50.0 if i < 6 else -25.0
        trades.append(
            _trade(f"b{i}", "BBB", f"2026-03-{i + 1:02d}", pnl, exit_price=110 if pnl > 0 else 95)
        )
    ranking = stock_ranking(_result(trades), min_trades=10)

    assert set(ranking["status"]) == {"ranked"}
    assert list(ranking["rank"]) == [1, 2]
    assert ranking.iloc[0]["symbol"] == "AAA"  # higher expectancy ranks first
    aaa = ranking.iloc[0]
    assert aaa["signals"] == 12
    assert aaa["continuation_rate"] == pytest.approx(1.0)
    assert aaa["avg_return"] == pytest.approx(10.0)
    assert aaa["mfe"] == pytest.approx(10.0)
    assert aaa["mae"] == pytest.approx(0.0)
    assert aaa["win_rate"] == pytest.approx(1.0)
    assert aaa["expectancy"] == pytest.approx(100.0)
    assert aaa["profit_factor"] == math.inf
    assert aaa["drawdown"] == pytest.approx(0.0)
    bbb = ranking.iloc[1]
    assert bbb["signals"] == 10
    assert bbb["win_rate"] == pytest.approx(0.6)
    assert 0.0 <= bbb["wilson_low"] < bbb["win_rate"] < bbb["wilson_high"] <= 1.0


def test_ranking_kennels_losses_in_drawdown_and_mae():
    from research.src.metrics import stock_ranking

    trades = [
        _trade("a", "AAA", "2026-01-01", 100.0),
        _trade("b", "AAA", "2026-01-02", -30.0, exit_price=95.0),
    ]
    row = stock_ranking(_result(trades), min_trades=2).iloc[0]
    # Averaged over both trades: the win has mfe=10/mae=0, the loss 0/5.
    assert row["mae"] == pytest.approx(2.5)
    assert row["mfe"] == pytest.approx(5.0)
    assert row["drawdown"] > 0
    assert np.isfinite(row["wilson_low"])


# --- real-engine regression: opening capital is reconstructed, not curve[0] ---


def test_real_engine_metrics_use_reconstructed_opening_capital():
    """Task 9 emits no opening mark; the first curve point is mark-to-market."""
    from research.src.backtest import run_backtest
    from research.src.costs import CostModel
    from research.src.entries import Entry
    from research.src.metrics import compute_metrics

    date = "2026-02-02"
    index = pd.date_range(f"{date} 09:15", periods=3, freq="min", tz=IST)
    # Entry on the first bar at 100, that bar closes at 110, and there is no
    # rule exit, so the EOD square-off fills at 110 with real fees/slippage.
    bars = pd.DataFrame(
        {
            "open": [100.0, 110.0, 110.0],
            "high": [110.0, 110.25, 110.25],
            "low": [99.0, 109.75, 109.75],
            "close": [110.0, 110.0, 110.0],
            "volume": [1000.0] * 3,
        },
        index=index,
    )
    cost = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 20,
                "brokerage_pct": 0.0003,
                "stt_intraday_pct": 0.00025,
                "exchange_txn_pct": 0.0000307,
                "gst_pct": 0.18,
                "sebi_pct": 0.000001,
                "stamp_duty_buy_pct": 0.00003,
                "slippage_bps": 10,
                "spread_bps": 2,
            }
        }
    )
    entry = Entry("real-1", "REAL", date, "long", "r", _ts(date, "09:15"), 100.0, 99.0, 120.0)
    result = run_backtest(
        [entry],
        {("REAL", date): bars},
        cost,
        {
            "capital": 10_000,
            "risk_per_trade_pct": 0.5,
            "daily_max_loss": 3_000,
            "max_concurrent_positions": 5,
        },
    )
    assert len(result.trades) == 1
    trade = result.trades[0]
    realised = math.fsum(t.pnl_net for t in result.trades)
    opening = float(result.equity_curve.iloc[-1]) - realised

    # The pinned failure mode: curve[0] is a marked-to-market value, not capital.
    assert trade.fees > 0
    assert float(result.equity_curve.iloc[0]) != pytest.approx(opening)
    assert opening == pytest.approx(10_000.0)

    m = compute_metrics(result)
    assert m["net_return"] == pytest.approx(realised / opening * 100)
    assert m["capital_utilisation"] == pytest.approx(trade.price * trade.quantity / opening * 100)
    close_equity = float(result.equity_curve.iloc[-1])
    first_day_return = (close_equity / opening - 1.0) * 100
    assert m["avg_daily_return"] == pytest.approx(first_day_return)
    assert m["best_day"] == pytest.approx(first_day_return)
    assert m["worst_day"] == pytest.approx(first_day_return)


# --- per-symbol drawdown seeds the opening peak ------------------------------


def test_single_losing_trade_symbol_has_nonzero_drawdown():
    from research.src.metrics import stock_ranking

    row = stock_ranking(
        _result([_trade("a", "LOSER", "2026-01-01", -50.0, exit_price=95.0)]), min_trades=1
    ).iloc[0]
    assert row["drawdown"] == pytest.approx(0.5)


def test_all_losing_symbol_drawdown_measured_from_opening():
    from research.src.metrics import stock_ranking

    trades = [
        _trade("a", "LOSER", "2026-01-01", -30.0, exit_price=95.0),
        _trade("b", "LOSER", "2026-01-02", -20.0, exit_price=95.0),
    ]
    row = stock_ranking(_result(trades), min_trades=2).iloc[0]
    # Opening peak 10000, worst equity 9950 -> 0.5% drawdown, not zero.
    assert row["drawdown"] == pytest.approx(0.5)
