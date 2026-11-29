"""Chronological validation, walk-forward folds and the out-of-sample gate.

Everything here is driven by the pinned ``research/config/pipeline.yaml``: the
60/20/20 date splits, the gate thresholds and the slippage/spread model
assumptions are read from that file, never retuned in code.

Mapping from :func:`research.src.metrics.compute_metrics` to the OOS report and
gate vocabulary (explicit because the key names differ and the units must not):

* ``oos_trades`` <- ``metrics["total_trades"]``
* ``profit_factor`` <- ``metrics["profit_factor"]``
* ``max_drawdown_pct`` <- ``metrics["max_drawdown"]`` -- **already a percent** in
  Task 10; do not multiply by 100 again.

``cost_stress_test`` re-costs the *recorded* trades at higher execution friction.
It is an analytic re-cost, not a fresh call to ``run_backtest``: a
:class:`~research.src.backtest.BacktestResult` stores only closed trades, an
equity curve and blocked entries, so the original entries, sessions, capital
ledger and daily-loss state cannot be reconstructed. For multiplicative
slippage, the exact per-trade friction drag at 1x is
``factor * (|entry_price| + |exit_price|) * quantity`` with
``factor = (slippage_bps + spread_bps) / 10000``. For engine output,
``pnl_net(1x) = pnl_gross - drag - fees`` (``fees`` being the recorded 1x
charges), so anchoring on the recorded ``pnl_net`` and subtracting only the
*incremental* drag, ``pnl_net(m) = pnl_net(1x) - (m - 1) * drag``, is identical
on real results and exact at 1x for any ``BacktestResult``. Scaling only that
drag isolates execution-friction sensitivity at *fixed* quantity and fixed
fees. A true re-run would also resize positions
(the engine sizes from the slipped fill) and could change daily-loss blocks;
those second-order effects are out of scope here and must not be claimed.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from research.src.backtest import BacktestResult
from research.src.metrics import compute_metrics

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline.yaml"
DATE_COLUMN = "date"
SPLIT_KEYS: tuple[str, str, str] = ("research", "validation", "oos")
STRESS_COLUMNS: tuple[str, ...] = ("multiplier", "expectancy")
SENSITIVITY_COLUMNS: tuple[str, ...] = (
    "params",
    "total_trades",
    "expectancy",
    "profit_factor",
    "max_drawdown_pct",
    "dominance_share",
    "fragile",
)
DOMINANCE_THRESHOLD = 0.5
BPS_DENOMINATOR = 10_000.0


@lru_cache(maxsize=1)
def _config() -> dict[str, Any]:
    """Load the pinned pipeline config once (same pattern as Stage 1)."""
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _as_float(value: object) -> float:
    """Coerce a metric to float; missing or non-numeric values become NaN."""
    if value is None:
        return math.nan
    try:
        return float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return math.nan


def split_by_date(
    df: pd.DataFrame, fractions: tuple[float, float, float] = (0.6, 0.2, 0.2)
) -> dict[str, pd.DataFrame]:
    """Partition rows into research / validation / OOS by signal date.

    The split is made on the sorted **unique** values of ``df["date"]`` so all
    rows of a date stay together and no date is shared between partitions. With
    ``n`` unique dates the first boundary is ``floor(n * f_research)``, the
    second is ``floor(n * (f_research + f_validation))`` and OOS takes the
    remainder, which keeps the three fractions exact up to integer rounding.
    Row order, index and columns are preserved within each returned frame.
    """
    shares = tuple(float(value) for value in fractions)
    if len(shares) != 3 or any(not math.isfinite(s) or s <= 0 for s in shares):
        raise ValueError(f"fractions must be three positive finite numbers, got {fractions!r}")
    if not math.isclose(sum(shares), 1.0, rel_tol=0.0, abs_tol=1e-9):
        raise ValueError(f"fractions must sum to 1.0, got {fractions!r}")
    if DATE_COLUMN not in df.columns:
        raise ValueError(f"dataframe must have a {DATE_COLUMN!r} column")
    if df[DATE_COLUMN].isna().any():
        raise ValueError(f"{DATE_COLUMN!r} column contains null values")

    dates = sorted(df[DATE_COLUMN].unique())
    boundaries = [0]
    running = 0.0
    for share in shares[:-1]:
        running += share
        # Epsilon guards float accumulation (e.g. 0.6 + 0.2) at exact boundaries.
        boundaries.append(max(boundaries[-1], min(int(len(dates) * running + 1e-9), len(dates))))
    boundaries.append(len(dates))

    partitions = {}
    for key, start, stop in zip(SPLIT_KEYS, boundaries[:-1], boundaries[1:], strict=True):
        selected = set(dates[start:stop])
        partitions[key] = df.loc[df[DATE_COLUMN].isin(selected)].copy()
    return partitions


def walk_forward_splits(
    dates: Sequence[str], train_days: int, test_days: int
) -> list[tuple[list[str], list[str]]]:
    """Rolling folds with strictly non-overlapping test windows.

    Dates are sorted before folding. Each fold trains on ``train_days`` dates
    immediately preceding a ``test_days`` window; the next fold advances by
    exactly ``test_days``, so a date is never used in two test windows (it may
    reappear in later training windows, which is the point of walk-forward).
    An incomplete trailing window is dropped rather than shortened.
    """
    train_n = int(train_days)
    test_n = int(test_days)
    if train_n <= 0 or test_n <= 0:
        raise ValueError(
            f"train_days and test_days must be positive, got ({train_days}, {test_days})"
        )

    ordered = sorted(str(date) for date in dates)
    folds: list[tuple[list[str], list[str]]] = []
    start = 0
    while start + train_n + test_n <= len(ordered):
        train = ordered[start : start + train_n]
        test = ordered[start + train_n : start + train_n + test_n]
        folds.append((train, test))
        start += test_n
    return folds


def acceptance_gate(
    oos_metrics: Mapping[str, float | int], ci_low: float, doubled_slippage_expectancy: float
) -> tuple[bool, list[str]]:
    """Apply the five pinned OOS acceptance conditions.

    ``oos_metrics`` uses the report keys ``oos_trades``, ``profit_factor`` and
    ``max_drawdown_pct`` (percent, already converted by the caller: see module
    docstring). ``ci_low`` is the lower bound of the 95% confidence interval on
    OOS expectancy -- it must be strictly greater than zero, so the interval
    excludes zero. ``doubled_slippage_expectancy`` is the net expectancy after
    doubling slippage/spread and must also be strictly positive. Thresholds come
    from ``config["gate"]``: ``min_oos_trades``, ``min_profit_factor`` and
    ``max_drawdown_pct``. The multiplier itself is consumed by
    :func:`cost_stress_test`, not re-applied here.

    Returns ``(passed, failed_reasons)``; an empty reason list means all five
    conditions hold. Missing/NaN inputs fail the corresponding condition, while
    an infinite profit factor (no losing trades) is accepted.
    """
    gate = _config()["gate"]
    min_trades = int(gate["min_oos_trades"])
    min_profit_factor = float(gate["min_profit_factor"])
    max_drawdown = float(gate["max_drawdown_pct"])

    trades = _as_float(oos_metrics.get("oos_trades"))
    profit_factor = _as_float(oos_metrics.get("profit_factor"))
    drawdown = _as_float(oos_metrics.get("max_drawdown_pct"))
    ci = _as_float(ci_low)
    doubled = _as_float(doubled_slippage_expectancy)

    reasons: list[str] = []
    if math.isnan(trades) or trades < min_trades:
        reasons.append(f"OOS trades {trades} < {min_trades} required")
    if math.isnan(profit_factor) or profit_factor < min_profit_factor:
        reasons.append(f"OOS profit factor {profit_factor} < {min_profit_factor} required")
    if math.isnan(drawdown) or drawdown > max_drawdown:
        reasons.append(f"OOS max drawdown {drawdown}% > {max_drawdown}% allowed")
    if not math.isfinite(ci) or ci <= 0.0:
        reasons.append(f"95% CI on expectancy includes zero (ci_low={ci})")
    if not math.isfinite(doubled) or doubled <= 0.0:
        reasons.append(f"expectancy with doubled slippage {doubled} is not positive")
    return not reasons, reasons


def parameter_sensitivity(results_by_params: Mapping[str, BacktestResult]) -> pd.DataFrame:
    """OOS metrics for each pre-declared parameter level, with fragility flags.

    Each value must already be a *validation/OOS-only* ``BacktestResult`` for
    one parameter level; the mapping key is that level's label. Metrics are
    taken verbatim from :func:`~research.src.metrics.compute_metrics`, including
    the explicit ``max_drawdown`` (percent) -> ``max_drawdown_pct`` rename.

    ``dominance_share`` is a level's positive expectancy divided by the sum of
    positive expectancies across all levels. A level is ``fragile`` when it
    holds more than half of that total: the edge then rests on one parameter
    level rather than a robust surface. Any ``True`` in the column means the
    parameter sweep is fragile; balanced levels with equal positive expectancy
    are not flagged. Levels with zero/negative expectancy contribute no profit
    and can never be flagged.
    """
    rows: list[dict[str, Any]] = []
    for params, result in results_by_params.items():
        metrics = compute_metrics(result)
        rows.append(
            {
                "params": str(params),
                "total_trades": metrics["total_trades"],
                "expectancy": metrics["expectancy"],
                "profit_factor": metrics["profit_factor"],
                "max_drawdown_pct": metrics["max_drawdown"],
                "dominance_share": math.nan,
                "fragile": False,
            }
        )
    frame = pd.DataFrame(rows, columns=list(SENSITIVITY_COLUMNS))
    if frame.empty:
        return frame

    expectancy = pd.to_numeric(frame["expectancy"], errors="coerce").fillna(0.0).clip(lower=0.0)
    total_positive = float(expectancy.sum())
    if total_positive > 0:
        share = expectancy / total_positive
        frame["dominance_share"] = share
        frame["fragile"] = share > DOMINANCE_THRESHOLD
    return frame


def cost_stress_test(result: BacktestResult, multipliers: Sequence[float]) -> pd.DataFrame:
    """Net expectancy with slippage+spread scaled by each multiplier.

    Rows are in the caller's multiplier order (typically 1x, 2x, 3x, with 2x
    being the gate's ``slippage_multiplier``). The 1x row equals the base
    ``compute_metrics(result)["expectancy"]`` exactly. See the module docstring
    for why this is an analytic re-cost at fixed quantity/fees rather than a
    full ``run_backtest`` replay, and what that does not capture.
    """
    costs = _config()["costs"]
    factor = (float(costs["slippage_bps"]) + float(costs["spread_bps"])) / BPS_DENOMINATOR

    base_net = np.asarray([float(trade.pnl_net) for trade in result.trades], dtype=float)
    drag = np.asarray(
        [
            factor
            * (abs(float(trade.price)) + abs(float(trade.exit_price)))
            * abs(int(trade.quantity))
            for trade in result.trades
        ],
        dtype=float,
    )

    rows: list[dict[str, float]] = []
    for multiplier in multipliers:
        scaled = float(multiplier)
        expectancy = float(np.mean(base_net - (scaled - 1.0) * drag)) if len(base_net) else math.nan
        rows.append({"multiplier": scaled, "expectancy": expectancy})
    return pd.DataFrame(rows, columns=list(STRESS_COLUMNS))
