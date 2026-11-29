"""Deterministic long/short intraday entry rules.

A trigger is evaluated on the **close** of a completed bar at or after the
09:29 IST scanner signal; the fill is the **open** of the very next bar in the
same timeframe. Candle highs and lows are never fills, no bar before the signal
is evaluated, and no fill can occur before 09:30 or on a later session date.

Opening-range levels are static reference levels defined by the session's first
N 1-minute bars; they are not themselves entry signals. Each ORB preset uses
N as its trigger timeframe, so its first eligible trigger bar closes exactly
when that range completes — no trigger reads a bar from an incomplete range.
Stop distance is one ATR(14) of the trigger timeframe, with a
0.5%-of-price fallback when ATR is not yet warm; the target is two risk units.
Shorts invert the geometry: the stop is above the fill and the target below.
"""

from __future__ import annotations

import re
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from research.src.indicators import add_atr, add_ema, add_vwap, opening_range, resample_bars

SIGNAL_TIME = "09:29"
EARLIEST_ENTRY = "09:30"
DEFAULT_EMA_PERIOD = 9
ATR_PERIOD = 14
FALLBACK_RISK_PCT = 0.5
REWARD_R = 2.0
VOLUME_LOOKBACK = 10

BAR_COLUMNS = frozenset({"open", "high", "low", "close", "volume"})


@dataclass(frozen=True)
class Entry:
    """One deterministic entry: signal metadata plus a next-bar-open fill."""

    signal_id: str
    symbol: str
    date: str
    direction: str
    rule: str
    timestamp: pd.Timestamp
    price: float
    stop: float
    target: float


def _minutes(clock: str) -> int:
    """Convert an ``HH:MM`` string to minutes since midnight."""
    hour, minute = str(clock).split(":")[:2]
    return int(hour) * 60 + int(minute)


def _minute_of(timestamp: pd.Timestamp) -> int:
    return int(timestamp.hour) * 60 + int(timestamp.minute)


def _ema_period(rule: Mapping[str, Any]) -> int:
    """Prefer an explicit period, else parse the trailing number of ``name``."""
    explicit = rule.get("ema_period")
    if explicit:
        return int(explicit)
    match = re.search(r"_(\d+)$", str(rule.get("name", "")))
    return int(match.group(1)) if match else DEFAULT_EMA_PERIOD


@dataclass
class _Context:
    """Precomputed, look-ahead-safe inputs for one candidate trigger bar."""

    rule: Mapping[str, Any]
    direction: str
    bars: pd.DataFrame
    eligible: list[bool]
    vwap: pd.Series
    ema: pd.Series
    atr: pd.Series
    orb_high: float
    orb_low: float

    @property
    def closes(self) -> pd.Series:
        return self.bars["close"]

    def prior_eligible(self, index: int) -> list[int]:
        return [j for j in range(index) if self.eligible[j]]


_Trigger = Callable[[_Context, int], bool]


def _breakout_distance_ok(context: _Context, index: int, level: float) -> bool:
    """Distance is measured from the trigger-bar close, never the fill."""
    maximum = context.rule.get("max_distance_from_breakout_pct")
    if maximum is None or float(maximum) <= 0:
        return True
    if level == 0:
        return False
    close = float(context.closes.iloc[index])
    return abs(close - level) / abs(level) <= float(maximum) / 100.0


def _vwap_distance_ok(context: _Context, index: int) -> bool:
    """Distance is measured from the trigger-bar close against trigger-bar VWAP."""
    vwap = context.vwap.iloc[index]
    maximum = context.rule.get("max_distance_from_vwap_pct")
    if maximum is None or float(maximum) <= 0 or not np.isfinite(vwap) or vwap == 0:
        return True
    close = float(context.closes.iloc[index])
    return abs(close - vwap) / abs(vwap) <= float(maximum) / 100.0


def _vwap_side_ok(context: _Context, index: int) -> bool:
    """Apply ``vwap_required`` uniformly: close above VWAP long, below short."""
    if not context.rule.get("vwap_required"):
        return True
    vwap = float(context.vwap.iloc[index])
    if not np.isfinite(vwap):
        return False
    close = float(context.closes.iloc[index])
    return close > vwap if context.direction == "long" else close < vwap


def _volume_ok(context: _Context, index: int) -> bool:
    multiple = context.rule.get("volume_multiple")
    if multiple is None or float(multiple) <= 0:
        return True
    prior = context.prior_eligible(index)[-VOLUME_LOOKBACK:]
    if not prior:
        return True
    average = float(context.bars["volume"].iloc[prior].mean())
    if average <= 0:
        return True
    return float(context.bars["volume"].iloc[index]) >= float(multiple) * average


def _trigger_orb(context: _Context, index: int) -> bool:
    """Close breaks the static opening-range level."""
    close = float(context.closes.iloc[index])
    if context.direction == "long":
        if close <= context.orb_high:
            return False
        level = context.orb_high
    else:
        if close >= context.orb_low:
            return False
        level = context.orb_low
    return _vwap_side_ok(context, index) and _breakout_distance_ok(context, index, level)


def _trigger_momentum(context: _Context, index: int) -> bool:
    """Close continues in the direction of the prior close and trend."""
    prior = context.prior_eligible(index)
    if not prior:
        return False
    previous = prior[-1]
    close = float(context.closes.iloc[index])
    previous_close = float(context.closes.iloc[previous])
    ema = float(context.ema.iloc[index])
    previous_ema = float(context.ema.iloc[previous])
    trend_up = np.isfinite(ema) and np.isfinite(previous_ema) and ema > previous_ema

    if context.direction == "long":
        if close <= previous_close or (np.isfinite(ema) and not trend_up):
            return False
        return _vwap_side_ok(context, index)

    if close >= previous_close or (np.isfinite(ema) and trend_up):
        return False
    return _vwap_side_ok(context, index)


def _trigger_vwap_reclaim(context: _Context, index: int) -> bool:
    """Close crosses VWAP: above for a long reclaim, below for a short reversal."""
    prior = context.prior_eligible(index)
    if not prior:
        return False
    previous = prior[-1]
    vwap = float(context.vwap.iloc[index])
    previous_vwap = float(context.vwap.iloc[previous])
    if not np.isfinite(vwap) or not np.isfinite(previous_vwap):
        return False
    close = float(context.closes.iloc[index])
    previous_close = float(context.closes.iloc[previous])
    if not _vwap_side_ok(context, index):
        return False
    if context.direction == "long":
        return close > vwap and previous_close <= previous_vwap
    return close < vwap and previous_close >= previous_vwap


def _trigger_ema_pullback(context: _Context, index: int) -> bool:
    """Close reclaims its EMA after the prior bar closed on the other side."""
    prior = context.prior_eligible(index)
    if not prior:
        return False
    previous = prior[-1]
    ema = float(context.ema.iloc[index])
    previous_ema = float(context.ema.iloc[previous])
    if not np.isfinite(ema) or not np.isfinite(previous_ema):
        return False
    close = float(context.closes.iloc[index])
    previous_close = float(context.closes.iloc[previous])
    if context.direction == "long":
        if not (previous_close <= previous_ema and close > ema):
            return False
        return _vwap_side_ok(context, index)
    if not (previous_close >= previous_ema and close < ema):
        return False
    return _vwap_side_ok(context, index)


def _trigger_failed_breakout(context: _Context, index: int) -> bool:
    """A prior bar broke the range; this close fails back through that level."""
    prior = context.prior_eligible(index)
    if not prior:
        return False
    prior_closes = context.closes.iloc[prior]
    close = float(context.closes.iloc[index])
    if context.direction == "long":
        if not bool((prior_closes < context.orb_low).any()) or close <= context.orb_low:
            return False
        level = context.orb_low
    else:
        if not bool((prior_closes > context.orb_high).any()) or close >= context.orb_high:
            return False
        level = context.orb_high
    return _vwap_side_ok(context, index) and _breakout_distance_ok(context, index, level)


_TRIGGERS: dict[str, _Trigger] = {
    "orb_breakout": _trigger_orb,
    "momentum_continuation": _trigger_momentum,
    "vwap_reclaim": _trigger_vwap_reclaim,
    "ema_pullback": _trigger_ema_pullback,
    "failed_breakout": _trigger_failed_breakout,
}


def _fill_bar(
    bars: pd.DataFrame, framed: pd.DataFrame, index: int, timeframe: int
) -> tuple[pd.Timestamp | None, float]:
    """Return the first real 1m bar of the next bucket and its open price."""
    next_label = framed.index[index + 1]
    bucket_start = next_label - pd.Timedelta(minutes=timeframe - 1)
    candidates = bars.loc[(bars.index >= bucket_start) & (bars.index <= next_label)]
    if candidates.empty:
        return None, float("nan")
    return candidates.index[0], float(framed.iloc[index + 1]["open"])


def _risk(context: _Context, index: int, fill_price: float) -> float:
    atr = float(context.atr.iloc[index])
    if np.isfinite(atr) and atr > 0:
        return atr
    return max(fill_price * FALLBACK_RISK_PCT / 100.0, 0.01)


def generate_entry(signal: pd.Series, bars: pd.DataFrame, rule: Mapping[str, Any]) -> Entry | None:
    """Return the first entry fired by ``rule``, or ``None`` if none qualifies.

    ``bars`` is one session of tz-aware 1-minute OHLCV bars. ``signal`` supplies
    the symbol/date metadata; a raw CSV row without ``signal_id`` is accepted.
    """
    if bars is None or bars.empty or not BAR_COLUMNS.issubset(bars.columns):
        return None
    direction = str(rule.get("direction", "long")).lower()
    if direction not in {"long", "short"}:
        return None
    trigger = _TRIGGERS.get(str(rule.get("trigger")))
    if trigger is None:
        return None
    timeframe = int(rule.get("timeframe_minutes", 15))
    if timeframe <= 0:
        return None

    ordered = bars.sort_index(kind="stable")
    framed = resample_bars(ordered, timeframe)
    if len(framed) < 2:
        return None

    vwap_1m = add_vwap(ordered)["vwap"]
    vwap = vwap_1m.resample(f"{timeframe}min", closed="left", label="right").last()
    vwap.index = vwap.index - pd.Timedelta(minutes=1)
    vwap = vwap.reindex(framed.index)

    period = _ema_period(rule)
    ema = add_ema(framed, [period])[f"ema{period}"]
    atr = add_atr(framed, ATR_PERIOD)[f"atr{ATR_PERIOD}"]
    orb_high, orb_low = opening_range(ordered, timeframe)

    signal_minute = _minutes(SIGNAL_TIME)
    eligible = [_minute_of(stamp) >= signal_minute for stamp in framed.index]
    context = _Context(
        rule=rule,
        direction=direction,
        bars=framed,
        eligible=eligible,
        vwap=vwap,
        ema=ema,
        atr=atr,
        orb_high=orb_high,
        orb_low=orb_low,
    )

    date = pd.Timestamp(signal["date"]).strftime("%Y-%m-%d")
    symbol = str(signal["symbol"])
    identifier = signal.get("signal_id")
    if identifier is None or (isinstance(identifier, float) and np.isnan(identifier)):
        identifier = f"{date}|{symbol}"

    earliest = _minutes(EARLIEST_ENTRY)
    latest_clock = rule.get("latest_entry_time")
    latest = _minutes(latest_clock) if latest_clock else None

    for index in range(len(framed) - 1):
        if not eligible[index]:
            continue
        timestamp, fill_price = _fill_bar(ordered, framed, index, timeframe)
        if timestamp is None or not np.isfinite(fill_price):
            continue
        minute = _minute_of(timestamp)
        if minute < earliest or (latest is not None and minute > latest):
            continue
        if timestamp.date().isoformat() != date:
            continue
        if not _volume_ok(context, index):
            continue
        # Trigger-side gates: only the trigger bar's close and VWAP decide firing.
        if not _vwap_distance_ok(context, index):
            continue
        if not trigger(context, index):
            continue
        risk = _risk(context, index, fill_price)
        if not np.isfinite(risk) or risk <= 0:
            continue
        stop = fill_price - risk if direction == "long" else fill_price + risk
        target = (
            fill_price + REWARD_R * risk if direction == "long" else fill_price - REWARD_R * risk
        )
        return Entry(
            signal_id=str(identifier),
            symbol=symbol,
            date=date,
            direction=direction,
            rule=str(rule.get("name", rule.get("trigger"))),
            timestamp=timestamp,
            price=float(fill_price),
            stop=float(stop),
            target=float(target),
        )
    return None


def _rule(
    name: str,
    *,
    direction: str,
    timeframe_minutes: int,
    trigger: str,
    vwap_required: bool = False,
    volume_multiple: float = 1.0,
    latest_entry_time: str = "15:00",
    max_distance_from_vwap_pct: float | None = None,
    max_distance_from_breakout_pct: float | None = None,
) -> dict[str, Any]:
    """Build one preset with exactly the documented rule keys."""
    return {
        "name": name,
        "direction": direction,
        "timeframe_minutes": timeframe_minutes,
        "trigger": trigger,
        "vwap_required": vwap_required,
        "volume_multiple": volume_multiple,
        "latest_entry_time": latest_entry_time,
        "max_distance_from_vwap_pct": max_distance_from_vwap_pct,
        "max_distance_from_breakout_pct": max_distance_from_breakout_pct,
    }


ENTRY_RULES: dict[str, Mapping[str, Any]] = {
    "momentum_continuation": _rule(
        "momentum_continuation",
        direction="long",
        timeframe_minutes=15,
        trigger="momentum_continuation",
        vwap_required=True,
    ),
    **{
        f"orb_{minutes}": _rule(
            f"orb_{minutes}",
            direction="long",
            timeframe_minutes=minutes,
            trigger="orb_breakout",
        )
        for minutes in (5, 15, 30, 45, 60)
    },
    "vwap_pullback": _rule(
        "vwap_pullback",
        direction="long",
        timeframe_minutes=15,
        trigger="vwap_reclaim",
        vwap_required=True,
    ),
    **{
        f"ema_pullback_{timeframe}m_{period}": _rule(
            f"ema_pullback_{timeframe}m_{period}",
            direction="long",
            timeframe_minutes=timeframe,
            trigger="ema_pullback",
            vwap_required=True,
        )
        for timeframe in (5, 15)
        for period in (9, 10, 15, 20)
    },
    "failed_breakout_long": _rule(
        "failed_breakout_long",
        direction="long",
        timeframe_minutes=15,
        trigger="failed_breakout",
    ),
    "failed_breakout_short": _rule(
        "failed_breakout_short",
        direction="short",
        timeframe_minutes=15,
        trigger="failed_breakout",
    ),
    "reversal_below_vwap": _rule(
        "reversal_below_vwap",
        direction="short",
        timeframe_minutes=15,
        trigger="vwap_reclaim",
        vwap_required=True,
    ),
}
