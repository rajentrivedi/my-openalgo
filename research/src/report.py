"""Markdown reports, chart PNGs and the run manifest for the research pipeline.

All 16 deliverables of ``research/prompt.txt`` §13 are produced here or by the
Task 2 data-quality writer, which this module wraps only to prepend an
EXPLORATORY status line (the audit itself is deliberately not reimplemented)::

    1  data quality / coverage   -> write_data_quality_report (Task 2)
    2  scanner behaviour         -> write_scanner_summary
    3  strategy comparison       -> write_strategy_comparison
    4  best candidates           -> write_strategy_comparison
    5  exact entry/exit rules    -> write_strategy_rules
    6  best scanner thresholds   -> write_conclusions (Stage 1 buckets)
    7  best intraday timeframe   -> write_conclusions (Stage 2 evidence)
    8  best entry-time window    -> write_conclusions (Stage 2 entry timestamps)
    9  stock rankings            -> write_stock_rankings
    10 equity curve              -> plot_equity_and_drawdown
    11 drawdown chart            -> plot_equity_and_drawdown
    12 monthly performance       -> plot_monthly_returns + write_conclusions
    13 OOS validation            -> write_conclusions
    14 robustness / sensitivity  -> write_robustness
    15 risks and limitations     -> write_conclusions
    16 final conclusions         -> write_conclusions

Every document carries an ``EXPLORATORY`` or ``VALIDATED`` status: exploratory
figures are research observations, never expectancy, and ``VALIDATED`` is used
only when the caller reports that the OOS acceptance gate cleared all five
conditions. A failed gate always writes the exact lowercase phrase
``no validated strategy found``.

Two evidence distinctions are load-bearing here:

* Stage 1 ``entry_hour`` is **degenerate** — every scanner sample is at 09:29 —
  so it cannot identify a trading time window. The "best trading time window"
  is derived exclusively from **Stage 2 actual entry timestamps** supplied via
  ``gate_results["trades"]`` / ``gate_results["entry_times"]``, and the report
  says so explicitly.
* Stage 1 MFE/MAE are true intraday excursions from the signal price; Task 10
  ranking MFE/MAE are *realised* entry-to-exit excursions (a lower bound). The
  two are never presented as interchangeable.

``gate_results`` accepts either a single gate outcome
(``{"gate": (passed, [reasons]), ...}``) or a mapping of named candidates to
such outcomes. Recognised optional keys on the single/candidate mapping are
``oos_metrics``, ``ci_low``/``ci_high`` (or ``ci``), ``stress``, ``monthly``,
``trades``, ``entry_times``, ``candidates``, ``buckets``,
``scanner_thresholds``, ``best_timeframe`` and ``risks``. Missing evidence is
reported as missing rather than filled with a flattering number.
"""

from __future__ import annotations

import hashlib
import math
import subprocess
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

import matplotlib

matplotlib.use("Agg")

import numpy as np  # noqa: E402
import pandas as pd  # noqa: E402
import yaml  # noqa: E402
from matplotlib.backends.backend_agg import FigureCanvasAgg  # noqa: E402
from matplotlib.figure import Figure  # noqa: E402

from research.src.backtest import BacktestResult  # noqa: E402
from research.src.data_audit import (  # noqa: E402
    write_data_quality_report as _task2_write_data_quality_report,
)
from research.src.stage1_screen import STAGE1_LABEL  # noqa: E402

__all__ = [
    "CONCLUSIONS",
    "EQUITY_DRAWDOWN_PNG",
    "MONTHLY_RETURNS_PNG",
    "REPORTS_DIR",
    "ROBUSTNESS",
    "RUN_MANIFEST",
    "SCANNER_SUMMARY",
    "STOCK_RANKINGS",
    "STRATEGY_COMPARISON",
    "STRATEGY_RULES",
    "plot_equity_and_drawdown",
    "plot_monthly_returns",
    "write_conclusions",
    "write_data_quality_report",
    "write_run_manifest",
    "write_robustness",
    "write_scanner_summary",
    "write_stock_rankings",
    "write_strategy_comparison",
    "write_strategy_rules",
]

EXPLORATORY = "EXPLORATORY"
VALIDATED = "VALIDATED"
DATA_QUALITY_STATUS = "**Status: EXPLORATORY — data quality audit, not a strategy result**"
RESEARCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RESEARCH_ROOT.parent
REPORTS_DIR = RESEARCH_ROOT / "reports"
CONFIG_PATH = RESEARCH_ROOT / "config" / "pipeline.yaml"

SCANNER_SUMMARY = "scanner_summary.md"
STRATEGY_COMPARISON = "strategy_comparison.md"
STRATEGY_RULES = "strategy_rules.md"
STOCK_RANKINGS = "stock_rankings.md"
ROBUSTNESS = "robustness.md"
CONCLUSIONS = "conclusions.md"
RUN_MANIFEST = "run_manifest.md"
EQUITY_DRAWDOWN_PNG = "equity_and_drawdown.png"
MONTHLY_RETURNS_PNG = "monthly_returns.png"

LEGEND = (
    "Labelling: `EXPLORATORY` means an observation from the research pass, not "
    "expectancy or a future-performance claim; `VALIDATED` requires every OOS "
    "acceptance condition to pass (see `conclusions.md`)."
)
DEGENERACY_NOTE = (
    "Stage 1 `entry_hour` is degenerate: every scanner signal is sampled at the "
    "09:29 15-minute bar close, so bucketing by it cannot identify a trading "
    "time window. The best trading time window is derived only from Stage 2 "
    "actual entry timestamps, not from Stage 1 buckets."
)
MFE_MAE_NOTE = (
    "Stage 1 MFE/MAE are true intraday excursions from the signal price; the "
    "per-stock ranking and window MFE/MAE are realised entry-to-exit "
    "excursions (a lower bound). They are not interchangeable."
)

# (label, inclusive start minute, exclusive end minute, feasible for entry)
ENTRY_WINDOWS: tuple[tuple[str, int, int, bool], ...] = (
    ("09:15–09:30", 9 * 60 + 15, 9 * 60 + 30, False),
    ("09:30–10:00", 9 * 60 + 30, 10 * 60, True),
    ("10:00–10:30", 10 * 60, 10 * 60 + 30, True),
    ("10:30–11:30", 10 * 60 + 30, 11 * 60 + 30, True),
    ("11:30–13:30", 11 * 60 + 30, 13 * 60 + 30, True),
    ("13:30–14:30", 13 * 60 + 30, 14 * 60 + 30, True),
    ("14:30–15:15", 14 * 60 + 30, 15 * 60 + 15, True),
)
MIN_WINDOW_TRADES = 2
MIN_BUCKET_EVENTS = 30

BASELINE_RISKS: tuple[str, ...] = (
    "The scanner CSV is restricted to chg_pct 2.0-2.999%, so the 1%, 1.5% and "
    "4% price-change thresholds in prompt section 5 cannot be tested from it.",
    "478 of 2,530 signal sessions in the source DuckDB have fewer than the "
    "expected 375 one-minute bars (minimum 327). Short sessions are retained "
    "and never padded or excluded; a stop or target can fire only on a bar "
    "that exists, and every open position is squared off at the last "
    "available bar's close. The short-session count (478) must be reported "
    "with any result; there is no excluded-session count.",
    "prev_volume provenance is unverified: it may be the prior session's "
    "09:29 cumulative volume or that session's full-day total. The audit "
    "computes both candidates and their ratios; extreme vol_ratio values are "
    "flagged, never dropped or winsorised.",
    "Cost rates were sourced from public broker tariff pages accessed "
    "2026-11-29 and may change; slippage_bps/spread_bps are model assumptions, "
    "not observed execution prices, and the stress test holds quantity fixed "
    "so it cannot reproduce position resizing or daily-loss gate effects.",
    "Shorts assume borrow is available and no price-band filter is applied; "
    "neither assumption is verified. Corporate-action and price-adjustment "
    "status of the DuckDB bars is also unverified (the jump scan is indicative).",
    "The 09:29 signal makes a 09:15-09:30 entry impossible, and Stage 1 "
    "entry_hour buckets are degenerate; entry-time evidence is Stage 2 only.",
    "Stage 1 figures are exploratory event counts, not costs or expectancy; "
    "no result is a live performance claim and no trading is executed.",
)


# --- small rendering helpers -------------------------------------------------


def _fmt(value: object) -> str:
    """Stable, human-readable cell text for scalars (including NaN/inf)."""
    if value is None:
        return "n/a"
    if isinstance(value, (bool, np.bool_)):
        return "yes" if bool(value) else "no"
    if isinstance(value, (int, np.integer)):
        return str(int(value))
    if isinstance(value, (float, np.floating)):
        number = float(value)
        if math.isnan(number):
            return "n/a"
        if math.isinf(number):
            return "+inf" if number > 0 else "-inf"
        return f"{number:.4g}"
    if isinstance(value, pd.Timestamp):
        return str(value)
    text = str(value)
    return "n/a" if text in {"", "NaT", "<NA>", "nan", "None"} else text


def _table(headers: Sequence[str], rows: Sequence[Sequence[object]]) -> list[str]:
    """Render a markdown table; empty row sets still produce a valid header."""
    return [
        "| " + " | ".join(str(header) for header in headers) + " |",
        "| " + " | ".join("---" for _ in headers) + " |",
        *("| " + " | ".join(_fmt(cell) for cell in row) + " |" for row in rows),
    ]


def _header(title: str, status: str, note: str) -> list[str]:
    """Common preamble so every report carries a status and the label legend."""
    return [
        f"# {title}",
        "",
        f"**Status: {status}**",
        "",
        LEGEND,
        "",
        note,
        "",
    ]


def _write(path: Path, lines: Sequence[str]) -> None:
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text("\n".join(lines).rstrip() + "\n", encoding="utf-8")


def _frame(value: object, columns: Sequence[str] | None = None) -> pd.DataFrame:
    """Accept a DataFrame or an iterable of rows/mappings without mutating it."""
    if isinstance(value, pd.DataFrame):
        return value
    if value is None:
        return pd.DataFrame(columns=list(columns or ()))
    if isinstance(value, Mapping) or isinstance(value, str):
        rows = [value]
    else:
        try:
            rows = list(value)  # type: ignore[arg-type]
        except TypeError:
            rows = [value]
    return pd.DataFrame(rows)


def _columns(frame: pd.DataFrame, preferred: Sequence[str]) -> list[str]:
    return [column for column in preferred if column in frame.columns]


def _config() -> dict[str, Any]:
    """Pinned config, used only for labels (gate multiplier / bands)."""
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def _gate_multiplier() -> float | None:
    try:
        return float(_config()["gate"]["slippage_multiplier"])
    except (OSError, KeyError, TypeError, ValueError):
        return None


def _finite_float(value: object) -> float | None:
    """Numeric value only when finite; NaN/None/non-numeric fail the guard."""
    if value is None:
        return None
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return None
    return number if math.isfinite(number) else None


# --- report writers ----------------------------------------------------------


def write_data_quality_report(findings: pd.DataFrame, path: Path) -> None:
    """Delegate to Task 2's writer, then label its output EXPLORATORY.

    The audit logic and finding schema stay in ``research/src/data_audit.py``;
    this wrapper only prepends a status line to the file Task 2 wrote so every
    generated document carries an explicit EXPLORATORY / VALIDATED status.
    """
    path = Path(path)
    _task2_write_data_quality_report(findings, path)
    text = path.read_text(encoding="utf-8")
    if DATA_QUALITY_STATUS not in text:
        path.write_text(DATA_QUALITY_STATUS + "\n\n" + text, encoding="utf-8")


def write_scanner_summary(buckets: pd.DataFrame, path: Path) -> None:
    """Write the Stage 1 scanner-behaviour table and its exploratory leaders."""
    frame = _frame(buckets)
    lines = _header(
        "Scanner behaviour summary (Stage 1)",
        f"EXPLORATORY — {STAGE1_LABEL}",
        "Aggregated by `bucket_screen` from the accepted 09:29 signals. These "
        "are uncosted event statistics, not expectancy, and must not be read "
        "as a validated strategy result.",
    )
    preferred = [
        "chg_pct_bucket",
        "vol_ratio_bucket",
        "rsi_bucket",
        "entry_hour",
        "n_events",
        "continuation_rate",
        "avg_forward_return_pct",
        "avg_mfe_pct",
        "avg_mae_pct",
    ]
    columns = _columns(frame, preferred)
    if frame.empty or not columns:
        lines.extend(
            ["No Stage 1 buckets were supplied; scanner behaviour is not established.", ""]
        )
    else:
        lines.extend(["## Bucket statistics (exploratory)", ""])
        lines.extend(_table(columns, frame[columns].itertuples(index=False, name=None)))
        lines.extend(["", "## Best scanner thresholds (exploratory, not expectancy)", ""])
        for dimension, label in (
            ("chg_pct_bucket", "price-change"),
            ("vol_ratio_bucket", "relative-volume"),
            ("rsi_bucket", "RSI"),
        ):
            best, row = _best_bucket(frame, dimension)
            if best is None:
                lines.append(f"- Best {label} bucket: not established from evidence.")
            else:
                lines.append(
                    f"- Best {label} bucket: `{best}` "
                    f"(avg forward return {_fmt(row.get('avg_forward_return_pct'))}%, "
                    f"{_fmt(row.get('n_events'))} events; exploratory only)."
                )
        lines.append("")
    lines.extend([DEGENERACY_NOTE, "", MFE_MAE_NOTE, ""])
    _write(path, lines)


def write_strategy_comparison(rows: object, path: Path) -> None:
    """Write the strategy comparison table and an explicitly exploratory shortlist."""
    frame = _frame(rows)
    lines = _header(
        "Strategy comparison",
        "EXPLORATORY — candidate ranking, not a validated result",
        "Rows are Stage 2 candidate results supplied by the caller. Ranking them "
        "by expectancy does not validate them; only the OOS gate in "
        "`conclusions.md` can do that.",
    )
    preferred = [
        "rule",
        "strategy",
        "params",
        "direction",
        "timeframe_minutes",
        "total_trades",
        "oos_trades",
        "win_rate",
        "expectancy",
        "profit_factor",
        "max_drawdown",
        "max_drawdown_pct",
        "status",
    ]
    columns = _columns(frame, preferred) or list(frame.columns)
    lines.extend(["## All candidates", ""])
    if frame.empty:
        lines.append("No candidate results were supplied.")
    else:
        lines.extend(_table(columns, frame[columns].itertuples(index=False, name=None)))
    lines.extend(["", "## Best-performing strategy candidates (exploratory)", ""])
    if frame.empty:
        lines.append("No candidates to rank.")
    elif "expectancy" in frame.columns:
        numeric = pd.to_numeric(frame["expectancy"], errors="coerce")
        ordered = frame.assign(_rank_key=numeric).sort_values(
            "_rank_key", ascending=False, kind="stable"
        )
        for position, (_, row) in enumerate(ordered.head(5).iterrows(), start=1):
            label = _fmt(row.get("rule", row.get("strategy", row.get("params", position))))
            lines.append(
                f"{position}. `{label}` — expectancy {_fmt(row['expectancy'])}, "
                f"trades {_fmt(row.get('total_trades', row.get('oos_trades', 'n/a')))} "
                "(exploratory until the gate passes)."
            )
    else:
        lines.append("No expectancy column: candidates cannot be ranked by evidence.")
    lines.extend(["", MFE_MAE_NOTE, ""])
    _write(path, lines)


def write_strategy_rules(
    entry_rules: Mapping[str, Mapping[str, Any]],
    exit_specs: Mapping[str, Mapping[str, Any]],
    path: Path,
    unevaluated: Sequence[str] = (),
) -> None:
    """Write every entry preset and exit variant, flagging any not evaluated."""
    lines = _header(
        "Exact entry and exit rules",
        "EXPLORATORY — rule specification, not a performance claim",
        "These are the deterministic presets from Tasks 7-8. Entries fire at "
        "the next available bar open after the trigger bar; stops win when a "
        "bar touches both stop and target; no overnight position is kept.",
    )
    lines.extend(["## Entry presets", ""])
    entry_rows = [
        (name, ", ".join(f"{key}={_fmt(value)}" for key, value in sorted(rule.items())))
        for name, rule in sorted(entry_rules.items())
    ]
    lines.extend(
        _table(["Rule", "Fields"], entry_rows) if entry_rows else ["No entry presets supplied."]
    )
    lines.extend(["", "## Exit variants", ""])
    exit_rows = [
        (name, ", ".join(f"{key}={_fmt(value)}" for key, value in sorted(spec.items())))
        for name, spec in sorted(exit_specs.items())
    ]
    lines.extend(
        _table(["Variant", "Fields"], exit_rows) if exit_rows else ["No exit variants supplied."]
    )
    lines.extend(
        [
            "",
            "Time / EMA / VWAP exits decide on the signal bar and fill at the "
            "next bar's open; stop, target and EOD fills use their stated prices.",
            "",
        ]
    )
    if unevaluated:
        lines.extend(
            [
                "## Variants NOT evaluated (no reference level)",
                "",
                "The following presets are specified above but were **not tested**: "
                + ", ".join(f"`{name}`" for name in unevaluated)
                + ". The engine has no opening-range or previous-candle reference "
                "level on the entry, so these variants would reduce to `fixed_2r`; "
                "they are excluded from shortlist ranking and no result is claimed "
                "for them.",
                "",
            ]
        )
    lines.extend([DEGENERACY_NOTE, ""])
    _write(path, lines)


def write_stock_rankings(df: pd.DataFrame, path: Path) -> None:
    """Write per-symbol rankings, keeping insufficient samples unranked."""
    frame = _frame(df)
    lines = _header(
        "Stock-specific performance rankings",
        "EXPLORATORY — per-symbol observations, not validated expectancy",
        "Ranked only when the per-symbol sample is sufficient; every ranked "
        "win rate carries a Wilson 95% confidence interval.",
    )
    preferred = [
        "rank",
        "symbol",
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
    ]
    columns = _columns(frame, preferred) or list(frame.columns)
    ranked = frame.loc[frame["status"] == "ranked"] if "status" in frame.columns else frame
    unranked = (
        frame.loc[frame["status"] != "ranked"] if "status" in frame.columns else frame.iloc[0:0]
    )
    lines.extend(["## Ranked symbols", ""])
    if ranked.empty:
        lines.append("No symbol reached the minimum trade count; nothing is ranked.")
    else:
        lines.extend(_table(columns, ranked[columns].itertuples(index=False, name=None)))
    lines.extend(["", "## Insufficient sample (reported, not ranked)", ""])
    if unranked.empty:
        lines.append("None.")
    else:
        lines.extend(_table(columns, unranked[columns].itertuples(index=False, name=None)))
    lines.extend(
        [
            "",
            "Wilson 95% intervals are on win rate, not on expectancy. A symbol "
            "with a wide interval or `insufficient_sample` status must not be "
            "treated as a reliable performer.",
            "",
            MFE_MAE_NOTE,
            "",
            "Stage 1 signal-level MFE/MAE (true intraday extremes) are in "
            "`scanner_summary.md`; do not substitute the realised ranking "
            "columns above for them.",
            "",
        ]
    )
    _write(path, lines)


def write_robustness(
    sensitivity: pd.DataFrame,
    stress: pd.DataFrame,
    path: Path,
    walk_forward: Sequence[Mapping[str, Any]] = (),
) -> None:
    """Write OOS sensitivity, fixed-exposure stress and rolling-fold tables."""
    sens = _frame(
        sensitivity,
        [
            "params",
            "total_trades",
            "expectancy",
            "profit_factor",
            "max_drawdown_pct",
            "dominance_share",
            "fragile",
        ],
    )
    stressed = _frame(stress, ["multiplier", "expectancy"])
    lines = _header(
        "Robustness and sensitivity analysis",
        "EXPLORATORY — diagnostics from OOS results",
        "Sensitivity and stress tables use OOS-only results; the walk-forward "
        "table uses research and validation dates only. Fragility is one "
        "parameter level holding more than half of total positive profit "
        "contribution; the gate, not this table, decides validation.",
    )
    lines.extend(["## Parameter sensitivity", ""])
    sens_columns = _columns(
        sens,
        [
            "params",
            "total_trades",
            "expectancy",
            "profit_factor",
            "max_drawdown_pct",
            "dominance_share",
            "fragile",
        ],
    )
    if sens.empty or not sens_columns:
        lines.append("No sensitivity results supplied.")
    else:
        lines.extend(_table(sens_columns, sens[sens_columns].itertuples(index=False, name=None)))
        fragile = (
            sens.loc[sens["fragile"].astype(bool), "params"].tolist()
            if "fragile" in sens.columns
            else []
        )
        lines.extend(
            [
                "",
                "Fragile levels (dominance_share > 0.5 of positive profit "
                f"contribution): {', '.join(_fmt(item) for item in fragile) if fragile else 'none flagged'}.",
            ]
        )
    lines.extend(["", "## Cost / slippage stress", ""])
    stress_columns = _columns(stressed, ["multiplier", "expectancy"])
    if stressed.empty or not stress_columns:
        lines.append("No stress results supplied.")
    else:
        lines.extend(
            _table(stress_columns, stressed[stress_columns].itertuples(index=False, name=None))
        )
        multiplier = _gate_multiplier()
        row = (
            stressed.loc[pd.to_numeric(stressed["multiplier"], errors="coerce") == multiplier]
            if multiplier is not None and "multiplier" in stressed.columns
            else stressed.iloc[0:0]
        )
        if row.empty:
            lines.append(
                "Gate-multiplier stress row was not supplied; gate evidence is incomplete."
            )
        else:
            first = row.iloc[0]
            lines.append(
                f"Gate-multiplier row ({_fmt(multiplier)}x): expectancy "
                f"{_fmt(first.get('expectancy'))}; it must be strictly positive."
            )
    lines.extend(["", "## Walk-forward folds", ""])
    folds = list(walk_forward)
    if not folds:
        lines.append("No walk-forward folds were supplied; robustness is not established.")
    else:
        columns = (
            "candidate",
            "fold",
            "train_start",
            "train_end",
            "train_trades",
            "train_expectancy",
            "test_start",
            "test_end",
            "test_trades",
            "test_expectancy",
        )
        lines.extend(
            _table(columns, (tuple(_fmt(row.get(column)) for column in columns) for row in folds))
        )
        candidates = len({row.get("candidate") for row in folds})
        lines.extend(
            [
                "",
                f"{len(folds)} fold rows across {candidates} frozen candidates. "
                "Windows are rolling with non-overlapping test dates, built from "
                "research and validation dates only; OOS stays untouched. Train "
                "expectancy is an in-sample diagnostic, test expectancy the "
                "rolling observation. No fold reselects a rule or exit: the "
                "frozen shortlist is never altered, and a fold is not a gate pass.",
            ]
        )
    lines.extend(
        [
            "",
            "The stress test re-costs each recorded trade at fixed exposure "
            "(quantity and fees recomputed on scaled fills). It is an analytic "
            "re-cost, not a fresh backtest: position resizing and daily-loss "
            "gate changes from a full replay are out of scope.",
            "",
            MFE_MAE_NOTE,
            "",
        ]
    )
    _write(path, lines)


# --- conclusions (deliverables 4, 6, 7, 8, 12, 13, 15, 16) -------------------


def _as_reasons(value: object) -> list[str]:
    if value is None:
        return []
    if isinstance(value, str):
        return [value]
    if isinstance(value, Mapping):
        return [f"{key}: {_fmt(item)}" for key, item in value.items()]
    if isinstance(value, (list, tuple, set)):
        return [str(item) for item in value]
    return [_fmt(value)]


def _gate_value(payload: object) -> tuple[bool, list[str]]:
    """Parse a gate outcome from a mapping, a bare ``(bool, reasons)`` or a bool.

    A non-empty sequence is never coerced to ``True``: only an explicit bool
    flag in position 0 of a two-element tuple/list can report a pass. Anything
    else fails closed with a reason.
    """
    if isinstance(payload, Mapping):
        gate = payload.get("gate")
        if gate is not None:
            return _gate_value(gate)
        keys = {"passed", "ok", "reasons", "failed_reasons"} & set(payload)
        if not keys:
            return False, ["no gate outcome supplied"]
        passed = bool(payload.get("passed", payload.get("ok", False)))
        reasons = _as_reasons(payload.get("reasons", payload.get("failed_reasons")))
        return passed, reasons
    if (
        isinstance(payload, (tuple, list))
        and len(payload) == 2
        and isinstance(payload[0], (bool, np.bool_))
    ):
        return bool(payload[0]), _as_reasons(payload[1])
    if isinstance(payload, (bool, np.bool_)):
        return bool(payload), []
    return False, [f"unrecognised gate outcome: {_fmt(payload)}"]


def _is_gate_candidate(value: object) -> bool:
    """Only explicit gate outcomes are candidates; evidence keys are not."""
    if isinstance(value, (pd.DataFrame, pd.Series, str, bytes)):
        return False
    if isinstance(value, Mapping):
        return bool({"gate", "passed", "ok", "reasons", "failed_reasons"} & set(value))
    if isinstance(value, (tuple, list)):
        return len(value) == 2 and isinstance(value[0], (bool, np.bool_))
    return isinstance(value, (bool, np.bool_))


def _outcomes(gate_results: object) -> list[tuple[str, bool, list[str], Mapping[str, Any]]]:
    """Normalise single, bare-tuple, list and per-candidate gate result shapes."""
    if isinstance(gate_results, Mapping):
        if {"gate", "passed", "ok", "reasons", "failed_reasons"} & set(gate_results):
            passed, reasons = _gate_value(gate_results)
            return [("strategy", passed, reasons, gate_results)]
        entries: list[tuple[str, bool, list[str], Mapping[str, Any]]] = []
        for name, value in gate_results.items():
            # Evidence keys (buckets, trades, monthly, ...) are not candidates;
            # treating a non-empty sequence as a truthy gate would falsely
            # validate, and treating it as a failed candidate would hide the
            # evidence payload.
            if not _is_gate_candidate(value):
                continue
            passed, reasons = _gate_value(value)
            payload = value if isinstance(value, Mapping) else {}
            entries.append((str(name), passed, reasons, payload))
        if entries:
            return entries
        passed, reasons = _gate_value(gate_results)
        return [("strategy", passed, reasons, gate_results)]
    if isinstance(gate_results, (list, tuple)):
        if len(gate_results) == 2 and isinstance(gate_results[0], (bool, np.bool_)):
            passed, reasons = _gate_value(gate_results)
            return [("strategy", passed, reasons, {})]
        entries = []
        for position, value in enumerate(gate_results, start=1):
            passed, reasons = _gate_value(value)
            payload = value if isinstance(value, Mapping) else {}
            name = str(payload.get("name", payload.get("rule", position)))
            entries.append((name, passed, reasons, payload))
        return entries
    passed, reasons = _gate_value(gate_results)
    return [("strategy", passed, reasons, {})]


def _best_bucket(frame: pd.DataFrame, dimension: str) -> tuple[str | None, Mapping[str, Any]]:
    """Exploratory leader for one bucket dimension, requiring a minimum sample."""
    if frame.empty or dimension not in frame.columns:
        return None, {}
    metric = "avg_forward_return_pct"
    work = frame.dropna(subset=[dimension]).copy()
    if work.empty:
        return None, {}
    if metric in work.columns:
        work[metric] = pd.to_numeric(work[metric], errors="coerce")
        work = work.dropna(subset=[metric])
    if work.empty:
        return None, {}
    if "n_events" in work.columns:
        eligible = work[
            pd.to_numeric(work["n_events"], errors="coerce").fillna(0) >= MIN_BUCKET_EVENTS
        ]
        if not eligible.empty:
            work = eligible
    if metric in work.columns:
        row = work.loc[work[metric].idxmax()]
    else:
        row = work.iloc[0]
    return _fmt(row[dimension]), row


def _ci_bounds(payload: Mapping[str, Any]) -> tuple[object, object]:
    if "ci_low" in payload or "ci_high" in payload:
        return payload.get("ci_low"), payload.get("ci_high")
    ci = payload.get("ci")
    if isinstance(ci, (tuple, list)) and len(ci) == 2:
        return ci[0], ci[1]
    return None, None


def _records(value: object) -> list[dict[str, object]]:
    """Turn Stage 2 trades / entry timestamps into window-aggregation records."""
    if value is None:
        return []
    if isinstance(value, pd.DataFrame):
        rows: list[dict[str, object]] = []
        for _, row in value.iterrows():
            timestamp = row.get("timestamp", row.get("entry_timestamp"))
            if timestamp is None or pd.isna(timestamp):
                continue
            rows.append(
                {
                    "timestamp": timestamp,
                    "pnl_net": row.get("pnl_net", np.nan),
                    "mfe": row.get("mfe", np.nan),
                    "mae": row.get("mae", np.nan),
                }
            )
        return rows
    if isinstance(value, Mapping):
        return _records([value])
    records: list[dict[str, object]] = []
    for item in value if isinstance(value, (list, tuple)) else [value]:
        if isinstance(item, Mapping):
            timestamp = item.get("timestamp", item.get("entry_timestamp"))
            records.append(
                {
                    "timestamp": timestamp,
                    "pnl_net": item.get("pnl_net", np.nan),
                    "mfe": item.get("mfe", np.nan),
                    "mae": item.get("mae", np.nan),
                }
            )
            continue
        if isinstance(item, (datetime, np.datetime64, str)):
            timestamp = item  # bare entry timestamp, no P&L attached
        else:
            timestamp = getattr(item, "timestamp", None)
        if timestamp is None:
            continue
        pnl = getattr(item, "pnl_net", np.nan)
        mfe = getattr(item, "mfe", np.nan)
        mae = getattr(item, "mae", np.nan)
        if (mfe is None or (isinstance(mfe, float) and math.isnan(mfe))) and all(
            hasattr(item, field) for field in ("direction", "price", "exit_price")
        ):
            price = abs(float(item.price))
            move = (-1.0 if str(item.direction).lower() == "short" else 1.0) * (
                float(item.exit_price) - float(item.price)
            )
            excursion = move / price * 100.0 if price else 0.0
            mfe, mae = max(excursion, 0.0), max(-excursion, 0.0)
        records.append({"timestamp": timestamp, "pnl_net": pnl, "mfe": mfe, "mae": mae})
    return records


def _minute_of(value: object) -> int | None:
    try:
        stamp = pd.Timestamp(value)
    except (TypeError, ValueError):
        return None
    if pd.isna(stamp):
        return None
    return stamp.hour * 60 + stamp.minute


def _window_stats(records: Sequence[Mapping[str, object]]) -> list[dict[str, object]]:
    stats: list[dict[str, object]] = []
    for label, start, end, feasible in ENTRY_WINDOWS:
        selected = [
            record
            for record in records
            if (minute := _minute_of(record.get("timestamp"))) is not None and start <= minute < end
        ]
        nets = [
            float(record["pnl_net"])
            for record in selected
            if pd.notna(record.get("pnl_net")) and math.isfinite(float(record["pnl_net"]))
        ]
        mfes = [
            float(r["mfe"])
            for r in selected
            if pd.notna(r.get("mfe")) and math.isfinite(float(r["mfe"]))
        ]
        maes = [
            float(r["mae"])
            for r in selected
            if pd.notna(r.get("mae")) and math.isfinite(float(r["mae"]))
        ]
        wins = [net for net in nets if net > 0]
        losses = [net for net in nets if net < 0]
        stats.append(
            {
                "window": label,
                "trades": len(selected),
                "win_rate": len(wins) / len(nets) if nets else np.nan,
                "expectancy": float(np.mean(nets)) if nets else np.nan,
                "profit_factor": (float(np.sum(wins)) / -float(np.sum(losses)))
                if losses and np.sum(losses) < 0
                else (math.inf if wins else np.nan),
                "mfe": float(np.mean(mfes)) if mfes else np.nan,
                "mae": float(np.mean(maes)) if maes else np.nan,
                "feasible": feasible,
            }
        )
    return stats


def _best_window(stats: Sequence[Mapping[str, object]]) -> str | None:
    eligible = [row for row in stats if row["feasible"] and int(row["trades"]) >= MIN_WINDOW_TRADES]
    if not eligible:
        eligible = [row for row in stats if row["feasible"] and int(row["trades"]) > 0]
    if not eligible:
        return None
    with_expectancy = [row for row in eligible if pd.notna(row["expectancy"])]
    pool = with_expectancy or eligible
    # Only entry timestamps may be available; then counts, not P&L, pick the
    # window and the report says expectancy is not established.
    best = (
        max(pool, key=lambda row: (float(row["expectancy"]), int(row["trades"])))
        if with_expectancy
        else max(pool, key=lambda row: int(row["trades"]))
    )
    return str(best["window"])


def write_conclusions(gate_results: object, path: Path) -> None:
    """Write OOS validation, evidence-based choices, risks and final conclusions."""
    outcomes = _outcomes(gate_results)
    reported_pass = any(passed for _, passed, _, _ in outcomes)
    primary: Mapping[str, Any] = next(
        (payload for _, passed, _, payload in outcomes if passed),
        outcomes[0][3] if outcomes else {},
    )

    # A caller-reported pass is not sufficient: the OOS expectancy CI must
    # exclude zero, and the pinned gate-multiplier stress row must stay
    # positive when one is supplied. Otherwise the report fails closed.
    ci_low, _ = _ci_bounds(primary)
    ci_value = _finite_float(ci_low)
    ci_ok = ci_value is not None and ci_value > 0.0
    stress = _frame(primary.get("stress"), ["multiplier", "expectancy"])
    gate_multiplier = _gate_multiplier()
    stress_ok = True
    if (
        not stress.empty
        and gate_multiplier is not None
        and "multiplier" in stress.columns
        and "expectancy" in stress.columns
    ):
        row = stress.loc[pd.to_numeric(stress["multiplier"], errors="coerce") == gate_multiplier]
        if not row.empty:
            stressed = _finite_float(row.iloc[0]["expectancy"])
            stress_ok = stressed is not None and stressed > 0.0
    validated = reported_pass and ci_ok and stress_ok
    status = (
        "VALIDATED — acceptance gate cleared"
        if validated
        else "EXPLORATORY — no validated strategy found"
    )
    lines = _header(
        "Final research conclusions",
        status,
        "Every figure below is either an OOS result that cleared the five "
        "acceptance conditions or is explicitly labelled exploratory.",
    )

    lines.extend(["## Out-of-sample validation results", ""])
    if outcomes:
        lines.extend(
            _table(
                ["Candidate", "Gate", "Failed conditions"],
                [
                    (name, "PASS" if passed else "FAIL", "; ".join(reasons) or "none")
                    for name, passed, reasons, _ in outcomes
                ],
            )
        )
    else:
        lines.append("No gate evidence was supplied; nothing can be validated.")
    if reported_pass and not validated:
        withheld: list[str] = []
        if not ci_ok:
            withheld.append("the 95% CI lower bound is missing, non-finite or not > 0")
        if not stress_ok:
            withheld.append("the gate-multiplier stress expectancy is not positive")
        lines.extend(
            [
                "",
                "The caller reported PASS, but VALIDATED status is withheld "
                f"because {'; '.join(withheld)}. Status is forced to EXPLORATORY.",
            ]
        )

    metrics = primary.get("oos_metrics")
    if isinstance(metrics, Mapping):
        lines.extend(["", "### OOS metrics (net of costs)", ""])
        lines.extend(
            _table(["Metric", "Value"], [(key, _fmt(value)) for key, value in metrics.items()])
        )
    else:
        lines.extend(["", "No OOS metric mapping was supplied.", ""])
    ci_low, ci_high = _ci_bounds(primary)
    lines.extend(
        [
            "",
            f"95% CI on OOS expectancy: lower {_fmt(ci_low)}, upper {_fmt(ci_high)}. "
            "The lower bound must be strictly above zero for the gate to pass; "
            "if it is missing the gate must fail.",
        ]
    )

    buckets = primary.get("buckets")
    overrides = primary.get("scanner_thresholds")
    lines.extend(["", "## Best scanner thresholds (Stage 1, exploratory)", ""])
    threshold_map = overrides if isinstance(overrides, Mapping) else {}
    for dimension, label in (
        ("chg_pct_bucket", "price-change"),
        ("vol_ratio_bucket", "relative-volume"),
        ("rsi_bucket", "RSI"),
    ):
        override = threshold_map.get(dimension, threshold_map.get(dimension.split("_bucket")[0]))
        best, row = _best_bucket(_frame(buckets), dimension)
        if override is not None:
            lines.append(f"- Best {label} threshold (supplied evidence): `{_fmt(override)}`.")
        elif best is not None:
            lines.append(
                f"- Best {label} bucket: `{best}` (avg forward return "
                f"{_fmt(row.get('avg_forward_return_pct'))}%, "
                f"{_fmt(row.get('n_events'))} events; exploratory, not expectancy)."
            )
        else:
            lines.append(f"- Best {label} threshold: not established from evidence.")
    lines.extend(["", DEGENERACY_NOTE, ""])

    lines.extend(["## Best intraday timeframe", ""])
    timeframe = primary.get("best_timeframe")
    if timeframe is None:
        candidates = _frame(primary.get("candidates"))
        if not candidates.empty and "expectancy" in candidates.columns:
            numeric = pd.to_numeric(candidates["expectancy"], errors="coerce")
            winner = candidates.loc[numeric.idxmax()]
            timeframe = _fmt(
                winner.get("timeframe_minutes", winner.get("rule", winner.get("params")))
            )
    lines.append(
        f"- Best intraday timeframe: `{_fmt(timeframe)}` (Stage 2 evidence)."
        if timeframe is not None
        else "- Best intraday timeframe: not established from evidence."
    )

    lines.extend(["", "## Best trading time window (Stage 2 actual entry timestamps)", ""])
    lines.extend([DEGENERACY_NOTE, ""])
    trades = primary.get("trades")
    entry_times = primary.get("entry_times")
    records = _records(trades) or _records(entry_times)
    if not records:
        lines.append("No Stage 2 entry timestamps were supplied; no window is established.")
    else:
        stats = _window_stats(records)
        window_columns = [
            "window",
            "trades",
            "win_rate",
            "expectancy",
            "profit_factor",
            "mfe",
            "mae",
        ]
        lines.extend(
            _table(window_columns, [[row[column] for column in window_columns] for row in stats])
        )
        best_window = _best_window(stats)
        if best_window is None:
            lines.append(
                "No window reached the minimum sample; the best window is not established from evidence."
            )
        else:
            best = next(row for row in stats if row["window"] == best_window)
            lines.append(
                f"**Best trading time window: {best_window}** — "
                f"{_fmt(best['trades'])} trades, expectancy {_fmt(best['expectancy'])}, "
                f"win rate {_fmt(best['win_rate'])}. Chosen from Stage 2 entry "
                "timestamps and net P&L, not Stage 1 `entry_hour` buckets."
            )
            if all(pd.isna(row["expectancy"]) for row in stats if row["feasible"]):
                lines.append(
                    "Only entry counts are available; expectancy by window is not established from evidence."
                )
        lines.extend(
            [
                "",
                "The 09:15–09:30 window is impossible by construction: the "
                "09:29 signal precedes it and the earliest entry is 09:30.",
                MFE_MAE_NOTE,
                "",
            ]
        )

    lines.extend(["## Monthly performance analysis", ""])
    monthly = _frame(primary.get("monthly"))
    if monthly.empty and records:
        groups: dict[str, list[float]] = {}
        for record in records:
            timestamp = pd.Timestamp(record["timestamp"])
            if pd.isna(timestamp):
                continue
            key = timestamp.strftime("%Y-%m")
            value = record.get("pnl_net")
            if pd.notna(value):
                groups.setdefault(key, []).append(float(value))
        monthly = pd.DataFrame(
            [
                {"month": key, "trades": len(values), "pnl_net": float(np.sum(values))}
                for key, values in sorted(groups.items())
            ]
        )
    if monthly.empty:
        lines.append("No monthly P&L data was supplied.")
    else:
        lines.extend(_table(list(monthly.columns), monthly.itertuples(index=False, name=None)))
    lines.extend(
        [
            "",
            f"See `{MONTHLY_RETURNS_PNG}` for the monthly chart and "
            f"`{EQUITY_DRAWDOWN_PNG}` for equity and drawdown (deliverables 10-12).",
            "",
        ]
    )

    lines.extend(["## Why it worked / under which conditions it failed", ""])
    if validated:
        stressed_expectancy = "n/a"
        if not stress.empty and gate_multiplier is not None:
            row = stress.loc[
                pd.to_numeric(stress["multiplier"], errors="coerce") == gate_multiplier
            ]
            if not row.empty:
                stressed_expectancy = _fmt(row.iloc[0]["expectancy"])
        lines.extend(
            [
                f"The candidate `{_fmt(next((name for name, passed, _, _ in outcomes if passed), 'strategy'))}` "
                "cleared the OOS gate: the edge survived the chronological holdout "
                f"and a {_fmt(gate_multiplier)}x slippage/spread stress "
                f"(expectancy {stressed_expectancy}).",
                "It fails when OOS trade count, the expectancy CI, profit "
                "factor, drawdown or doubled-slippage expectancy no longer meet "
                "the gate, when one parameter level dominates profits, or when "
                "costs/borrow assumptions above do not hold.",
            ]
        )
    else:
        lines.extend(
            [
                "No strategy is recommended. Exploratory leaders are not "
                "evidence of future profitability, and no validated strategy "
                "exists under the pinned gate.",
            ]
        )

    lines.extend(["## Risks and limitations", ""])
    for risk in BASELINE_RISKS:
        lines.append(f"- {risk}")
    caller_risks = _as_reasons(primary.get("risks"))
    for risk in caller_risks:
        lines.append(f"- {risk}")
    lines.extend(["", "## Final conclusions", ""])
    if validated:
        lines.append(
            "A strategy candidate cleared all five OOS conditions. Treat it "
            "as VALIDATED only within the stated data, cost and borrow "
            "assumptions; rerun the pinned pipeline on new data before use."
        )
    else:
        lines.append(
            "no validated strategy found. The exploratory screen and any "
            "candidate comparison are research artifacts only."
        )
    _write(path, lines)


# --- charts ------------------------------------------------------------------


def _figure(width: float = 9.0, height: float = 5.0) -> Figure:
    """Create a non-interactive Agg figure (no pyplot global state)."""
    figure = Figure(figsize=(width, height), layout="constrained")
    FigureCanvasAgg(figure)
    return figure


def _drawdown_series(curve: pd.Series) -> pd.Series:
    """Peak-to-trough drawdown in rupees from the marked equity curve."""
    if curve.empty:
        return pd.Series(dtype=float)
    peak = curve.cummax()
    return curve - peak


def _save_png(figure: Figure, out_dir: Path, name: str) -> None:
    out_dir = Path(out_dir)
    out_dir.mkdir(parents=True, exist_ok=True)
    figure.savefig(out_dir / name, dpi=120, format="png")


def plot_equity_and_drawdown(result: BacktestResult, out_dir: Path) -> None:
    """Write a single PNG with the marked equity curve and its drawdown."""
    curve = result.equity_curve
    figure = _figure(height=7.0)
    equity_ax = figure.add_subplot(2, 1, 1)
    drawdown_ax = figure.add_subplot(2, 1, 2, sharex=equity_ax)
    if curve.empty:
        equity_ax.text(0.5, 0.5, "No equity marks (no trades)", ha="center", va="center")
        drawdown_ax.text(0.5, 0.5, "No drawdown (no trades)", ha="center", va="center")
    else:
        equity_ax.plot(curve.index, curve.to_numpy(dtype=float), linewidth=1.2)
        drawdown = _drawdown_series(curve)
        drawdown_ax.fill_between(
            drawdown.index, drawdown.to_numpy(dtype=float), 0.0, color="tab:red", alpha=0.6
        )
        drawdown_ax.axhline(0.0, color="black", linewidth=0.6)
    equity_ax.set_title("Equity curve (net of costs) — EXPLORATORY unless the gate passes")
    equity_ax.set_ylabel("Equity (INR)")
    drawdown_ax.set_title("Drawdown from running peak")
    drawdown_ax.set_ylabel("Drawdown (INR)")
    drawdown_ax.set_xlabel("Time (session bars)")
    equity_ax.grid(alpha=0.3)
    drawdown_ax.grid(alpha=0.3)
    figure.autofmt_xdate()
    _save_png(figure, out_dir, EQUITY_DRAWDOWN_PNG)


def plot_monthly_returns(result: BacktestResult, out_dir: Path) -> None:
    """Write a single PNG of month-by-month net return on opening capital."""
    curve = result.equity_curve
    figure = _figure()
    ax = figure.add_subplot(1, 1, 1)
    if curve.empty:
        ax.text(0.5, 0.5, "No monthly returns (no trades)", ha="center", va="center")
    else:
        closes = curve.groupby(curve.index.normalize()).last().astype(float)
        if closes.empty:
            ax.text(0.5, 0.5, "No monthly returns (no daily marks)", ha="center", va="center")
        else:
            monthly = closes.resample("ME").last()
            previous = monthly.shift(1)
            opening = float(curve.iloc[-1]) - math.fsum(
                float(trade.pnl_net) for trade in result.trades
            )
            if not math.isfinite(opening) or opening <= 0 or previous.empty:
                monthly_returns = monthly * 0.0
            else:
                previous.iloc[0] = opening
                monthly_returns = (monthly / previous - 1.0) * 100.0
            values = monthly_returns.replace([np.inf, -np.inf], np.nan).fillna(0.0)
            colors = ["tab:green" if value >= 0 else "tab:red" for value in values]
            ax.bar(range(len(values)), values.to_numpy(dtype=float), color=colors)
            ax.set_xticks(
                range(len(values)), [stamp.strftime("%Y-%m") for stamp in values.index], rotation=45
            )
            ax.axhline(0.0, color="black", linewidth=0.6)
    ax.set_title("Monthly net return — EXPLORATORY unless the gate passes")
    ax.set_xlabel("Month")
    ax.set_ylabel("Return (%)")
    ax.grid(alpha=0.3)
    _save_png(figure, out_dir, MONTHLY_RETURNS_PNG)


# --- manifest ----------------------------------------------------------------


def _code_version() -> str:
    """Git HEAD when available, plus a deterministic hash of pipeline sources."""
    head = "unavailable"
    try:
        completed = subprocess.run(  # noqa: S603 - fixed argv, no shell, bounded
            ["git", "rev-parse", "HEAD"],
            cwd=REPO_ROOT,
            capture_output=True,
            text=True,
            timeout=5,
            check=False,
        )
        if completed.returncode == 0 and completed.stdout.strip():
            head = completed.stdout.strip()
    except (OSError, subprocess.SubprocessError):
        pass
    digest = hashlib.sha256()
    for source in sorted((RESEARCH_ROOT / "src").glob("*.py")):
        digest.update(source.name.encode("utf-8"))
        digest.update(source.read_bytes())
    return f"git {head}; research/src sha256 {digest.hexdigest()}"


def write_run_manifest(path: Path, inputs: Mapping[str, str]) -> None:
    """Write hashes, code version and a UTC timestamp for one pipeline run.

    A value that names an existing file is hashed with SHA-256 and its byte
    size recorded; any other value is recorded verbatim (e.g. an already
    computed digest or a source description). No input is modified.
    """
    lines: list[str] = [
        "# Run manifest",
        "",
        f"- Generated (UTC): "
        f"`{datetime.now(UTC).isoformat(timespec='seconds').replace('+00:00', 'Z')}`",
        f"- Code version: `{_code_version()}`",
        "- All hashes are SHA-256 of the input bytes at run time.",
        "",
        "## Inputs",
        "",
        "| Input | SHA-256 / supplied value | Bytes |",
        "| --- | --- | --- |",
    ]
    for name, value in inputs.items():
        try:
            candidate = Path(str(value))
            is_file = candidate.is_file()
        except (OSError, ValueError, TypeError):
            candidate, is_file = None, False
        if candidate is not None and is_file:
            digest = hashlib.sha256(candidate.read_bytes()).hexdigest()
            lines.append(f"| `{name}` | `{digest}` | {candidate.stat().st_size} |")
        else:
            lines.append(f"| `{name}` | `{_fmt(value)}` | n/a |")
    lines.extend(
        [
            "",
            "Markdown reports are tracked by git; generated CSV tables are "
            "git-ignored. Every figure in the reports must be reproducible "
            "from these inputs and the pinned `research/config/pipeline.yaml`.",
            "",
            LEGEND,
            "",
        ]
    )
    _write(path, lines)
