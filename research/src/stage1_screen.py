"""Stage 1 exploratory event screen — **STAGE 1 — EXPLORATORY, NOT EXPECTANCY**.

This is a fast event-level screen over accepted scanner signals. It is **not** a
costed backtest: no brokerage, slippage, capital, stop, target or exit rule is
modelled, and no result here may be called expectancy or validated.

A signal is screened only when ``reconstruction_status == "unique"`` and its
``signal_time`` is set. All forward metrics use bars strictly after that signal
time and inside the 09:30-15:29 IST window; the 09:29 signal bar and every bar
before it are excluded. The reference price is the scanner's ``ltp`` (its
09:29 snapshot). Bars are never padded or fabricated: a short or missing
session yields ``NaN`` metrics and a truthful ``post_signal_bars`` count.
"""

from __future__ import annotations

from collections.abc import Mapping
from functools import lru_cache
from pathlib import Path

import numpy as np
import pandas as pd
import yaml

from research.src.signal_time import UNIQUE

STAGE1_LABEL = "STAGE 1 — EXPLORATORY, NOT EXPECTANCY"

FIRST_POST_SIGNAL_MINUTE = 9 * 60 + 30
LAST_POST_SIGNAL_MINUTE = 15 * 60 + 29
CHG_PCT_BINS = (2.0, 2.5, 3.0)
CHG_PCT_LABELS = ("2.0-2.5", "2.5-3.0")
CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline.yaml"


@lru_cache(maxsize=1)
def _config() -> dict:
    """Load the pinned pipeline config (the source of the bucket bands)."""
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _threshold_edges(name: str) -> list[float]:
    return [float(value) for value in _config()["threshold_bands"][name]]


def _earliest_entry_hour() -> int:
    return int(str(_config()["earliest_entry_time"]).split(":")[0])


def _cut_edges(edges: list[float]) -> list[float]:
    return [-np.inf, *edges, np.inf]


def _bucket_labels(edges: list[float]) -> list[str]:
    """Name open-ended buckets below/above the pinned edges."""
    return [
        f"<{edges[0]:g}",
        *(f"{low:g}-{high:g}" for low, high in zip(edges[:-1], edges[1:], strict=True)),
        f">={edges[-1]:g}",
    ]


def screen_events(
    signals: pd.DataFrame,
    sessions: Mapping[tuple[str, str], pd.DataFrame],
) -> pd.DataFrame:
    """Return one row per accepted signal with exploratory forward metrics.

    Accepted rows keep their original columns; the added columns are
    ``signal_id``, ``forward_return_pct``, ``mfe_pct``, ``mae_pct``,
    ``minutes_to_mfe``, ``minutes_to_mae``, ``continues_above_signal_price`` and
    ``post_signal_bars``. ``mfe_pct``/``mae_pct`` are signed percentages from the
    signal price to the best/worst bar extreme; the minute columns measure from
    ``signal_time`` to the first bar reaching that extreme.
    ``continues_above_signal_price`` compares the last available post-signal
    close with the signal price. Quarantined signals are omitted, not guessed,
    and the input frame is never mutated.
    """
    required = {"reconstruction_status", "signal_time", "date", "symbol", "ltp"}
    missing = required.difference(signals.columns)
    if missing:
        raise ValueError(f"screen_events needs {sorted(missing)}; call reconstruct_all first")

    result = signals.loc[
        (signals["reconstruction_status"] == UNIQUE) & signals["signal_time"].notna()
    ].copy()

    symbols = result["symbol"].astype(str).to_numpy()
    dates = pd.to_datetime(result["date"]).dt.strftime("%Y-%m-%d").to_numpy()
    keys = list(zip(symbols, dates, strict=True))
    if "signal_id" not in result.columns:
        result["signal_id"] = [f"{date}|{symbol}" for symbol, date in keys]

    grouped: dict[tuple[str, str], list[int]] = {}
    for position, key in enumerate(keys):
        grouped.setdefault(key, []).append(position)

    size = len(result)
    forward = np.full(size, np.nan)
    mfe = np.full(size, np.nan)
    mae = np.full(size, np.nan)
    minutes_to_mfe = np.full(size, np.nan)
    minutes_to_mae = np.full(size, np.nan)
    continues = np.zeros(size, dtype=bool)
    bar_counts = np.zeros(size, dtype=int)

    if size:
        signal_price = result["ltp"].to_numpy(dtype=float)
        signal_ns = np.array(
            [pd.Timestamp(value).value for value in result["signal_time"]],
            dtype=np.int64,
        )

        for key, positions in grouped.items():
            bars = sessions.get(key)
            if bars is None or bars.empty:
                continue
            ordered = bars.sort_index(kind="stable")
            minute_of_day = ordered.index.hour * 60 + ordered.index.minute
            window = ordered.loc[
                (minute_of_day >= FIRST_POST_SIGNAL_MINUTE)
                & (minute_of_day <= LAST_POST_SIGNAL_MINUTE)
            ]
            if window.empty:
                continue

            rows = np.asarray(positions, dtype=int)
            # DuckDB/parquet bars can be datetime64[us]; .asi8 would then be
            # microseconds while Timestamp.value is always nanoseconds.
            bar_ns = window.index.as_unit("ns").asi8
            after = bar_ns[:, None] > signal_ns[rows][None, :]  # (bars, signals)
            bar_counts[rows] = after.sum(axis=0)

            high = window["high"].to_numpy(dtype=float)[:, None]
            low = window["low"].to_numpy(dtype=float)[:, None]
            close = window["close"].to_numpy(dtype=float)[:, None]
            price = signal_price[rows][None, :]
            columns = np.arange(len(rows))

            with np.errstate(divide="ignore", invalid="ignore"):
                favorable = np.where(price != 0, (high - price) / price * 100.0, np.nan)
                adverse = np.where(price != 0, (low - price) / price * 100.0, np.nan)
            favorable = np.where(after & np.isfinite(favorable), favorable, -np.inf)
            adverse = np.where(after & np.isfinite(adverse), adverse, np.inf)

            mfe_bar = np.argmax(favorable, axis=0)
            mae_bar = np.argmin(adverse, axis=0)
            mfe_values = favorable[mfe_bar, columns]
            mae_values = adverse[mae_bar, columns]
            valid = np.isfinite(mfe_values) & np.isfinite(mae_values)
            mfe[rows] = np.where(valid, mfe_values, np.nan)
            mae[rows] = np.where(valid, mae_values, np.nan)
            minutes_to_mfe[rows] = np.where(
                valid, (bar_ns[mfe_bar] - signal_ns[rows]) / 60e9, np.nan
            )
            minutes_to_mae[rows] = np.where(
                valid, (bar_ns[mae_bar] - signal_ns[rows]) / 60e9, np.nan
            )

            last_close_bar = np.where(
                after & np.isfinite(close), np.arange(len(window))[:, None], -1
            ).max(axis=0)
            has_close = last_close_bar >= 0
            # `close` is (bars, 1); the second advanced-index array must select
            # that single column, not the per-signal `columns` used above.
            last_close = close[np.maximum(last_close_bar, 0), 0]
            with np.errstate(divide="ignore", invalid="ignore"):
                returns = np.where(price != 0, (last_close - price) / price * 100.0, np.nan)
            forward[rows] = np.where(has_close, returns, np.nan)
            continues[rows] = has_close & (last_close > price)

    result["forward_return_pct"] = forward
    result["mfe_pct"] = mfe
    result["mae_pct"] = mae
    result["minutes_to_mfe"] = minutes_to_mfe
    result["minutes_to_mae"] = minutes_to_mae
    result["continues_above_signal_price"] = continues
    result["post_signal_bars"] = bar_counts
    result.attrs["stage1_label"] = STAGE1_LABEL
    return result


def bucket_screen(screened: pd.DataFrame) -> pd.DataFrame:
    """Aggregate screened events by scanner threshold buckets and entry hour.

    Bands come from ``config/pipeline.yaml``: ``chg_pct`` uses the pinned 2.0-2.5
    and 2.5-3.0 splits, while ``vol_ratio`` and ``rsi`` use the configured edge
    lists with open-ended buckets at either end. The returned frame carries the
    ``stage_label`` so any report built from it stays explicitly exploratory.
    """
    working = screened.copy()
    for column in (
        "forward_return_pct",
        "mfe_pct",
        "mae_pct",
        "continues_above_signal_price",
    ):
        if column not in working.columns:
            working[column] = np.nan

    if "signal_time" in working.columns:
        hours = pd.to_datetime(working["signal_time"], errors="coerce").dt.hour
        hours = hours.fillna(_earliest_entry_hour()).astype(int)
    else:
        hours = pd.Series(_earliest_entry_hour(), index=working.index)
    working["entry_hour"] = hours.to_numpy()

    working["chg_pct_bucket"] = pd.cut(
        pd.to_numeric(working["chg_pct"], errors="coerce"),
        bins=CHG_PCT_BINS,
        labels=CHG_PCT_LABELS,
        right=False,
    )
    vol_edges = _threshold_edges("vol_ratio")
    rsi_edges = _threshold_edges("rsi")
    working["vol_ratio_bucket"] = pd.cut(
        pd.to_numeric(working["vol_ratio"], errors="coerce"),
        bins=_cut_edges(vol_edges),
        labels=_bucket_labels(vol_edges),
        right=False,
    )
    working["rsi_bucket"] = pd.cut(
        pd.to_numeric(working["rsi14_15m"], errors="coerce"),
        bins=_cut_edges(rsi_edges),
        labels=_bucket_labels(rsi_edges),
        right=False,
    )

    dimensions = ["chg_pct_bucket", "vol_ratio_bucket", "rsi_bucket", "entry_hour"]
    out = (
        working.groupby(dimensions, observed=True, dropna=False)
        .agg(
            n_events=("forward_return_pct", "size"),
            continuation_rate=("continues_above_signal_price", "mean"),
            avg_forward_return_pct=("forward_return_pct", "mean"),
            avg_mfe_pct=("mfe_pct", "mean"),
            avg_mae_pct=("mae_pct", "mean"),
        )
        .reset_index()
    )
    out["stage_label"] = STAGE1_LABEL
    out.attrs["stage1_label"] = STAGE1_LABEL
    return out
