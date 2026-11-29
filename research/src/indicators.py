"""Intraday indicators and close-labelled resampling of 1-minute session bars.

Every function returns a new frame; the caller's bars are never mutated. Values
are computed only from the bars present in the frame, so short sessions stay
short and no bar is padded or fabricated.
"""

from __future__ import annotations

from collections.abc import Sequence

import numpy as np
import pandas as pd

RESAMPLE_AGG = {
    "open": "first",
    "high": "max",
    "low": "min",
    "close": "last",
    "volume": "sum",
}


def add_vwap(bars: pd.DataFrame) -> pd.DataFrame:
    """Add the session VWAP anchored at the 09:15 open.

    The cumulative numerator is ``typical_price * volume`` where the typical
    price is ``(high + low + close) / 3``. Bars with no cumulative volume yet
    get ``NaN`` rather than infinity.
    """
    result = bars.copy()
    typical_price = (bars["high"] + bars["low"] + bars["close"]) / 3.0
    traded_value = (typical_price * bars["volume"]).cumsum()
    cumulative_volume = bars["volume"].cumsum().replace(0, np.nan)
    result["vwap"] = traded_value / cumulative_volume
    return result


def resample_bars(bars: pd.DataFrame, minutes: int) -> pd.DataFrame:
    """Resample 1m bars to OHLCV bars, labelled by the last bar's close time.

    Bins are left-closed and right-labelled (``[09:15, 09:30)`` is labelled
    ``09:30``); the label is then moved back one minute because a 1m bar's
    timestamp is its close time. The first 15m bar therefore closes at 09:29,
    matching the scanner signal. Empty bins created by gaps in the source bars
    are dropped instead of being returned as fabricated bars.
    """
    if minutes <= 0:
        raise ValueError(f"minutes must be positive, got {minutes}")

    resampled = bars.resample(f"{minutes}min", closed="left", label="right").agg(RESAMPLE_AGG)
    resampled = resampled[resampled["close"].notna()].copy()
    resampled.index = resampled.index - pd.Timedelta(minutes=1)
    return resampled


def add_ema(bars: pd.DataFrame, periods: Sequence[int]) -> pd.DataFrame:
    """Add ``ema<period>`` columns computed on ``close`` with span smoothing."""
    result = bars.copy()
    for period in periods:
        result[f"ema{period}"] = bars["close"].ewm(span=period, adjust=False).mean()
    return result


def add_rsi(bars: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Add an ``rsi<period>`` column using Wilder's smoothing (alpha 1/period).

    The first ``period`` rows are undefined. A run with no losses gives 100,
    one with no gains gives 0, and a flat run (both averages zero) gives NaN.
    """
    result = bars.copy()
    delta = bars["close"].diff()
    gains = delta.clip(lower=0)
    losses = -delta.clip(upper=0)
    average_gain = gains.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()
    average_loss = losses.ewm(alpha=1 / period, adjust=False, min_periods=period).mean()

    relative_strength = average_gain / average_loss.replace(0, np.nan)
    rsi = 100.0 - 100.0 / (1.0 + relative_strength)
    rsi = rsi.mask((average_loss == 0) & (average_gain > 0), 100.0)
    rsi = rsi.mask((average_gain == 0) & (average_loss > 0), 0.0)
    result[f"rsi{period}"] = rsi
    return result


def add_atr(bars: pd.DataFrame, period: int = 14) -> pd.DataFrame:
    """Add an ``atr<period>`` column: Wilder-smoothed true range."""
    result = bars.copy()
    previous_close = bars["close"].shift(1)
    true_range = pd.concat(
        [
            bars["high"] - bars["low"],
            (bars["high"] - previous_close).abs(),
            (bars["low"] - previous_close).abs(),
        ],
        axis=1,
    ).max(axis=1)
    result[f"atr{period}"] = true_range.ewm(
        alpha=1 / period, adjust=False, min_periods=period
    ).mean()
    return result


def add_exit_indicators(
    bars: pd.DataFrame, *, atr_period: int = 14, ema_period: int = 9
) -> pd.DataFrame:
    """Add the causal columns the data-driven exit presets read.

    ``atr_stop`` needs ``atr14``, ``ema_exit`` needs ``ema9`` and ``vwap_stop``
    needs ``vwap``. All three indicators use only the current and earlier bars,
    so enriching a session cannot leak future information into an exit. The
    engine enriches only the sessions it actually simulates.
    """
    return add_ema(add_vwap(add_atr(bars, atr_period)), [ema_period])


def opening_range(bars: pd.DataFrame, minutes: int) -> tuple[float, float]:
    """Return ``(high, low)`` of the first ``minutes`` 1-minute bars."""
    first = bars.iloc[:minutes]
    return float(first["high"].max()), float(first["low"].min())
