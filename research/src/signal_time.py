"""Reconstruct the scanner signal timestamp from 1-minute bars.

The scanner snapshot is the first 15-minute bar close at 09:29 IST and its
``volume`` is cumulative through that bar. A row's signal time is the bar whose
close and cumulative volume both agree with the snapshot. Rows with zero or
several matches are quarantined (``timestamp=None`` with a status) instead of
being assigned a guessed time.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass

import pandas as pd

PRICE_COLUMN = "close"
VOLUME_COLUMN = "volume"
NO_MATCH = "no_match"
AMBIGUOUS = "ambiguous"
UNIQUE = "unique"


@dataclass(frozen=True)
class ReconstructionResult:
    """Outcome of matching one scanner row against its session bars."""

    timestamp: pd.Timestamp | None
    matches: int
    status: str  # "unique" | "ambiguous" | "no_match"


def reconstruct_signal_time(
    row: pd.Series,
    bars: pd.DataFrame,
    tol_price: float = 0.011,
    tol_volume: int = 1,
) -> ReconstructionResult:
    """Find the bar(s) whose close and cumulative volume equal the snapshot.

    Bars are scanned in chronological order, so cumulative volume is accumulated
    over time rather than in source row order. Exactly one match yields that
    bar's timestamp; zero or multiple matches yield ``None`` and a status.
    """
    if bars is None or bars.empty:
        return ReconstructionResult(None, 0, NO_MATCH)

    ordered = bars.sort_index(kind="stable")
    cumulative_volume = ordered[VOLUME_COLUMN].cumsum()
    price_ok = (ordered[PRICE_COLUMN] - float(row["ltp"])).abs() <= tol_price
    volume_ok = (cumulative_volume - float(row["volume"])).abs() <= tol_volume
    matched = ordered.index[price_ok & volume_ok].tolist()

    if len(matched) == 1:
        return ReconstructionResult(matched[0], 1, UNIQUE)
    if matched:
        return ReconstructionResult(None, len(matched), AMBIGUOUS)
    return ReconstructionResult(None, 0, NO_MATCH)


def reconstruct_all(
    df: pd.DataFrame, sessions: Mapping[tuple[str, str], pd.DataFrame]
) -> pd.DataFrame:
    """Add ``signal_time`` and ``reconstruction_status`` to a copy of ``df``.

    Session keys are normalised to string ``YYYY-MM-DD`` dates so both raw CSV
    frames and the typed loader output work. Rows without a session or without
    exactly one matching bar get ``NaT`` and a non-unique status. The input is
    never mutated.
    """
    result = df.copy()
    missing_bars = pd.DataFrame(columns=[PRICE_COLUMN, VOLUME_COLUMN])
    timestamps: list[pd.Timestamp | None] = []
    statuses: list[str] = []

    for _, row in result.iterrows():
        key = (str(row["symbol"]), pd.Timestamp(row["date"]).strftime("%Y-%m-%d"))
        outcome = reconstruct_signal_time(row, sessions.get(key, missing_bars))
        timestamps.append(outcome.timestamp)
        statuses.append(outcome.status)

    result["signal_time"] = pd.to_datetime(pd.Series(timestamps, index=result.index))
    result["reconstruction_status"] = pd.Series(statuses, index=result.index, dtype=object)
    return result
