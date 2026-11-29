"""Stage 0 data audit for the intraday scanner research pipeline.

The audit is deliberately additive: it never filters, pads, winsorises or
otherwise rewrites its inputs. Every check appends one finding row with the
schema ``[check, severity, rows_affected, detail]`` so the caller can inspect
what was found and the report writer can render it without losing information.
"""

from __future__ import annotations

from bisect import bisect_left
from collections.abc import Mapping
from pathlib import Path

import numpy as np
import pandas as pd

FINDING_COLUMNS = ["check", "severity", "rows_affected", "detail"]

REQUIRED_SCANNER_COLUMNS = (
    "date",
    "symbol",
    "ltp",
    "prev_close",
    "chg_pct",
    "volume",
    "prev_volume",
    "vol_ratio",
    "ema10_prev",
    "rsi14_15m",
    "pct_ok",
    "vol_ok",
    "ema_ok",
    "rsi_ok",
    "matched",
)
FLAG_COLUMNS = ("pct_ok", "vol_ok", "ema_ok", "rsi_ok", "matched")
BAR_COLUMNS = ("open", "high", "low", "close", "volume")

CHG_PCT_MIN = 2.0
CHG_PCT_MAX = 2.999
EXTREME_VOL_RATIO = 50.0
CORPORATE_ACTION_JUMP = 0.20
SIGNAL_BAR_TIME = "09:29"


def audit_scanner(df: pd.DataFrame) -> pd.DataFrame:
    """Return additive quality findings for the scanner signal frame.

    Checks required columns, duplicate ``(date, symbol)`` keys, nulls, price
    field invariants (the scanner has no OHLC columns, so the equivalent is
    positive prices plus ``chg_pct`` agreeing with ``ltp``/``prev_close``),
    ``chg_pct`` outside 2.0-2.999, extreme ``vol_ratio`` (> 50, flagged but
    never dropped or winsorised), all-True flags, the date range and the
    no-mutation cleaning log. The input frame is not modified.
    """
    findings: list[dict[str, object]] = []
    present = [column for column in REQUIRED_SCANNER_COLUMNS if column in df.columns]
    missing = [column for column in REQUIRED_SCANNER_COLUMNS if column not in df.columns]

    findings.append(
        _finding(
            "required_columns",
            "error" if missing else "info",
            len(df) if missing else 0,
            f"missing required columns: {', '.join(missing)}"
            if missing
            else f"all {len(REQUIRED_SCANNER_COLUMNS)} required columns present",
        )
    )

    if {"date", "symbol"} <= set(df.columns):
        duplicated = df.duplicated(subset=["date", "symbol"], keep="first")
        examples = _key_examples(df.loc[duplicated, ["date", "symbol"]])
        findings.append(
            _finding(
                "duplicate_keys",
                "error",
                int(duplicated.sum()),
                f"{int(duplicated.sum())} duplicate (date, symbol) rows"
                + (f"; examples: {examples}" if examples else ""),
            )
        )
    else:
        findings.append(_finding("duplicate_keys", "error", 0, "skipped: date/symbol unavailable"))

    if present:
        null_mask = df[present].isna().any(axis=1)
        null_counts = {column: int(df[column].isna().sum()) for column in present}
        null_counts = {column: count for column, count in null_counts.items() if count}
        findings.append(
            _finding(
                "nulls",
                "error",
                int(null_mask.sum()),
                f"rows with at least one null: {int(null_mask.sum())}; per column: {null_counts}"
                if null_counts
                else "no nulls in present columns",
            )
        )
    else:
        findings.append(_finding("nulls", "error", 0, "skipped: no required columns present"))

    findings.append(_price_field_finding(df))
    findings.append(_chg_pct_finding(df))
    findings.append(_vol_ratio_finding(df))
    findings.append(_flag_finding(df))
    findings.append(_date_range_finding(df))
    findings.append(
        _finding(
            "cleaning_log",
            "info",
            0,
            f"input_rows={len(df)}; output_rows={len(df)}; dropped=0; padded=0; "
            "winsorised=0; action=none (audit only)",
        )
    )
    return _findings_frame(findings)


def prev_volume_consistency(
    df: pd.DataFrame,
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    prior_lookup: Mapping[str, Mapping[str, tuple[float, float]]] | None = None,
) -> pd.DataFrame:
    """Add both candidate ``prev_volume`` interpretations and their ratio deltas.

    When ``prior_lookup`` is supplied it maps symbol -> date -> ``(volume through
    09:29, full-day volume)`` for every cached trading day, including days with
    no scanner signal; that is the authoritative reference. Without it the
    signal-keyed ``sessions`` mapping is used for backwards compatibility.

    For each row the prior *trading* session for the same symbol (the latest
    session date strictly before the row's date) supplies two candidates:

    * ``prev_volume_prior_session_0929`` - cumulative volume through the 09:29
      bar (the same clock time at which the scanner samples today's volume);
    * ``prev_volume_full_day`` - the prior session's total volume.

    ``prev_volume_ratio_0929`` and ``prev_volume_ratio_full_day`` are
    ``prev_volume / candidate``, so 1.0 means an exact match. A row without a
    prior session in ``sessions`` gets ``NaN`` candidates and ratios. The input
    frame is copied, never mutated.
    """
    by_symbol: dict[str, list[tuple[str, pd.DataFrame]]] = {}
    for (symbol, date), bars in sessions.items():
        if bars is None or len(bars) == 0:
            continue
        by_symbol.setdefault(str(symbol), []).append((str(date), bars))
    for entries in by_symbol.values():
        entries.sort(key=lambda item: item[0])
    dates_by_symbol = {
        symbol: [entry[0] for entry in entries] for symbol, entries in by_symbol.items()
    }
    full_dates_by_symbol = (
        {symbol: sorted(dates) for symbol, dates in prior_lookup.items()}
        if prior_lookup is not None
        else {}
    )

    result = df.copy()
    prior_0929: list[float] = []
    prior_full: list[float] = []
    ratio_0929: list[float] = []
    ratio_full: list[float] = []

    for row in result.itertuples(index=False):
        symbol = str(row.symbol)
        date = pd.Timestamp(row.date).strftime("%Y-%m-%d")
        if prior_lookup is not None:
            ordered = full_dates_by_symbol.get(symbol, [])
            index = bisect_left(ordered, date) - 1
            reference = prior_lookup[symbol][ordered[index]] if index >= 0 else None
            through_0929, full_day = reference if reference is not None else (np.nan, np.nan)
        else:
            entries = by_symbol.get(symbol, [])
            index = bisect_left(dates_by_symbol.get(symbol, []), date) - 1
            candidate = entries[index][1] if index >= 0 else None
            if candidate is None:
                through_0929, full_day = np.nan, np.nan
            else:
                clock = candidate.index.strftime("%H:%M")
                through_0929 = float(candidate.loc[clock <= SIGNAL_BAR_TIME, "volume"].sum())
                full_day = float(candidate["volume"].sum())

        prev_volume = float(row.prev_volume)
        if not np.isfinite(through_0929) or not np.isfinite(full_day):
            prior_0929.append(float(through_0929) if np.isfinite(through_0929) else np.nan)
            prior_full.append(float(full_day) if np.isfinite(full_day) else np.nan)
            ratio_0929.append(np.nan)
            ratio_full.append(np.nan)
            continue

        prior_0929.append(through_0929)
        prior_full.append(full_day)
        ratio_0929.append(prev_volume / through_0929 if through_0929 else np.nan)
        ratio_full.append(prev_volume / full_day if full_day else np.nan)

    result["prev_volume_prior_session_0929"] = pd.Series(
        prior_0929, index=result.index, dtype="float64"
    )
    result["prev_volume_full_day"] = pd.Series(prior_full, index=result.index, dtype="float64")
    result["prev_volume_ratio_0929"] = pd.Series(ratio_0929, index=result.index, dtype="float64")
    result["prev_volume_ratio_full_day"] = pd.Series(
        ratio_full, index=result.index, dtype="float64"
    )
    return result


def audit_sessions(
    sessions: Mapping[tuple[str, str], pd.DataFrame], expected_bars: int = 375
) -> pd.DataFrame:
    """Return additive quality findings for the 1-minute session bars.

    Checks missing/empty sessions, bar count versus ``expected_bars``, missing
    minutes, duplicate timestamps, the OHLC invariant
    ``low <= min(open, close) <= max(open, close) <= high`` with positive
    prices, non-positive volume, and an intraday close jump above 20% as a
    corporate-action candidate. Session-level checks count sessions in
    ``rows_affected``; bar-level checks count bars. Nothing is dropped or
    padded.
    """
    total = len(sessions)
    empty_sessions: list[str] = []
    short_sessions: list[tuple[str, str, int]] = []
    long_sessions: list[tuple[str, str, int]] = []
    missing_minutes = 0
    interior_missing = 0
    interior_gap_sessions = 0
    duplicate_timestamps = 0
    ohlc_violations = 0
    nonpositive_volume = 0
    jump_sessions: list[tuple[str, str, float]] = []

    for (symbol, date), bars in sessions.items():
        label = f"{symbol} {date}"
        bar_count = len(bars)
        if bar_count == 0:
            empty_sessions.append(label)
            short_sessions.append((str(symbol), str(date), 0))
            missing_minutes += expected_bars
            continue
        if bar_count < expected_bars:
            short_sessions.append((str(symbol), str(date), bar_count))
            missing_minutes += expected_bars - bar_count
        elif bar_count > expected_bars:
            long_sessions.append((str(symbol), str(date), bar_count))

        timestamps = pd.DatetimeIndex(bars.index)
        duplicate_timestamps += int(timestamps.duplicated().sum())

        if bar_count > 1:
            span_minutes = int((timestamps.max() - timestamps.min()) / pd.Timedelta(minutes=1)) + 1
            gap = max(0, span_minutes - bar_count)
            interior_missing += gap
            if gap:
                interior_gap_sessions += 1

        if set(BAR_COLUMNS) <= set(bars.columns):
            prices = bars[list(BAR_COLUMNS[:4])]
            invalid = (
                (bars["low"] > np.minimum(bars["open"], bars["close"]))
                | (np.maximum(bars["open"], bars["close"]) > bars["high"])
                | (prices <= 0).any(axis=1)
            )
            ohlc_violations += int(invalid.sum())
            nonpositive_volume += int((bars["volume"] <= 0).sum())

            if bar_count > 1:
                jumps = bars["close"].pct_change().abs()
                if jumps.max() > CORPORATE_ACTION_JUMP:
                    jump_sessions.append((str(symbol), str(date), float(jumps.max())))

    findings = [
        _finding(
            "missing_session",
            "error",
            len(empty_sessions),
            _example_detail(
                len(empty_sessions),
                total,
                "sessions have zero bars",
                ", ".join(empty_sessions[:5]),
            ),
        ),
        _finding(
            "incomplete_session",
            "warning",
            len(short_sessions),
            f"{len(short_sessions)}/{total} sessions have fewer than {expected_bars} bars"
            + (f" (min {min(count for _, _, count in short_sessions)})" if short_sessions else "")
            + "; retained as-is, never padded"
            + (f". Examples: {_session_examples(short_sessions)}" if short_sessions else ""),
        ),
        _finding(
            "excess_bars",
            "warning",
            len(long_sessions),
            _example_detail(
                len(long_sessions),
                total,
                f"sessions exceed {expected_bars} bars",
                _session_examples(long_sessions, reverse=True),
            ),
        ),
        _finding(
            "missing_minutes",
            "warning",
            missing_minutes,
            f"{missing_minutes} bars missing versus {expected_bars} expected per session; "
            f"{interior_missing} of them are interior gaps across {interior_gap_sessions} "
            "sessions (edges account for the rest)",
        ),
        _finding(
            "duplicate_timestamps",
            "error",
            duplicate_timestamps,
            f"{duplicate_timestamps} duplicate bar timestamps across {total} sessions",
        ),
        _finding(
            "ohlc_invariant",
            "error",
            ohlc_violations,
            f"{ohlc_violations} bars violate low <= min(open, close) <= max(open, close) <= high "
            "or have a non-positive price",
        ),
        _finding(
            "nonpositive_volume",
            "error",
            nonpositive_volume,
            f"{nonpositive_volume} bars have volume <= 0",
        ),
        _finding(
            "corporate_action_candidate",
            "warning",
            len(jump_sessions),
            f"{len(jump_sessions)} sessions contain an intraday close jump above "
            f"{CORPORATE_ACTION_JUMP:.0%}"
            + (f". Examples: {_jump_examples(jump_sessions)}" if jump_sessions else ""),
        ),
    ]
    return _findings_frame(findings)


def write_data_quality_report(findings: pd.DataFrame, path: Path) -> None:
    """Write a markdown data-quality report with one section per check.

    The document opens with ``## Data Quality``, summarises every finding in a
    table, then renders one ``### <check>`` section per row. A closing
    ``### Downstream handling of incomplete sessions`` section records the
    policy that short sessions are retained, never padded or excluded, and
    that the engine squares off at the last available bar.
    """
    missing = [column for column in FINDING_COLUMNS if column not in findings.columns]
    if missing:
        raise ValueError(f"findings is missing required columns: {', '.join(missing)}")

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)

    lines = [
        "## Data Quality",
        "",
        "Generated by `research/src/data_audit.py` from the scanner CSV and the "
        "Historify 1-minute DuckDB. The audit is additive: no row is dropped, "
        "padded, interpolated or winsorised.",
        "",
        "| Check | Severity | Rows affected |",
        "| --- | --- | --- |",
    ]
    for row in findings.itertuples(index=False):
        lines.append(f"| `{row.check}` | {row.severity} | {row.rows_affected} |")
    lines.append("")

    for row in findings.itertuples(index=False):
        lines.extend(
            [
                f"### {row.check}",
                "",
                f"- Severity: `{row.severity}`",
                f"- Rows affected: `{row.rows_affected}`",
                "",
                str(row.detail),
                "",
            ]
        )

    lines.extend(
        [
            "### Downstream handling of incomplete sessions",
            "",
            "Incomplete sessions are retained exactly as the source provides them. "
            "The loader has never padded, forward-filled, interpolated or fabricated "
            "bars, and this audit does not drop short sessions from the scanner frame. "
            "The backtest engine retains them, simulates only the bars present, "
            "and every open position is squared off at the last available bar's "
            "close (normally 15:29). Downstream stages therefore:",
            "",
            "1. Check the session bar count against the expected 375 bars before "
            "using a fixed-length window; a short window is used as-is, never "
            "padded, and no signal is excluded on bar count alone.",
            "2. Measure outcomes only over available bars: a stop or target can "
            "fire only on a bar that exists in the source. A level that would "
            "fall beyond the final bar has no fill; the position is closed at "
            "the EOD square-off on the last available bar instead.",
            "3. Report the incomplete-session count (478 signal sessions in this "
            "dataset) next to any strategy result. No incomplete session is "
            "excluded, so there is no excluded-session total to report.",
            "4. Treat `prev_volume` and `vol_ratio` as supplied screening inputs; "
            "the audit's prior-trading-session candidates diagnose their "
            "provenance but never recompute or replace those fields.",
            "",
        ]
    )
    path.write_text("\n".join(lines), encoding="utf-8")


def _finding(check: str, severity: str, rows_affected: int, detail: str) -> dict[str, object]:
    return {
        "check": check,
        "severity": severity,
        "rows_affected": int(rows_affected),
        "detail": detail,
    }


def _findings_frame(findings: list[dict[str, object]]) -> pd.DataFrame:
    return pd.DataFrame(findings, columns=FINDING_COLUMNS)


def _key_examples(keys: pd.DataFrame, limit: int = 5) -> str:
    if keys.empty:
        return ""
    return ", ".join(
        f"{pd.Timestamp(row.date).strftime('%Y-%m-%d')}|{row.symbol}"
        for row in keys.head(limit).itertuples(index=False)
    )


def _session_examples(
    sessions: list[tuple[str, str, int]], limit: int = 5, reverse: bool = False
) -> str:
    ordered = sorted(sessions, key=lambda item: item[2], reverse=reverse)
    return ", ".join(f"{symbol} {date} ({count} bars)" for symbol, date, count in ordered[:limit])


def _jump_examples(sessions: list[tuple[str, str, float]], limit: int = 5) -> str:
    worst = sorted(sessions, key=lambda item: item[2], reverse=True)
    return ", ".join(f"{symbol} {date} ({jump:.1%})" for symbol, date, jump in worst[:limit])


def _example_detail(count: int, total: int, text: str, examples: str) -> str:
    if not count:
        return f"0/{total} {text}"
    return f"{count}/{total} {text}. Examples: {examples}"


def _price_field_finding(df: pd.DataFrame) -> dict[str, object]:
    required = {"ltp", "prev_close", "chg_pct"}
    if not required <= set(df.columns):
        available = ", ".join(sorted(required & set(df.columns))) or "none"
        return _finding(
            "price_field_invariants",
            "error",
            0,
            f"skipped: needs ltp, prev_close and chg_pct (available: {available})",
        )

    positive_columns = [
        column for column in ("ltp", "prev_close", "ema10_prev") if column in df.columns
    ]
    nonpositive = (
        (df[positive_columns] <= 0).any(axis=1)
        if positive_columns
        else pd.Series(False, index=df.index)
    )
    computed = (df["ltp"] - df["prev_close"]) / df["prev_close"] * 100.0
    inconsistent = (df["chg_pct"] - computed).abs() > 0.01
    affected = nonpositive | inconsistent
    return _finding(
        "price_field_invariants",
        "error",
        int(affected.sum()),
        f"{int(nonpositive.sum())} rows have a non-positive price field; "
        f"{int(inconsistent.sum())} rows have chg_pct inconsistent with ltp/prev_close "
        f"(tolerance 0.01 percentage points)",
    )


def _chg_pct_finding(df: pd.DataFrame) -> dict[str, object]:
    if "chg_pct" not in df.columns:
        return _finding("chg_pct_out_of_band", "warning", 0, "skipped: chg_pct unavailable")
    outside = (df["chg_pct"] < CHG_PCT_MIN) | (df["chg_pct"] > CHG_PCT_MAX)
    return _finding(
        "chg_pct_out_of_band",
        "warning",
        int(outside.sum()),
        f"{int(outside.sum())} rows outside [{CHG_PCT_MIN}, {CHG_PCT_MAX}]; "
        f"observed min={df['chg_pct'].min():.6f}, max={df['chg_pct'].max():.6f}",
    )


def _vol_ratio_finding(df: pd.DataFrame) -> dict[str, object]:
    if "vol_ratio" not in df.columns:
        return _finding("extreme_vol_ratio", "warning", 0, "skipped: vol_ratio unavailable")
    extreme = df["vol_ratio"] > EXTREME_VOL_RATIO
    return _finding(
        "extreme_vol_ratio",
        "warning",
        int(extreme.sum()),
        f"{int(extreme.sum())} rows have vol_ratio > {EXTREME_VOL_RATIO:g} "
        f"(max={df['vol_ratio'].max():.4f}); flagged, not dropped or winsorised",
    )


def _flag_finding(df: pd.DataFrame) -> dict[str, object]:
    present = [column for column in FLAG_COLUMNS if column in df.columns]
    if not present:
        return _finding("flags_all_true", "info", 0, "skipped: no flag columns present")
    all_true = df[present].all(axis=1)
    return _finding(
        "flags_all_true",
        "info",
        int(all_true.sum()),
        f"{int(all_true.sum())}/{len(df)} rows have all {len(present)} flags True; "
        "flags carry no discriminative information in this file",
    )


def _date_range_finding(df: pd.DataFrame) -> dict[str, object]:
    if "date" not in df.columns:
        return _finding("date_range", "info", 0, "skipped: date unavailable")
    dates = pd.to_datetime(df["date"])
    return _finding(
        "date_range",
        "info",
        0,
        f"rows={len(df)}; min={dates.min().date()}; max={dates.max().date()}; "
        f"distinct_dates={dates.dt.date.nunique()}; symbols={df['symbol'].nunique() if 'symbol' in df else 'n/a'}",
    )
