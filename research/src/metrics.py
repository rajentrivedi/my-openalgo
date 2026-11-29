"""Net-of-cost performance metrics and per-symbol rankings.

Every monetary metric is computed from :attr:`~research.src.backtest.Trade.pnl_net`
(the P&L after brokerage, taxes, fees and adverse slippage on both legs), never
from ``pnl_gross``. Return and drawdown figures are percentages; ``win_rate``,
``exposure`` and the Wilson interval bounds are fractions in ``[0, 1]``.

A result with no trades yields a dictionary with the same keys and ``None``
values so callers can compare key sets unconditionally. A zero-loss profit
factor is ``inf`` rather than a crash or a silently capped number. Because a
:class:`~research.src.backtest.Trade` records only entry and exit prices, the
per-symbol MFE/MAE figures are *realised* favourable/adverse excursions from
entry to exit (a lower bound on true intraday extremes), in percent of price.

There is no opening-capital mark in a Task 9 equity curve, so capital is
reconstructed as ``curve.iloc[-1] - sum(pnl_net)`` and used as the base for
returns, drawdown peaks and capital utilisation.
"""

from __future__ import annotations

import math
from collections import defaultdict
from collections.abc import Sequence

import numpy as np
import pandas as pd

from research.src.backtest import BacktestResult, Trade

TRADING_DAYS_PER_YEAR = 252
WILSON_Z = 1.96

METRIC_KEYS: tuple[str, ...] = (
    "total_trades",
    "winning_trades",
    "losing_trades",
    "win_rate",
    "avg_win",
    "avg_loss",
    "avg_r",
    "expectancy",
    "profit_factor",
    "net_return",
    "max_drawdown",
    "avg_daily_return",
    "best_day",
    "worst_day",
    "max_consecutive_losses",
    "sharpe",
    "exposure",
    "capital_utilisation",
)

RANKING_COLUMNS: tuple[str, ...] = (
    "symbol",
    "rank",
    "status",
    "signals",
    "continuation_rate",
    "avg_return",
    "mfe",
    "mae",
    "win_rate",
    "expectancy",
    "profit_factor",
    "drawdown",
    "wilson_low",
    "wilson_high",
)


def _profit_factor(net: np.ndarray) -> float:
    """Gross net profit divided by gross net loss; no losers means ``inf``."""
    wins = net[net > 0]
    losses = net[net < 0]
    if losses.size == 0:
        return math.inf
    gross_loss = float(-losses.sum())
    return float(wins.sum()) / gross_loss if gross_loss > 0 else 0.0


def _realised_pnl(trades: Sequence[Trade]) -> float:
    """Sum of net P&L across closed trades, with stable floating-point addition."""
    return math.fsum(float(trade.pnl_net) for trade in trades)


def _opening_capital(curve: pd.Series, trades: Sequence[Trade]) -> float:
    """Reconstruct opening capital from the final cash mark of the curve.

    Task 9 emits no opening-capital mark: ``curve.iloc[0]`` is the first bar's
    mark-to-market and can also include entry fees. Its ledger invariant is
    ``ending equity == capital + sum(pnl_net)`` once every position is squared
    off, so subtracting realised net P&L from the final mark recovers capital.
    Returns NaN when the curve cannot supply that final mark.
    """
    if curve.empty or not isinstance(curve.index, pd.DatetimeIndex):
        return math.nan
    opening = float(curve.iloc[-1]) - _realised_pnl(trades)
    return opening if math.isfinite(opening) and opening > 0 else math.nan


def _daily_returns(curve: pd.Series, opening: float) -> pd.Series:
    """Fractional returns of end-of-day equity, first day measured from ``opening``."""
    closes = curve.groupby(curve.index.normalize()).last().astype(float)
    if closes.empty:
        return pd.Series(dtype=float)
    previous = closes.shift(1)
    previous.iloc[0] = opening
    returns = closes / previous - 1.0
    return returns.replace([np.inf, -np.inf], np.nan).dropna()


def _occupancy(curve: pd.Series, trades: Sequence[Trade]) -> tuple[float, float]:
    """Bar-level exposure fraction and peak deployed notional as a fraction."""
    index = curve.index
    count = len(index)
    delta_count = np.zeros(count + 1, dtype=np.int64)
    delta_notional = np.zeros(count + 1, dtype=float)
    for trade in trades:
        start = int(index.searchsorted(trade.timestamp, side="left"))
        end = int(index.searchsorted(trade.exit_timestamp, side="right"))
        if start >= end:
            continue
        delta_count[start] += 1
        delta_count[end] -= 1
        notional = abs(float(trade.price) * int(trade.quantity))
        delta_notional[start] += notional
        delta_notional[end] -= notional
    if count == 0:
        return 0.0, 0.0
    open_bars = np.cumsum(delta_count)[:-1]
    peak_notional = float(np.max(np.cumsum(delta_notional)[:-1]))
    return float(np.mean(open_bars > 0)), peak_notional


def compute_metrics(result: BacktestResult) -> dict[str, float | int]:
    """Summarise a backtest from net P&L and its marked equity curve.

    See :data:`METRIC_KEYS` for the exact key set. Returns/drawdowns are percent,
    win rate/exposure are fractions, and expectancy/avg win/avg loss are rupees.
    All values are ``None`` when ``result.trades`` is empty.
    """
    metrics: dict[str, float | int] = dict.fromkeys(METRIC_KEYS)
    trades = list(result.trades)
    if not trades:
        return metrics

    net = np.asarray([float(trade.pnl_net) for trade in trades], dtype=float)
    r_values = np.asarray([float(trade.r_multiple) for trade in trades], dtype=float)
    wins = net[net > 0]
    losses = net[net < 0]
    total = len(net)

    streak = 0
    longest = 0
    for trade in sorted(trades, key=lambda item: (item.exit_timestamp, item.signal_id)):
        if trade.pnl_net < 0:
            streak += 1
            longest = max(longest, streak)
        else:
            streak = 0

    metrics.update(
        {
            "total_trades": total,
            "winning_trades": int(wins.size),
            "losing_trades": int(losses.size),
            "win_rate": float(wins.size) / total,
            "avg_win": float(wins.mean()) if wins.size else 0.0,
            "avg_loss": float(losses.mean()) if losses.size else 0.0,
            "avg_r": float(r_values.mean()) if r_values.size else 0.0,
            "expectancy": float(net.mean()),
            "profit_factor": _profit_factor(net),
            "max_consecutive_losses": longest,
        }
    )

    curve = result.equity_curve
    opening = _opening_capital(curve, trades)
    if not math.isfinite(opening):
        return metrics

    daily = _daily_returns(curve, opening)
    levels = np.concatenate(([opening], curve.to_numpy(dtype=float)))
    peaks = np.maximum.accumulate(levels)[1:]
    denominators = np.where(peaks > 0, peaks, np.nan)
    depths = (peaks - curve.to_numpy(dtype=float)) / denominators
    finite = np.isfinite(depths)
    max_drawdown = float(np.max(depths[finite])) * 100 if finite.any() else 0.0

    metrics["net_return"] = _realised_pnl(trades) / opening * 100
    metrics["max_drawdown"] = max(0.0, max_drawdown)
    if not daily.empty:
        mean_daily = float(daily.mean())
        std_daily = float(daily.std(ddof=1)) if len(daily) > 1 else 0.0
        metrics["avg_daily_return"] = mean_daily * 100
        metrics["best_day"] = float(daily.max()) * 100
        metrics["worst_day"] = float(daily.min()) * 100
        metrics["sharpe"] = (
            mean_daily / std_daily * math.sqrt(TRADING_DAYS_PER_YEAR) if std_daily > 0 else 0.0
        )

    exposure, peak_notional = _occupancy(curve, trades)
    metrics["exposure"] = exposure
    metrics["capital_utilisation"] = peak_notional / opening * 100
    return metrics


def _wilson_interval(wins: int, total: int) -> tuple[float, float]:
    """Wilson score interval at 95% confidence for a binomial proportion."""
    if total <= 0:
        return math.nan, math.nan
    proportion = wins / total
    z_squared = WILSON_Z**2
    denominator = 1.0 + z_squared / total
    centre = (proportion + z_squared / (2 * total)) / denominator
    margin = (
        WILSON_Z
        * math.sqrt(proportion * (1 - proportion) / total + z_squared / (4 * total**2))
        / denominator
    )
    return max(0.0, centre - margin), min(1.0, centre + margin)


def _symbol_drawdown(net: np.ndarray, opening: float) -> float:
    """Peak-to-trough drop of cumulative net P&L, in percent of opening capital.

    The peak is seeded with the starting level so an all-losing symbol reports
    its drop from the opening balance rather than a spurious zero.
    """
    if net.size == 0:
        return 0.0
    cumulative = np.cumsum(net)
    if math.isfinite(opening) and opening > 0:
        equity = opening + cumulative
        levels = np.concatenate(([opening], equity))
        peaks = np.maximum.accumulate(levels)[1:]
        depths = (peaks - equity) / np.where(peaks > 0, peaks, np.nan)
    else:
        levels = np.concatenate(([0.0], cumulative))
        peaks = np.maximum.accumulate(levels)[1:]
        depths = (peaks - cumulative) / np.where(peaks > 0, peaks, np.nan)
    finite = np.isfinite(depths)
    return max(0.0, float(np.max(depths[finite])) * 100) if finite.any() else 0.0


def stock_ranking(result: BacktestResult, min_trades: int = 10) -> pd.DataFrame:
    """Rank symbols by mean net P&L per trade.

    Symbols with fewer than ``min_trades`` signals are kept with status
    ``insufficient_sample`` and a null rank. Ranked rows are ordered by
    expectancy descending and carry a Wilson 95% interval on their win rate.
    """
    grouped: dict[str, list[Trade]] = defaultdict(list)
    for trade in result.trades:
        grouped[str(trade.symbol)].append(trade)
    if not grouped:
        return pd.DataFrame(columns=list(RANKING_COLUMNS))

    opening = _opening_capital(result.equity_curve, result.trades)
    rows: list[dict[str, float | int | str]] = []
    for symbol, trades in grouped.items():
        net = np.asarray([float(trade.pnl_net) for trade in trades], dtype=float)
        wins = net[net > 0]
        total = len(net)
        win_rate = float(wins.size) / total
        wilson_low, wilson_high = _wilson_interval(int(wins.size), total)

        favourable = []
        returns = []
        for trade in trades:
            price = abs(float(trade.price))
            direction = -1.0 if str(trade.direction).lower() == "short" else 1.0
            move = direction * (float(trade.exit_price) - float(trade.price))
            favourable.append(move / price * 100 if price > 0 else 0.0)
            notional = price * abs(int(trade.quantity))
            returns.append(float(trade.pnl_net) / notional * 100 if notional > 0 else 0.0)
        favourable_array = np.asarray(favourable, dtype=float)

        sufficient = total >= min_trades
        rows.append(
            {
                "symbol": symbol,
                "rank": np.nan,  # assigned after sorting the sufficient rows
                "status": "ranked" if sufficient else "insufficient_sample",
                "signals": total,
                "continuation_rate": float(np.mean(favourable_array > 0)),
                "avg_return": float(np.mean(returns)),
                "mfe": float(np.mean(np.maximum(favourable_array, 0.0))),
                "mae": float(np.mean(np.maximum(-favourable_array, 0.0))),
                "win_rate": win_rate,
                "expectancy": float(net.mean()),
                "profit_factor": _profit_factor(net),
                "drawdown": _symbol_drawdown(net, opening),
                "wilson_low": wilson_low,
                "wilson_high": wilson_high,
            }
        )

    ranking = pd.DataFrame(rows, columns=list(RANKING_COLUMNS))
    ranked = ranking.loc[ranking["status"] == "ranked"].sort_values(
        ["expectancy", "symbol"], ascending=[False, True], kind="stable"
    )
    ranked["rank"] = np.arange(1, len(ranked) + 1, dtype=float)
    insufficient = ranking.loc[ranking["status"] != "ranked"].sort_values("symbol", kind="stable")
    return pd.concat([ranked, insufficient], ignore_index=True)[list(RANKING_COLUMNS)]
