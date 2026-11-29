"""Load scanner signals and 1-minute session bars for the intraday research pipeline.

Two responsibilities:

* :func:`load_scanner_signals` reads the scanner CSV into a typed frame and adds
  a stable ``signal_id`` of the form ``YYYY-MM-DD|SYMBOL``.
* :func:`load_session_bars` slices the 1-minute NSE bars in the Historify DuckDB
  into one frame per ``(symbol, date)`` session, caching each symbol-year as a
  parquet file so repeated runs never re-scan the multi-gigabyte database.
"""

from __future__ import annotations

from pathlib import Path

import duckdb
import pandas as pd

TIMEZONE = "Asia/Kolkata"

NUMERIC_COLUMNS = (
    "ltp",
    "prev_close",
    "chg_pct",
    "volume",
    "prev_volume",
    "vol_ratio",
    "ema10_prev",
    "rsi14_15m",
)
BOOLEAN_COLUMNS = ("pct_ok", "vol_ok", "ema_ok", "rsi_ok", "matched")
BAR_COLUMNS = ["open", "high", "low", "close", "volume"]


def load_scanner_signals(path: Path) -> pd.DataFrame:
    """Read the scanner CSV, type its columns, and add ``signal_id``.

    Values are left untouched; only dtypes are tightened (``date`` to
    datetime64, numeric columns to float64, flag columns to bool). ``signal_id``
    is appended as the last column.
    """
    signals = pd.read_csv(path)
    signals["date"] = pd.to_datetime(signals["date"], format="%Y-%m-%d")
    signals["symbol"] = signals["symbol"].astype(str)
    for column in NUMERIC_COLUMNS:
        signals[column] = signals[column].astype("float64")
    for column in BOOLEAN_COLUMNS:
        signals[column] = signals[column].astype(bool)
    signals["signal_id"] = signals["date"].dt.strftime("%Y-%m-%d") + "|" + signals["symbol"]
    return signals


def load_session_bars(
    signals: pd.DataFrame, db_path: Path, cache_dir: Path
) -> dict[tuple[str, str], pd.DataFrame]:
    """Return the source 1-minute bars for every ``(symbol, date)`` in ``signals``.

    Each frame is indexed by a tz-aware ``Asia/Kolkata`` DatetimeIndex and has
    columns ``open, high, low, close, volume``. Rows are sliced per session and
    returned exactly as the source holds them: nothing is padded, reindexed or
    fabricated, so a session with missing minutes comes back short and a session
    with no bars at all maps to an empty frame with the same columns and index
    type. A complete NSE session is 375 one-minute bars (09:15-15:29 IST); that
    completeness is audited downstream, not enforced here.

    Bars are read once per symbol-year from the read-only DuckDB and cached to
    ``cache_dir/bars_1m_{symbol}_{year}.parquet``; later calls reuse the cache.
    """
    cache_dir = Path(cache_dir)
    cache_dir.mkdir(parents=True, exist_ok=True)

    sessions = pd.DataFrame(
        {
            "symbol": signals["symbol"].astype(str),
            "date": pd.to_datetime(signals["date"]).dt.strftime("%Y-%m-%d"),
        }
    ).drop_duplicates()
    sessions["year"] = sessions["date"].str.slice(0, 4).astype(int)

    bars_by_session: dict[tuple[str, str], pd.DataFrame] = {}
    for (symbol, year), group in sessions.groupby(["symbol", "year"], sort=False):
        frame = _load_symbol_year(symbol, int(year), db_path, cache_dir)
        session_dates = frame.index.date
        for date in group["date"]:
            mask = session_dates == pd.Timestamp(date).date()
            bars = frame.loc[mask, BAR_COLUMNS].copy()
            bars_by_session[(symbol, date)] = bars
    return bars_by_session


def prior_session_volume_lookup(
    signals: pd.DataFrame, db_path: Path, cache_dir: Path, signal_bar_time: str = "09:29"
) -> dict[str, dict[str, tuple[float, float]]]:
    """Return ``(volume through 09:29, full-day volume)`` for every cached trading day.

    Unlike :func:`load_session_bars`, which returns only signal-date slices, this
    reads complete cached symbol-years so the true prior *trading* session can
    be found even when that day had no scanner signal. A previous calendar year
    is included only when its cache file already exists, so a fresh run never
    re-scans the whole DuckDB for years outside the signal range. The signal
    frame is never changed and no volume value is rewritten.
    """
    cache_dir = Path(cache_dir)
    pairs = signals[["symbol", "date"]].drop_duplicates()
    signal_years: set[tuple[str, int]] = set()
    for row in pairs.itertuples(index=False):
        year = int(pd.Timestamp(row.date).year)
        signal_years.add((str(row.symbol), year))
    years = set(signal_years)
    for symbol, year in signal_years:
        previous = (symbol, year - 1)
        if (cache_dir / f"bars_1m_{symbol}_{year - 1}.parquet").exists():
            years.add(previous)

    lookup: dict[str, dict[str, tuple[float, float]]] = {}
    for symbol, year in sorted(years):
        frame = _load_symbol_year(symbol, year, db_path, cache_dir)
        if frame.empty:
            continue
        by_date = frame.groupby(frame.index.date, sort=True)
        for day, bars in by_date:
            clock = bars.index.strftime("%H:%M")
            through = float(bars.loc[clock <= signal_bar_time, "volume"].sum())
            full_day = float(bars["volume"].sum())
            lookup.setdefault(symbol, {})[pd.Timestamp(day).strftime("%Y-%m-%d")] = (
                through,
                full_day,
            )
    return lookup


def _load_symbol_year(symbol: str, year: int, db_path: Path, cache_dir: Path) -> pd.DataFrame:
    """Return one symbol-year of 1-minute bars, using the parquet cache."""
    cache_path = cache_dir / f"bars_1m_{symbol}_{year}.parquet"
    if cache_path.exists():
        return pd.read_parquet(cache_path)

    connection = duckdb.connect(str(db_path), read_only=True)
    try:
        connection.execute(f"SET timezone = '{TIMEZONE}'")
        frame = connection.execute(
            """
            SELECT to_timestamp(timestamp) AS timestamp,
                   open, high, low, close, volume
            FROM market_data
            WHERE symbol = ?
              AND interval = '1m'
              AND exchange = 'NSE'
              AND year(to_timestamp(timestamp)) = ?
            ORDER BY timestamp
            """,
            [symbol, year],
        ).fetchdf()
    finally:
        connection.close()

    index = pd.DatetimeIndex(frame.pop("timestamp"))
    if index.tz is None:
        index = index.tz_localize(TIMEZONE)
    else:
        index = index.tz_convert(TIMEZONE)
    frame.index = index.rename("timestamp")
    frame.to_parquet(cache_path)
    return frame
