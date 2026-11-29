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

``cost_stress_test`` re-costs each recorded trade at a scaled friction level
with the pinned cost primitives: fills from ``slippage_price`` with
``slippage_bps``/``spread_bps`` multiplied by m, fees from ``trade_cost`` on
those same filled prices, and price P&L from the raw entry/exit prices at the
recorded quantity. At 1x this reproduces the engine's net P&L; at higher m it
matches a real engine re-cost at *fixed* quantity. It is not a fresh
``run_backtest`` call: a :class:`~research.src.backtest.BacktestResult` stores
only closed trades, an equity curve and blocked entries, so entry resizing
(the engine sizes from the slipped fill) and any daily-loss gate changes that
a full re-run could trigger cannot be reconstructed and are out of scope.

The gate's ``slippage_multiplier`` from config is the multiplier whose stress
row feeds ``acceptance_gate(doubled_slippage_expectancy=...)``: callers must
pass that row's expectancy (2x under the pinned config), never the 3x row.
"""

from __future__ import annotations

import math
from collections.abc import Mapping, Sequence
from dataclasses import replace
from functools import lru_cache
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml

from research.src.backtest import BacktestResult
from research.src.costs import CostModel, slippage_price, trade_cost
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


@lru_cache(maxsize=1)
def _config() -> dict[str, Any]:
    """Load the pinned pipeline config once (same pattern as Stage 1)."""
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _gate_multiplier() -> float:
    """The pinned ``gate.slippage_multiplier`` (2 in the committed config)."""
    return float(_config()["gate"]["slippage_multiplier"])


def _first_metric(metrics: Mapping[str, float | int], *keys: str) -> object:
    """First present key, so both report and raw metrics vocabularies work."""
    for key in keys:
        if key in metrics:
            return metrics[key]
    return None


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

    ``oos_metrics`` accepts either the report spelling (``oos_trades``,
    ``max_drawdown_pct``) or the raw :func:`~research.src.metrics.compute_metrics`
    spelling (``total_trades``, ``max_drawdown``); ``profit_factor`` is the same
    in both. The drawdown value is already a percent -- see module docstring --
    and the report spelling wins if both are supplied. ``ci_low`` is the lower
    bound of the 95% confidence interval on OOS expectancy -- it must be
    strictly greater than zero, so the interval excludes zero.
    ``doubled_slippage_expectancy`` must be the expectancy from the
    ``gate.slippage_multiplier`` row of :func:`cost_stress_test` (2x under the
    pinned config) and must also be strictly positive. Thresholds come from
    ``config["gate"]``: ``min_oos_trades``, ``min_profit_factor`` and
    ``max_drawdown_pct``.

    Returns ``(passed, failed_reasons)``; an empty reason list means all five
    conditions hold. Missing/NaN inputs fail the corresponding condition, while
    an infinite profit factor (no losing trades) is accepted.
    """
    gate = _config()["gate"]
    min_trades = int(gate["min_oos_trades"])
    min_profit_factor = float(gate["min_profit_factor"])
    max_drawdown = float(gate["max_drawdown_pct"])

    multiplier = _gate_multiplier()
    trades = _as_float(_first_metric(oos_metrics, "oos_trades", "total_trades"))
    profit_factor = _as_float(oos_metrics.get("profit_factor"))
    drawdown = _as_float(_first_metric(oos_metrics, "max_drawdown_pct", "max_drawdown"))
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
        reasons.append(f"doubled slippage ({multiplier:g}x) expectancy {doubled} is not positive")
    return not reasons, reasons


def parameter_sensitivity(results_by_params: Mapping[str, BacktestResult]) -> pd.DataFrame:
    """OOS metrics for each pre-declared parameter level, with fragility flags.

    Each value must already be a *validation/OOS-only* ``BacktestResult`` for
    one parameter level; the mapping key is that level's label. Metrics are
    taken verbatim from :func:`~research.src.metrics.compute_metrics`, including
    the explicit ``max_drawdown`` (percent) -> ``max_drawdown_pct`` rename.

    ``dominance_share`` is a level's positive **profit contribution**
    (``expectancy * total_trades``, in rupees) divided by the sum of positive
    contributions across all levels. A level is ``fragile`` when it holds more
    than half of that total: the edge then rests on one parameter level rather
    than a robust surface. Any ``True`` in the column means the parameter sweep
    is fragile; balanced levels with equal contributions are not flagged.
    Levels with zero/negative contribution make no profit and cannot be flagged.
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

    expectancy = pd.to_numeric(frame["expectancy"], errors="coerce").fillna(0.0)
    trades = pd.to_numeric(frame["total_trades"], errors="coerce").fillna(0.0)
    contribution = (expectancy * trades).clip(lower=0.0)
    total_positive = float(contribution.sum())
    if total_positive > 0:
        share = contribution / total_positive
        frame["dominance_share"] = share
        frame["fragile"] = share > DOMINANCE_THRESHOLD
    return frame


def cost_stress_test(
    result: BacktestResult, multipliers: Sequence[float] | None = None
) -> pd.DataFrame:
    """Net expectancy with slippage+spread scaled by each multiplier.

    Rows follow the caller's multiplier order. Passing ``None`` uses the pinned
    ``(1.0, gate.slippage_multiplier, 3.0)`` row set; an explicit sequence keeps
    the brief's 1x/2x/3x behaviour. Fills come from ``slippage_price`` with the
    slippage/spread rates multiplied by m, and fees are recomputed by
    ``trade_cost`` on those filled prices (not held at their recorded 1x
    values). At 1x the re-cost reproduces the engine's net P&L on real output;
    quantity is held fixed, and the module docstring states what a full
    ``run_backtest`` replay would additionally change.
    """
    model = CostModel.from_config(_config())
    values = (1.0, _gate_multiplier(), 3.0) if multipliers is None else multipliers

    rows: list[dict[str, float]] = []
    for multiplier in values:
        scaled = float(multiplier)
        stressed = replace(
            model,
            slippage_bps=model.slippage_bps * scaled,
            spread_bps=model.spread_bps * scaled,
        )
        nets: list[float] = []
        for trade in result.trades:
            short = str(trade.direction).lower() == "short"
            entry_side = "sell" if short else "buy"
            exit_side = "buy" if short else "sell"
            quantity = int(trade.quantity)
            entry_fill = slippage_price(stressed, float(trade.price), entry_side)
            exit_fill = slippage_price(stressed, float(trade.exit_price), exit_side)
            price_pnl = (
                (entry_fill - exit_fill) * quantity
                if short
                else (exit_fill - entry_fill) * quantity
            )
            fees = trade_cost(stressed, entry_side, entry_fill, quantity) + trade_cost(
                stressed, exit_side, exit_fill, quantity
            )
            nets.append(price_pnl - fees)
        expectancy = float(np.mean(nets)) if nets else math.nan
        rows.append({"multiplier": scaled, "expectancy": expectancy})
    return pd.DataFrame(rows, columns=list(STRESS_COLUMNS))
