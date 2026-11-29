"""Tests for the costed event-driven backtest engine and capital ledger."""

from __future__ import annotations

from dataclasses import FrozenInstanceError

import numpy as np
import pandas as pd
import pytest

from research.src.backtest import BacktestResult, Trade, run_backtest
from research.src.costs import CostModel
from research.src.entries import Entry

IST = "Asia/Kolkata"
DATE = "2026-01-01"
BAR_COLUMNS = ["open", "high", "low", "close", "volume"]


# --- local helpers -----------------------------------------------------------


def _session(
    price: float = 100.0, *, gap_time: str | None = None, gap_price: float | None = None
) -> pd.DataFrame:
    """375 tz-aware 1m bars (Task 1 shape) with an optional gapped bar."""
    index = pd.date_range(f"{DATE} 09:15", periods=375, freq="min", tz=IST)
    frame = pd.DataFrame(
        {
            "open": price,
            "high": price + 0.25,
            "low": price - 0.25,
            "close": price,
            "volume": 1000.0,
        },
        index=index,
    )
    if gap_time is not None and gap_price is not None:
        stamp = pd.Timestamp(f"{DATE} {gap_time}", tz=IST)
        frame.loc[stamp, BAR_COLUMNS[:-1]] = [
            gap_price,
            gap_price + 0.25,
            gap_price - 0.25,
            gap_price,
        ]
    return frame


def sessions_for_one_symbol() -> dict[tuple[str, str], pd.DataFrame]:
    """One flat session for symbol X on DATE."""
    return {("X", DATE): _session()}


def sessions_for_two_symbols() -> dict[tuple[str, str], pd.DataFrame]:
    """X gaps to 80 at 09:32; Y stays flat. Used to breach the daily loss gate."""
    return {
        ("X", DATE): _session(gap_time="09:32", gap_price=80.0),
        ("Y", DATE): _session(),
    }


def flat_cost_model() -> CostModel:
    """All rates zero, for isolation of sizing and ledger mechanics."""
    return CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 0,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0,
                "slippage_bps": 0,
                "spread_bps": 0,
            }
        }
    )


def base_config() -> dict:
    """Pinned capital rules from config/pipeline.yaml plus a 1-minute exit."""
    return {
        "capital": 100000,
        "risk_per_trade_pct": 0.5,
        "daily_max_loss": 3000,
        "max_concurrent_positions": 5,
        "exit_spec": {"time_exit": 1},
    }


def _entry(
    signal_id: str = "a",
    symbol: str = "X",
    when: str = "09:30",
    direction: str = "long",
    price: float = 100.0,
    stop: float = 97.0,
    target: float = 106.0,
) -> Entry:
    return Entry(
        signal_id,
        symbol,
        DATE,
        direction,
        "r",
        pd.Timestamp(f"{DATE} {when}", tz=IST),
        price,
        stop,
        target,
    )


# --- brief-mandated review-focus tests (verbatim) ----------------------------


def test_daily_loss_gate_blocks_new_entries_not_existing_exits():
    e1 = Entry(
        "a",
        "X",
        "2026-01-01",
        "long",
        "r",
        pd.Timestamp("2026-01-01 09:30", tz="Asia/Kolkata"),
        100,
        97,
        106,
    )
    e2 = Entry(
        "b",
        "Y",
        "2026-01-01",
        "long",
        "r",
        pd.Timestamp("2026-01-01 10:00", tz="Asia/Kolkata"),
        100,
        97,
        106,
    )
    result = run_backtest([e1, e2], sessions_for_two_symbols(), flat_cost_model(), base_config())
    assert any(b.reason == "daily_loss_limit" for b in result.blocked_entries.itertuples())
    assert all(t.exit_timestamp is not None for t in result.trades)


def test_position_size_uses_risk_over_stop_distance():
    e = Entry(
        "a",
        "X",
        "2026-01-01",
        "long",
        "r",
        pd.Timestamp("2026-01-01 09:30", tz="Asia/Kolkata"),
        100,
        99,
        102,
    )
    result = run_backtest([e], sessions_for_one_symbol(), flat_cost_model(), base_config())
    assert result.trades[0].quantity == 500


# --- interface contract ------------------------------------------------------


def test_trade_and_result_contract():
    trade = Trade(
        "a",
        "X",
        DATE,
        "long",
        "r",
        pd.Timestamp(f"{DATE} 09:30", tz=IST),
        100.0,
        99.0,
        102.0,
        pd.Timestamp(f"{DATE} 09:31", tz=IST),
        100.0,
        "time_exit",
        0.0,
        0.0,
        0.0,
        500,
        0.0,
    )
    with pytest.raises(FrozenInstanceError):
        trade.quantity = 1
    expected = {
        "signal_id",
        "symbol",
        "date",
        "direction",
        "rule",
        "timestamp",
        "price",
        "stop",
        "target",
        "exit_timestamp",
        "exit_price",
        "exit_reason",
        "pnl_gross",
        "pnl_net",
        "r_multiple",
        "quantity",
        "fees",
    }
    assert set(trade.__dataclass_fields__) == expected
    result = BacktestResult([], pd.Series(dtype=float), pd.DataFrame(columns=["reason"]))
    assert isinstance(result.trades, list)
    assert isinstance(result.equity_curve, pd.Series)


def test_result_shapes_and_no_open_positions():
    result = run_backtest(
        [_entry(stop=99, target=102)], sessions_for_one_symbol(), flat_cost_model(), base_config()
    )
    assert len(result.trades) == 1
    assert "reason" in result.blocked_entries.columns
    assert result.blocked_entries.empty
    assert not result.equity_curve.empty
    assert np.isfinite(result.equity_curve.to_numpy(dtype=float)).all()


# --- exit fill discipline ----------------------------------------------------


def test_deferred_exit_fills_at_next_bar_open_not_signal_bar():
    # time_exit signals at 09:31; the fill must be 09:32's gapped open (95),
    # never the 09:31 bar's own open (100).
    sessions = {("X", DATE): _session(gap_time="09:32", gap_price=95.0)}
    result = run_backtest([_entry(stop=99, target=102)], sessions, flat_cost_model(), base_config())
    trade = result.trades[0]
    assert trade.exit_reason == "time_exit"
    assert trade.exit_price == 95.0
    assert trade.exit_timestamp == pd.Timestamp(f"{DATE} 09:32", tz=IST)
    assert trade.pnl_gross == pytest.approx((95.0 - 100.0) * 500)


def _declining_session() -> dict[tuple[str, str], pd.DataFrame]:
    """Flat 100 then a slow slide to 99: no 97 stop touch, but EMA/VWAP/ATR react."""
    index = pd.date_range(f"{DATE} 09:15", periods=375, freq="min", tz=IST)
    values = [100.0] * 200 + [99.0] * 175
    frame = pd.DataFrame(
        {
            "open": values,
            "high": [value + 0.1 for value in values],
            "low": [value - 0.1 for value in values],
            "close": values,
            "volume": 1000.0,
        },
        index=index,
    )
    return {("X", DATE): frame}


@pytest.mark.parametrize("variant", ["atr_stop", "ema_exit", "vwap_stop"])
def test_data_driven_exit_variant_differs_from_fixed_2r(variant: str) -> None:
    """Indicators must be present on engine bars or the variant is a silent no-op."""
    entry = _entry(stop=97.0, target=106.0)
    config = {**base_config(), "exit_spec": "fixed_2r"}
    baseline = run_backtest([entry], _declining_session(), flat_cost_model(), config)
    variant_config = {**base_config(), "exit_spec": variant}
    changed = run_backtest([entry], _declining_session(), flat_cost_model(), variant_config)
    assert len(baseline.trades) == len(changed.trades) == 1
    fixed_trade, variant_trade = baseline.trades[0], changed.trades[0]
    assert (variant_trade.exit_reason, variant_trade.exit_price) != (
        fixed_trade.exit_reason,
        fixed_trade.exit_price,
    )


def test_eod_square_off_with_no_exit_rule():
    config = {**base_config(), "exit_spec": {}}
    result = run_backtest(
        [_entry(stop=99, target=102)], sessions_for_one_symbol(), flat_cost_model(), config
    )
    trade = result.trades[0]
    assert trade.exit_reason == "eod"
    assert trade.exit_timestamp == pd.Timestamp(f"{DATE} 15:29", tz=IST)
    assert trade.exit_price == 100.0


# --- capital ledger and costs ------------------------------------------------


def test_max_positions_blocks_same_timestamp_entry():
    config = {**base_config(), "max_concurrent_positions": 1}
    sessions = {("X", DATE): _session(), ("Y", DATE): _session()}
    result = run_backtest(
        [_entry("a", "X", stop=99, target=102), _entry("b", "Y", stop=99, target=102)],
        sessions,
        flat_cost_model(),
        config,
    )
    assert len(result.trades) == 1
    assert (result.blocked_entries["reason"] == "max_positions").any()


def test_insufficient_capital_blocks_entry():
    config = {**base_config(), "capital": 100, "risk_per_trade_pct": 0.5}
    result = run_backtest(
        [_entry(stop=99, target=102)], sessions_for_one_symbol(), flat_cost_model(), config
    )
    assert result.trades == []
    assert (result.blocked_entries["reason"] == "capital").any()


def test_short_pnl_geometry_and_costs():
    model = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 0,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0,
                "slippage_bps": 0,
                "spread_bps": 0,
            }
        }
    )
    sessions = {("X", DATE): _session(gap_time="09:32", gap_price=90.0)}
    short = _entry(direction="short", price=100.0, stop=101.0, target=98.0)
    result = run_backtest([short], sessions, model, base_config())
    trade = result.trades[0]
    assert trade.quantity == 500
    assert trade.exit_price == 90.0
    assert trade.pnl_gross == pytest.approx((100.0 - 90.0) * 500)
    assert trade.pnl_net == pytest.approx(trade.pnl_gross)
    assert trade.r_multiple > 0


def test_costs_and_slippage_reduce_net_pnl_on_both_legs():
    rates = {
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
    model = CostModel.from_config({"costs": rates})
    result = run_backtest(
        [_entry(stop=99, target=102)], sessions_for_one_symbol(), model, base_config()
    )
    trade = result.trades[0]
    assert trade.pnl_gross == pytest.approx(0.0)  # raw entry and exit both 100
    assert trade.fees > 0
    assert trade.pnl_net < trade.pnl_gross  # adverse slippage on buy and sell legs
    assert trade.r_multiple < 0
