"""Deterministic intraday exit rules.

``evaluate_exit`` inspects one bar of a session and returns the first exit that
would be triggered on that bar, or ``None``. Stops and targets are filled at
their trigger price inside the bar; when both are touched by the same bar the
stop wins (the conservative ordering mandated by the research plan). The EOD
exit is filled at the 15:29 close.

The single-bar, three-argument signature cannot see the next bar's open, so
time, EMA and VWAP exits are *signals*, not fills: ``evaluate_exit`` returns an
``ExitEvent`` with ``price=float('nan')`` and the signal bar's timestamp. The NaN
price is an explicit "fill deferred to engine" marker — the caller must evaluate
on the signal bar and fill at the NEXT bar's open, never at the signal bar's own
open (which would be look-ahead).

Bars carry no state, so a trailing stop is anchored on the current close and may
only tighten the inherited stop, never widen it. ``stop_pct`` is an explicit
percentage stop that replaces the inherited ``Entry.stop``; ``atr_period`` and
``atr_mult`` likewise replace it with ``price ± atr_mult × atr<period>`` from
the bar. All other
stop variants (opening-range opposite side, previous candle, VWAP) are expressed
by the stop level carried on the ``Entry`` and selected by the caller's preset.

No fill is produced before the entry timestamp, on a different session date, or
with costs or slippage — Task 9 applies those to the raw prices returned here.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from research.src.entries import Entry

EOD_MINUTE = 15 * 60 + 29
_NAN = float("nan")


@dataclass(frozen=True)
class ExitEvent:
    """One exit fill: reason, raw fill price and fill timestamp."""

    reason: str
    price: float
    timestamp: pd.Timestamp


def _finite(value: Any) -> float:
    """Return ``value`` as a float, or NaN for missing/non-finite inputs."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return _NAN
    return number if np.isfinite(number) else _NAN


def _bar_timestamp(bar: pd.Series) -> pd.Timestamp | None:
    """Read the bar's timestamp from its index label or a timestamp column."""
    if isinstance(bar.name, pd.Timestamp):
        return bar.name
    for key in ("timestamp", "time"):
        value = bar.get(key)
        if isinstance(value, pd.Timestamp):
            return value
    return None


def _is_short(entry: Entry) -> bool:
    return str(entry.direction).lower() == "short"


def _risk(entry: Entry) -> float:
    return abs(_finite(entry.price) - _finite(entry.stop))


def _stop_level(entry: Entry, bar: pd.Series, spec: Mapping[str, Any]) -> float:
    """Inherited stop, replaced by the ATR-based level or ``stop_pct`` when given.

    The ATR preset replaces the inherited stop with ``entry price ± atr_mult ×
    atr`` rather than only accepting a wider level. Entries derive their stop
    from 15-minute ATR while the engine reads 1-minute ATR, so a "only tighten"
    comparison would silently leave the preset identical to ``fixed_2r``.
    """
    short = _is_short(entry)
    stop = _finite(entry.stop)
    price = _finite(entry.price)

    period = spec.get("atr_period")
    multiple = _finite(spec.get("atr_mult"))
    if period is not None and np.isfinite(multiple) and multiple > 0 and np.isfinite(price):
        column = f"atr{int(period)}"
        atr = _finite(bar.get(column, bar.get("atr")))
        if np.isfinite(atr) and atr > 0:
            candidate = price + multiple * atr if short else price - multiple * atr
            if np.isfinite(candidate):
                stop = candidate

    pct = _finite(spec.get("stop_pct"))
    if np.isfinite(pct) and pct != 0 and np.isfinite(price):
        candidate = price * (1.0 + pct / 100.0) if short else price * (1.0 - pct / 100.0)
        if np.isfinite(candidate):
            stop = candidate
    return stop


def _target_level(entry: Entry, spec: Mapping[str, Any], risk: float) -> float:
    """Entry target, re-expressed as ``target_r`` R multiples when requested."""
    target = _finite(entry.target)
    multiple = _finite(spec.get("target_r"))
    price = _finite(entry.price)
    if (
        np.isfinite(multiple)
        and multiple > 0
        and np.isfinite(risk)
        and risk > 0
        and np.isfinite(price)
    ):
        candidate = price - multiple * risk if _is_short(entry) else price + multiple * risk
        if np.isfinite(candidate):
            target = candidate
    return target


def _trail_level(entry: Entry, spec: Mapping[str, Any], risk: float, close: float) -> float:
    """Close-anchored trailing stop; NaN when the spec has no trailing rule."""
    multiple = _finite(spec.get("trailing_r"))
    if not (
        np.isfinite(multiple)
        and multiple > 0
        and np.isfinite(risk)
        and risk > 0
        and np.isfinite(close)
    ):
        return _NAN
    return close + multiple * risk if _is_short(entry) else close - multiple * risk


def _vwap_loss(entry: Entry, bar: pd.Series, spec: Mapping[str, Any]) -> bool:
    """True when price is on the losing side of both VWAP and the entry.

    ``True`` enables the exit with no minimum loss; a positive number is a
    minimum loss percent; ``False``/``None`` disables the exit. A bare boolean
    is never coerced to the numeric threshold 1.0.
    """
    raw = spec.get("vwap_loss_exit")
    if raw is False or raw is None:
        return False
    if isinstance(raw, bool):
        threshold = 0.0
    else:
        threshold = _finite(raw)
        if not np.isfinite(threshold) or threshold <= 0:
            threshold = 0.0
    vwap = _finite(bar.get("vwap"))
    close = _finite(bar.get("close"))
    price = _finite(entry.price)
    if not (np.isfinite(vwap) and np.isfinite(close) and np.isfinite(price) and price != 0):
        return False

    if _is_short(entry):
        if not (close > price and close > vwap):
            return False
        loss_pct = (close - price) / abs(price) * 100.0
    else:
        if not (close < price and close < vwap):
            return False
        loss_pct = (price - close) / abs(price) * 100.0

    return loss_pct >= threshold


def evaluate_exit(entry: Entry, bar: pd.Series, spec: Mapping[str, Any]) -> ExitEvent | None:
    """Return the exit triggered on ``bar`` for ``entry`` under ``spec``.

    ``bar`` is a single tz-aware OHLCV row (a timestamp column is also accepted).
    Stops/targets fill at their trigger price, stop first on a same-bar touch;
    EOD fills at this bar's 15:29 close. Time/EMA/VWAP exits carry a NaN price:
    the caller fills them at the NEXT bar's open, never at this bar's open.
    """
    if entry is None or bar is None or spec is None:
        return None

    short = _is_short(entry)
    bar_time = _bar_timestamp(bar)
    if bar_time is not None:
        try:
            session_date = pd.Timestamp(entry.date).date()
        except (TypeError, ValueError):
            session_date = entry.timestamp.date()
        if bar_time.date() != session_date or bar_time < entry.timestamp:
            return None
    timestamp = bar_time if bar_time is not None else entry.timestamp

    high = _finite(bar.get("high"))
    low = _finite(bar.get("low"))
    close = _finite(bar.get("close"))
    risk = _risk(entry)

    stop = _stop_level(entry, bar, spec)
    target = _target_level(entry, spec, risk)
    trail = _trail_level(entry, spec, risk, close)
    if np.isfinite(trail) and np.isfinite(stop):
        if (short and trail < stop) or (not short and trail > stop):
            reason = "trailing_stop"
            stop = trail
        else:
            reason = "stop"
    else:
        reason = "stop"

    price: float = _NAN
    hit = False
    deferred = False
    has_range = np.isfinite(high) and np.isfinite(low)
    if (
        np.isfinite(stop)
        and has_range
        and ((short and high >= stop) or (not short and low <= stop))
    ):
        hit, price = True, stop
    elif (
        np.isfinite(target)
        and has_range
        and ((short and low <= target) or (not short and high >= target))
    ):
        hit, price, reason = True, target, "target"

    if not hit:
        # EOD square-off takes precedence over the other time-driven exits.
        if spec.get("eod_exit") and bar_time is not None:
            minute = bar_time.hour * 60 + bar_time.minute
            if minute >= EOD_MINUTE and np.isfinite(close):
                hit, price, reason = True, close, "eod"

        if not hit:
            minutes = _finite(spec.get("time_exit"))
            if (
                np.isfinite(minutes)
                and minutes > 0
                and bar_time is not None
                and bar_time >= entry.timestamp + pd.Timedelta(minutes=minutes)
            ):
                hit, reason, deferred = True, "time_exit", True

        if not hit:
            period = spec.get("ema_exit_period")
            if period is not None:
                ema = _finite(bar.get(f"ema{int(period)}"))
                crossed = (short and np.isfinite(close) and close > ema) or (
                    not short and np.isfinite(close) and close < ema
                )
                if np.isfinite(ema) and crossed:
                    hit, reason, deferred = True, "ema_exit", True

        if not hit and _vwap_loss(entry, bar, spec):
            hit, reason, deferred = True, "vwap_exit", True

    if not hit:
        return None
    return ExitEvent(reason=reason, price=_NAN if deferred else float(price), timestamp=timestamp)


class _ExitSpecs(dict[str, Mapping[str, Any]]):
    """Fixed preset map with tolerant lookup for common spelling variants."""

    _ALIASES = {
        "fixed_1.5r": "fixed_1_5r",
        "fixed_1p5r": "fixed_1_5r",
        "fixed_2.5r": "fixed_2_5r",
        "fixed_2p5r": "fixed_2_5r",
        "orb_stop": "orb_opposite_stop",
        "opening_range_stop": "orb_opposite_stop",
        "prev_candle_stop": "previous_candle_stop",
        "trailing": "trailing_stop",
        "ema": "ema_exit",
        "time": "time_exit",
        "eod": "eod_exit",
    }

    def __missing__(self, key: str) -> Mapping[str, Any]:
        canonical = self._ALIASES.get(str(key))
        if canonical is not None and canonical in self:
            return self[canonical]
        raise KeyError(key)


EXIT_SPECS: dict[str, Mapping[str, Any]] = _ExitSpecs(
    {
        "fixed_1r": {"target_r": 1.0},
        "fixed_1_5r": {"target_r": 1.5},
        "fixed_2r": {"target_r": 2.0},
        "fixed_2_5r": {"target_r": 2.5},
        "fixed_3r": {"target_r": 3.0},
        "atr_stop": {"atr_period": 14, "atr_mult": 1.0, "target_r": 2.0},
        "orb_opposite_stop": {"stop_pct": 0.0, "target_r": 2.0},
        "previous_candle_stop": {"stop_pct": 0.0, "target_r": 2.0},
        "vwap_stop": {"vwap_loss_exit": True, "target_r": 2.0},
        "trailing_stop": {"trailing_r": 1.0, "target_r": 2.0},
        "ema_exit": {"ema_exit_period": 9, "target_r": 2.0},
        "time_exit": {"time_exit": 30, "target_r": 2.0},
        "eod_exit": {"eod_exit": True, "target_r": 2.0},
    }
)

# Two presets name a reference level that is not carried anywhere in the data
# pipeline: entries always inherit an ATR-derived stop and the engine has no ORB
# or previous-candle level to substitute. They are specified for completeness,
# never ranked or reported as tested. See strategy_rules.md.
UNEVALUATED_EXITS: tuple[str, ...] = ("orb_opposite_stop", "previous_candle_stop")
EVALUATED_EXITS: dict[str, Mapping[str, Any]] = {
    name: spec for name, spec in EXIT_SPECS.items() if name not in UNEVALUATED_EXITS
}
