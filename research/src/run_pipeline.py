"""Orchestrate the intraday research pipeline and its end-to-end run.

This module is deliberately thin: it loads the pinned inputs, wires the existing
Task 1-12 modules in order, and writes reports. It contains no indicators, no
entry/exit rules, no cost model and no backtest engine -- those all live in the
modules it calls.

The selection discipline is structural. After Stage 0 loads the bars, a symbol
date's bars are handed to the selector **only when the date belongs to the
research split** and only for uniquely reconstructed signals. Stage 1 buckets,
family ranking and exit-parameter ranking are computed from that accepted
research partition alone; validation and OOS frames are read only by
:func:`evaluate_shortlist`, which never changes the frozen shortlist. Derived
scanner floors are recorded as descriptive findings and are never applied.

Confidence intervals on OOS expectancy are Student-t intervals on realised net
P&L, never Wilson intervals on win rate. A missing or non-positive lower bound
fails the gate, and a failed gate is reported as ``no validated strategy found``.

Stage dispatch is explicit. ``--stage audit`` writes only the data-quality
report; ``--stage screen`` freezes the research-only shortlist; ``--stage
backtest`` reuses that frozen selection from a cache written by screen/all and
runs Stage 2 + reports only (rebuilding the cache with a printed notice if it
is absent or stale); ``--stage all`` does everything. Exit status is 0 only
when the strict gate passes, otherwise 1 — artifacts are written in both cases.
"""

from __future__ import annotations

import argparse
import hashlib
import json
import math
import re
from collections.abc import Mapping, Sequence
from pathlib import Path
from typing import Any

import numpy as np
import pandas as pd
import yaml
from scipy.stats import t as student_t

from research.src import (
    data_audit,
    data_loader,
    entries,
    exits,
    report,
    signal_time,
    stage1_screen,
    validation,
)
from research.src import (
    metrics as metrics_module,
)
from research.src.backtest import BacktestResult, run_backtest
from research.src.costs import CostModel

RESEARCH_ROOT = Path(__file__).resolve().parents[1]
REPO_ROOT = RESEARCH_ROOT.parent
CONFIG_PATH = RESEARCH_ROOT / "config" / "pipeline.yaml"
SCANNER_CSV = RESEARCH_ROOT / "backfill_730d_2026-11-29_pct2to3.csv"
DB_PATH = REPO_ROOT / "db" / "historify.duckdb"
CACHE_DIR = RESEARCH_ROOT / "data" / "cache"
REPORTS_DIR = RESEARCH_ROOT / "reports"

STAGES = ("audit", "screen", "backtest", "all")
DATA_QUALITY_REPORT = "data_quality_report.md"
SHORTLIST_REPORT = "shortlist.md"
SELECTION_STATE_FILE = "selection_state.json"

BASE_EXIT_SPEC = "fixed_2r"
CI_CONFIDENCE = 0.95
MIN_BUCKET_EVENTS = 30

_FLOOR_DIMENSIONS = (
    ("chg_pct_bucket", "chg_pct_min"),
    ("vol_ratio_bucket", "vol_ratio_min"),
    ("rsi_bucket", "rsi_min"),
)


def parse_args(argv: Sequence[str] | None = None) -> argparse.Namespace:
    """Parse the stage selector; the default is the full end-to-end run."""
    parser = argparse.ArgumentParser(
        prog="research.src.run_pipeline",
        description="Run the pinned intraday scanner research pipeline.",
    )
    parser.add_argument(
        "--stage",
        choices=STAGES,
        default="all",
        help=(
            "audit: data quality only; screen: Stage 1 + frozen shortlist; "
            "backtest: Stage 2 + reports only, reusing the cached frozen "
            "shortlist from a prior screen/all run (rebuilds it if missing); "
            "all: full end-to-end run (default). Exit code is 0 only when the "
            "OOS gate passes; a failed gate returns 1 after writing all artifacts."
        ),
    )
    return parser.parse_args(argv)


def _load_config() -> dict[str, Any]:
    """Read the pinned config; never derive or retune a value here."""
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        return yaml.safe_load(handle)


def expectancy_ci(pnl: Sequence[float], confidence: float = CI_CONFIDENCE) -> tuple[float, float]:
    """Two-sided Student-t interval for the mean of realised trade net P&L.

    Naive and infinite values are excluded. Fewer than two finite trades, or a
    confidence outside (0, 1), yields ``(nan, nan)`` so the gate fails closed;
    a zero-variance sample collapses to its mean. A Wilson win-rate interval is
    deliberately never used: it says nothing about rupees per trade.
    """
    if not 0.0 < confidence < 1.0:
        return float("nan"), float("nan")
    values = np.asarray(list(pnl), dtype=float)
    values = values[np.isfinite(values)]
    count = int(values.size)
    if count < 2:
        return float("nan"), float("nan")
    mean = float(values.mean())
    standard_deviation = float(values.std(ddof=1))
    if standard_deviation == 0.0:
        return mean, mean
    critical = float(student_t.ppf(0.5 + confidence / 2.0, count - 1))
    margin = critical * standard_deviation / math.sqrt(count)
    return mean - margin, mean + margin


def _label_floor(label: object) -> float | None:
    """Turn a Stage 1 bucket label into the scanner threshold it implies."""
    text = str(label).strip()
    if text.startswith("<"):
        return None  # open-ended low bucket: no floor
    match = re.search(r"\d+(?:\.\d+)?", text)
    return float(match.group()) if match else None


def scanner_filters_from_buckets(buckets: pd.DataFrame) -> dict[str, float]:
    """Derive descriptive scanner floors from research-only Stage 1 buckets.

    A bucket must clear ``MIN_BUCKET_EVENTS`` to lead; when none does, the
    overall research leader is used so an empty or tiny sample cannot suppress a
    finding silently. Only a successful derivation adds a key. These floors are
    recorded as a research finding ("best scanner thresholds") and are never
    applied to the shortlist: applying them after the fact would change the
    frozen candidate set and mix selection with evaluation.
    """
    frame = buckets if isinstance(buckets, pd.DataFrame) else pd.DataFrame(buckets)
    filters: dict[str, float] = {}
    if frame.empty:
        return filters
    for dimension, key in _FLOOR_DIMENSIONS:
        if dimension not in frame.columns:
            continue
        work = frame.dropna(subset=[dimension]).copy()
        if work.empty:
            continue
        if "avg_forward_return_pct" in work.columns:
            work["avg_forward_return_pct"] = pd.to_numeric(
                work["avg_forward_return_pct"], errors="coerce"
            )
            work = work.dropna(subset=["avg_forward_return_pct"])
        if work.empty:
            continue
        if "n_events" in work.columns:
            eligible = work[
                pd.to_numeric(work["n_events"], errors="coerce").fillna(0) >= MIN_BUCKET_EVENTS
            ]
            if not eligible.empty:
                work = eligible
        leader = work.loc[work["avg_forward_return_pct"].idxmax()]
        floor = _label_floor(leader[dimension])
        if floor is not None:
            filters[key] = floor
    return filters


def _fmt_number(value: object) -> str:
    """Finite floats to four significant digits; missing values stay explicit."""
    try:
        number = float(value)  # type: ignore[arg-type]
    except (TypeError, ValueError):
        return "n/a"
    return f"{number:.4g}" if math.isfinite(number) else "n/a"


def _prev_volume_finding(frame: pd.DataFrame) -> pd.DataFrame:
    """Summarise both candidate ``prev_volume`` interpretations as one finding.

    The ratios are supplied by Task 2's ``prev_volume_consistency``; this
    function only aggregates them. No row is dropped, padded or winsorised, and
    the preferred interpretation is chosen from the smaller median deviation.
    """
    ratios: dict[str, pd.Series] = {}
    counts: dict[str, int] = {}
    for key in ("0929", "full_day"):
        column = f"prev_volume_ratio_{key}"
        raw = (
            pd.to_numeric(frame[column], errors="coerce")
            if column in frame
            else pd.Series(dtype=float)
        )
        finite = raw[np.isfinite(raw)]
        ratios[key] = (finite - 1.0).abs()
        counts[key] = int(finite.size)

    def describe(key: str) -> str:
        deviation = ratios[key]
        if counts[key] == 0:
            return "n/a, no prior session available"
        within = [
            float((deviation <= tolerance).mean()) * 100.0 for tolerance in (0.01, 0.05, 0.20)
        ]
        return (
            f"median |prev_volume/candidate - 1|={_fmt_number(deviation.median())}, "
            f"within 1%/5%/20% = "
            f"{_fmt_number(within[0])}%/{_fmt_number(within[1])}%/{_fmt_number(within[2])}%"
        )

    if counts["0929"] and counts["full_day"]:
        closer = (
            "prior_session_0929"
            if ratios["0929"].median() <= ratios["full_day"].median()
            else "full_day"
        )
        reading = (
            f"{closer} is the closer basis; neither is exact. The reference is the true prior "
            "TRADING session (including days with no scanner signal) from cached symbol-years, "
            "not merely the prior signal date. prev_volume and vol_ratio remain supplied "
            "screening inputs and are never recomputed or replaced"
        )
    else:
        reading = "interpretation not established from evidence; no candidate is preferred"

    detail = (
        f"n={counts['0929']} rows with a prior session in the source. "
        f"prior_session_0929: {describe('0929')}. "
        f"full_day: {describe('full_day')}. {reading}."
    )
    frame_out = pd.DataFrame(
        [
            {
                "check": "prev_volume_interpretation",
                "severity": "info",
                "rows_affected": counts["0929"],
                "detail": detail,
            }
        ],
        columns=data_audit.FINDING_COLUMNS,
    )
    return frame_out


def audit_findings(
    signals: pd.DataFrame,
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    expected_bars: int,
    prior_lookup: Mapping[str, Mapping[str, tuple[float, float]]] | None = None,
) -> pd.DataFrame:
    """Combine the additive scanner, session and prev-volume audit findings."""
    scanner = data_audit.audit_scanner(signals)
    session = data_audit.audit_sessions(sessions, expected_bars)
    previous = _prev_volume_finding(
        data_audit.prev_volume_consistency(signals, sessions, prior_lookup=prior_lookup)
    )
    return pd.concat([scanner, session, previous], ignore_index=True)[
        list(data_audit.FINDING_COLUMNS)
    ]


def run_audit_stage(
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    signals: pd.DataFrame,
    reports_dir: Path,
    expected_bars: int = 375,
    prior_lookup: Mapping[str, Mapping[str, tuple[float, float]]] | None = None,
) -> pd.DataFrame:
    """Write the labelled data-quality report and return its finding rows."""
    findings = audit_findings(signals, sessions, expected_bars, prior_lookup=prior_lookup)
    reports_dir = Path(reports_dir)
    report.write_data_quality_report(findings, reports_dir / DATA_QUALITY_REPORT)
    return findings


def _session_keys(frame: pd.DataFrame) -> set[tuple[str, str]]:
    if frame.empty:
        return set()
    return {
        (str(symbol), pd.Timestamp(date).strftime("%Y-%m-%d"))
        for symbol, date in zip(frame["symbol"], frame["date"], strict=True)
    }


def _restrict_sessions(
    sessions: Mapping[tuple[str, str], pd.DataFrame], keys: set[tuple[str, str]]
) -> dict[tuple[str, str], pd.DataFrame]:
    """Hand a selector only the bars of the partition it is allowed to see."""
    return {key: sessions[key] for key in keys if key in sessions}


def _accepted_signals(frame: pd.DataFrame) -> pd.DataFrame:
    """Only uniquely reconstructed signals with a resolved time may be screened."""
    return frame.loc[
        (frame["reconstruction_status"] == signal_time.UNIQUE) & frame["signal_time"].notna()
    ].copy()


def _generate_entries(
    frame: pd.DataFrame,
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    rules: Mapping[str, Mapping[str, Any]],
) -> dict[str, list[Any]]:
    """Generate deterministic entries once per rule for a given signal frame."""
    accepted = _accepted_signals(frame)
    generated: dict[str, list[Any]] = {}
    for name, rule in rules.items():
        collected = []
        for _, row in accepted.iterrows():
            key = (str(row["symbol"]), pd.Timestamp(row["date"]).strftime("%Y-%m-%d"))
            entry = entries.generate_entry(row, sessions.get(key), rule)
            if entry is not None:
                collected.append(entry)
        generated[name] = collected
    return generated


def _run_exit(
    entry_list: Sequence[Any],
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    config: Mapping[str, Any],
    exit_spec: str,
) -> BacktestResult:
    run_config = dict(config)
    run_config["exit_spec"] = exit_spec
    return run_backtest(list(entry_list), sessions, CostModel.from_config(config), run_config)


def _finite_expectancy(result: BacktestResult) -> float:
    value = metrics_module.compute_metrics(result)["expectancy"]
    return float(value) if value is not None and math.isfinite(float(value)) else -math.inf


def _rank(names: Sequence[str], score: Mapping[str, float]) -> list[str]:
    """Descending score order with a deterministic name tie-break."""
    return sorted(
        names,
        key=lambda name: (-score.get(name, -math.inf), name),
    )


def build_shortlist(
    research: pd.DataFrame,
    research_sessions: Mapping[tuple[str, str], pd.DataFrame],
    buckets: pd.DataFrame,
    config: Mapping[str, Any],
    reports_dir: Path,
) -> tuple[list[dict[str, Any]], dict[str, float], dict[str, float]]:
    """Freeze the shortlist from research data before validation data is read.

    Family ranking uses one pinned exit (``fixed_2r``); exit-parameter ranking
    then uses the research sweep for each surviving family. Both use only the
    research split and its bars. Scanner floors are merely recorded from
    research Stage 1 buckets (descriptive findings, never applied as filters).
    The frozen result is written to ``shortlist.md`` as evidence.
    """
    filters = scanner_filters_from_buckets(buckets)
    rules = entries.ENTRY_RULES
    entry_lists = _generate_entries(research, research_sessions, rules)

    family_scores = {
        name: _finite_expectancy(
            _run_exit(entry_lists[name], research_sessions, config, BASE_EXIT_SPEC)
        )
        for name in rules
    }
    ranked_rules = _rank(list(rules), family_scores)
    max_families = int(config["shortlist"]["max_families"])
    selected = ranked_rules[:max_families]

    short_rules = [name for name in ranked_rules if rules[name].get("direction") == "short"]
    if short_rules and not any(rules[name].get("direction") == "short" for name in selected):
        selected[-1] = short_rules[0]

    max_exits = int(config["shortlist"]["max_param_sets_per_family"])
    shortlist: list[dict[str, Any]] = []
    for rule_name in selected:
        exit_scores = {
            exit_name: _finite_expectancy(
                _run_exit(entry_lists[rule_name], research_sessions, config, exit_name)
            )
            for exit_name in exits.EVALUATED_EXITS
        }
        for exit_name in _rank(list(exits.EVALUATED_EXITS), exit_scores)[:max_exits]:
            rule = rules[rule_name]
            shortlist.append(
                {
                    "rule": rule_name,
                    "params": exit_name,
                    "exit_spec": exit_name,
                    "direction": str(rule.get("direction", "long")),
                    "timeframe_minutes": int(rule.get("timeframe_minutes", 15)),
                    "research_expectancy": family_scores[rule_name],
                    "research_exit_expectancy": exit_scores[exit_name],
                }
            )

    _write_shortlist_report(reports_dir, shortlist, filters, family_scores, selected, research)
    return shortlist, filters, family_scores


def _write_shortlist_report(
    reports_dir: Path,
    shortlist: Sequence[Mapping[str, Any]],
    filters: Mapping[str, float],
    family_scores: Mapping[str, float],
    selected: Sequence[str],
    research: pd.DataFrame,
) -> None:
    """Record the frozen, research-only shortlist before any OOS evaluation."""
    lines = [
        "# Frozen shortlist (research partition only)",
        "",
        "**Status: EXPLORATORY — selection artifact, not a strategy result**",
        "",
        "Selected from the first 60% of signal dates (config `splits`) and their bars "
        "only. Validation and OOS frames were not read by any selection function and "
        "cannot change this list. Family ranking used the pinned `fixed_2r` exit; "
        "exit levels were then ranked within each surviving family on research P&L.",
        "",
        f"- Research rows: {len(research)}; unique signal dates: "
        f"{pd.to_datetime(research['date']).dt.date.nunique() if not research.empty else 0}",
        f"- Scanner floors from research Stage 1 buckets (recorded, not applied): "
        f"{dict(filters) or 'none'}",
        f"- Candidate count: {len(shortlist)}",
        "",
        "The scanner floors above are a descriptive research finding (best scanner "
        "thresholds), not filters. No signal was removed or re-selected by them: the "
        "frozen candidates were ranked on all accepted research signals.",
        "",
        "## Family ranking (research expectancy, net of costs)",
        "",
        "| Rule | Expectancy | Selected |",
        "| --- | --- | --- |",
    ]
    for name in sorted(family_scores, key=lambda item: (-family_scores[item], item)):
        lines.append(
            f"| `{name}` | {_fmt_number(family_scores[name])} | "
            f"{'yes' if name in selected else 'no'} |"
        )
    lines.extend(
        [
            "",
            "## Frozen candidates",
            "",
            "| Rule | Exit | Direction | Timeframe (min) | Research exit expectancy |",
            "| --- | --- | --- | --- | --- |",
        ]
    )
    for candidate in shortlist:
        lines.append(
            f"| `{candidate['rule']}` | `{candidate['params']}` | "
            f"{candidate['direction']} | {candidate['timeframe_minutes']} | "
            f"{_fmt_number(candidate['research_exit_expectancy'])} |"
        )
    lines.extend([""])
    report_path = Path(reports_dir) / SHORTLIST_REPORT
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text("\n".join(lines), encoding="utf-8")


def _trade_records(result: BacktestResult) -> list[dict[str, Any]]:
    """Stage 2 ACTUAL ENTRY timestamps with net P&L and realised excursions.

    ``timestamp`` is the entry fill time so the report's entry-time-window table
    buckets on entries, not exits. MFE/MAE are realised entry-to-exit excursions
    (a lower bound on true intraday extremes), never interchangeable with the
    Stage 1 signal-bar excursions. ``exit_timestamp`` is retained for audit.
    """
    rows: list[dict[str, Any]] = []
    for trade in result.trades:
        price = abs(float(trade.price))
        signed = -1.0 if str(trade.direction).lower() == "short" else 1.0
        excursion = (
            signed * (float(trade.exit_price) - float(trade.price)) / price * 100.0
            if price
            else 0.0
        )
        rows.append(
            {
                "timestamp": trade.timestamp,
                "exit_timestamp": trade.exit_timestamp,
                "pnl_net": float(trade.pnl_net),
                "mfe": max(excursion, 0.0),
                "mae": max(-excursion, 0.0),
            }
        )
    return rows


def walk_forward_evaluation(
    shortlist: Sequence[Mapping[str, Any]],
    research_frame: pd.DataFrame,
    validation_frame: pd.DataFrame,
    research_sessions: Mapping[tuple[str, str], pd.DataFrame],
    validation_sessions: Mapping[tuple[str, str], pd.DataFrame],
    config: Mapping[str, Any],
) -> list[dict[str, Any]]:
    """Rolling non-overlapping folds over research + validation dates only.

    Each fold trains on ``walk_forward.train_days`` dates immediately preceding
    a ``walk_forward.test_days`` window and advances by the test window. The
    shortlist is frozen: a fold measures the same candidate again, it never
    reselects a rule or exit. Train expectancy is an in-sample diagnostic; test
    expectancy is the rolling out-of-sample observation. OOS dates never appear.
    """
    settings = config.get("walk_forward") or {}
    train_days = int(settings.get("train_days", 120))
    test_days = int(settings.get("test_days", 40))
    combined = pd.concat([research_frame, validation_frame], ignore_index=True)
    combined["_wf_date"] = pd.to_datetime(combined["date"]).dt.strftime("%Y-%m-%d")
    dates = sorted(str(date) for date in combined["_wf_date"].dropna().unique())
    folds = validation.walk_forward_splits(dates, train_days, test_days)
    all_sessions = {**research_sessions, **validation_sessions}
    rules = {
        str(candidate["rule"]): entries.ENTRY_RULES[str(candidate["rule"])]
        for candidate in shortlist
        if str(candidate["rule"]) in entries.ENTRY_RULES
    }

    rows: list[dict[str, Any]] = []
    for fold_number, (train_dates, test_dates) in enumerate(folds, start=1):
        windows: dict[str, tuple[pd.DataFrame, dict[tuple[str, str], pd.DataFrame], dict]] = {}
        for label, selected in (("train", train_dates), ("test", test_dates)):
            frame = combined.loc[combined["_wf_date"].isin(selected)].copy()
            sessions = _restrict_sessions(all_sessions, _session_keys(frame))
            windows[label] = (frame, sessions, _generate_entries(frame, sessions, rules))

        for candidate in shortlist:
            rule_name = str(candidate["rule"])
            exit_name = str(candidate["exit_spec"])
            row: dict[str, Any] = {
                "candidate": f"{rule_name} :: {exit_name}",
                "fold": fold_number,
                "train_start": train_dates[0],
                "train_end": train_dates[-1],
                "test_start": test_dates[0],
                "test_end": test_dates[-1],
                "train_dates": train_dates,
                "test_dates": test_dates,
            }
            for label in ("train", "test"):
                frame, sessions, generated = windows[label]
                result = _run_exit(generated.get(rule_name, []), sessions, config, exit_name)
                measured = metrics_module.compute_metrics(result)
                row[f"{label}_trades"] = measured["total_trades"]
                row[f"{label}_expectancy"] = measured["expectancy"]
            rows.append(row)
    return rows


def evaluate_shortlist(
    shortlist: Sequence[Mapping[str, Any]],
    validation_frame: pd.DataFrame,
    oos_frame: pd.DataFrame,
    validation_sessions: Mapping[tuple[str, str], pd.DataFrame],
    oos_sessions: Mapping[tuple[str, str], pd.DataFrame],
    config: Mapping[str, Any],
    family_scores: Mapping[str, float],
    filters: Mapping[str, float],
    buckets: pd.DataFrame,
    *,
    research_frame: pd.DataFrame | None = None,
    research_sessions: Mapping[tuple[str, str], pd.DataFrame] | None = None,
) -> dict[str, Any]:
    """Evaluate the frozen shortlist on validation and untouched OOS only."""
    all_rules = entries.ENTRY_RULES
    rules = {str(candidate["rule"]): all_rules[str(candidate["rule"])] for candidate in shortlist}
    validation_entries = _generate_entries(validation_frame, validation_sessions, rules)
    oos_entries = _generate_entries(oos_frame, oos_sessions, rules)

    comparison: list[dict[str, Any]] = []
    gate_results: dict[str, Any] = {}
    oos_results: dict[str, BacktestResult] = {}
    validation_metrics: dict[str, dict[str, Any]] = {}
    multiplier = float(config["gate"]["slippage_multiplier"])
    walk_forward = (
        walk_forward_evaluation(
            shortlist,
            research_frame,
            validation_frame,
            research_sessions or {},
            validation_sessions,
            config,
        )
        if research_frame is not None
        else []
    )

    for candidate in shortlist:
        rule_name = str(candidate["rule"])
        exit_name = str(candidate["exit_spec"])
        # A markdown-safe label: literal pipes would split the report tables.
        name = f"{rule_name} :: {exit_name}"
        val_result = _run_exit(
            validation_entries[rule_name], validation_sessions, config, exit_name
        )
        oos_result = _run_exit(oos_entries[rule_name], oos_sessions, config, exit_name)
        oos_results[name] = oos_result

        val_metrics = metrics_module.compute_metrics(val_result)
        validation_metrics[name] = val_metrics
        oos_metrics = metrics_module.compute_metrics(oos_result)
        nets = [float(trade.pnl_net) for trade in oos_result.trades]
        ci_low, ci_high = expectancy_ci(nets)
        stress = validation.cost_stress_test(oos_result)
        stressed = stress.loc[pd.to_numeric(stress["multiplier"], errors="coerce") == multiplier]
        doubled = float(stressed["expectancy"].iloc[0]) if not stressed.empty else float("nan")
        passed, reasons = validation.acceptance_gate(oos_metrics, ci_low, doubled)

        comparison.append(
            {
                "rule": name,
                "strategy": rule_name,
                "params": exit_name,
                "direction": candidate["direction"],
                "timeframe_minutes": candidate["timeframe_minutes"],
                "total_trades": val_metrics["total_trades"],
                "validation_expectancy": val_metrics["expectancy"],
                "oos_trades": oos_metrics["total_trades"],
                "win_rate": oos_metrics["win_rate"],
                "expectancy": oos_metrics["expectancy"],
                "profit_factor": oos_metrics["profit_factor"],
                "max_drawdown": oos_metrics["max_drawdown"],
                "ci_low": ci_low,
                "status": "PASS" if passed else "FAIL",
            }
        )
        gate_results[name] = {
            "gate": (passed, reasons),
            "oos_metrics": {
                "oos_trades": oos_metrics["total_trades"],
                "win_rate": oos_metrics["win_rate"],
                "expectancy": oos_metrics["expectancy"],
                "profit_factor": oos_metrics["profit_factor"],
                "max_drawdown_pct": oos_metrics["max_drawdown"],
            },
            "ci_low": ci_low,
            "ci_high": ci_high,
            "stress": stress.to_dict(orient="records"),
            "trades": _trade_records(oos_result),
            "buckets": buckets,
            "scanner_thresholds": {
                "chg_pct_bucket": filters.get("chg_pct_min"),
                "vol_ratio_bucket": filters.get("vol_ratio_min"),
                "rsi_bucket": filters.get("rsi_min"),
            },
            "best_timeframe": _best_timeframe(shortlist, family_scores),
            "candidates": comparison,
            "risks": [
                f"CI is a 95% Student-t interval on OOS net P&L (ci_low={_fmt_number(ci_low)}).",
                f"Gate multiplier {multiplier:g}x expectancy {_fmt_number(doubled)}; "
                "short borrow and price-band filters are unverified assumptions.",
                "Scanner floors listed above are recorded, not applied: descriptive "
                "research findings only. The frozen shortlist used all accepted signals.",
            ],
        }

    return {
        "comparison": comparison,
        "gate_results": gate_results,
        "oos_results": oos_results,
        "validation_metrics": validation_metrics,
        "walk_forward": walk_forward,
        "buckets": buckets,
    }


def _best_timeframe(
    shortlist: Sequence[Mapping[str, Any]], family_scores: Mapping[str, float]
) -> int | None:
    """Timeframe of the research-leading frozen family (never chosen on OOS)."""
    if not shortlist:
        return None
    leader = max(
        shortlist,
        key=lambda item: (family_scores.get(str(item["rule"]), -math.inf), str(item["rule"])),
    )
    return int(leader["timeframe_minutes"])


def write_reports(
    evaluation: Mapping[str, Any],
    config: Mapping[str, Any],
    reports_dir: Path,
) -> None:
    """Write deliverables 2-16 from an already-complete evaluation."""
    out = Path(reports_dir)
    comparison = evaluation["comparison"]
    gate_results = evaluation["gate_results"]
    oos_results: Mapping[str, BacktestResult] = evaluation["oos_results"]

    report.write_scanner_summary(evaluation["buckets"], out / "scanner_summary.md")
    report.write_strategy_comparison(comparison, out / "strategy_comparison.md")
    report.write_strategy_rules(
        entries.ENTRY_RULES,
        exits.EXIT_SPECS,
        out / "strategy_rules.md",
        unevaluated=exits.UNEVALUATED_EXITS,
    )

    scores = {
        str(row["rule"]): (
            float(row["expectancy"])
            if row["expectancy"] is not None and math.isfinite(float(row["expectancy"]))
            else -math.inf
        )
        for row in comparison
    }
    best_name = max(oos_results, key=lambda name: (scores.get(name, -math.inf), name), default="")
    best = oos_results.get(best_name)
    if best is None:
        best = run_backtest([], {}, CostModel.from_config(config), dict(config))
    report.write_stock_rankings(metrics_module.stock_ranking(best), out / "stock_rankings.md")

    sensitivity = validation.parameter_sensitivity(oos_results)
    stress = validation.cost_stress_test(best)
    report.write_robustness(
        sensitivity, stress, out / "robustness.md", walk_forward=evaluation.get("walk_forward", [])
    )
    report.write_conclusions(gate_results, out / "conclusions.md")
    report.plot_equity_and_drawdown(best, out)
    report.plot_monthly_returns(best, out)


def _stream_sha256(path: Path) -> str:
    with path.open("rb") as handle:
        return hashlib.file_digest(handle, "sha256").hexdigest()


def write_manifest(
    signals: pd.DataFrame,
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    config: Mapping[str, Any],
    stage: str,
    shortlist: Sequence[Mapping[str, Any]] | None = None,
    filters: Mapping[str, float] | None = None,
    reports_dir: Path = REPORTS_DIR,
    gate_verdict: str | None = None,
) -> None:
    """Record input hashes, UTC time and the stage that produced the reports."""
    splits = tuple(float(value) for value in config["splits"])
    parts = validation.split_by_date(signals[["date", "signal_id"]], splits)
    inputs: dict[str, str] = {
        "scanner_csv": str(SCANNER_CSV),
        "pipeline_yaml": str(CONFIG_PATH),
        "historify_duckdb": (
            f"symlink -> {DB_PATH.resolve()} (size {DB_PATH.stat().st_size} bytes, "
            f"sha256 {_stream_sha256(DB_PATH)}; read-only)"
        ),
        "signals": (
            f"rows={len(signals)}, unique_dates={pd.to_datetime(signals['date']).dt.date.nunique()}, "
            f"unique_signal_ids={signals['signal_id'].nunique()}"
        ),
        "sessions": f"{len(sessions)} (symbol, date) slices cached under {CACHE_DIR}",
        "splits": (
            f"research={len(parts['research'])} validation={len(parts['validation'])} "
            f"oos={len(parts['oos'])} rows; fractions={splits}"
        ),
        "stage": stage,
        "selection_rule": "research partition only; shortlist frozen before validation/OOS evaluation",
        "shortlist": f"{len(shortlist or [])} candidates" if shortlist is not None else "n/a",
        "scanner_floors_recorded_not_applied": (
            f"{dict(filters)} (descriptive research finding only; no signal was filtered "
            "or re-selected)"
            if filters is not None
            else "n/a"
        ),
        "expectancy_ci": f"{CI_CONFIDENCE:.0%} Student-t interval on OOS trade net P&L",
        "gate_verdict": gate_verdict or "n/a (no gate evaluated in this stage)",
    }
    report.write_run_manifest(Path(reports_dir) / report.RUN_MANIFEST, inputs)


def _config_fingerprint(config: Mapping[str, Any]) -> str:
    return hashlib.sha256(yaml.safe_dump(dict(config), sort_keys=True).encode()).hexdigest()


def _signals_fingerprint(signals: pd.DataFrame) -> str:
    return str(int(pd.util.hash_pandas_object(signals, index=False).sum()))


def write_selection_state(
    path: Path,
    signals: pd.DataFrame,
    config: Mapping[str, Any],
    shortlist: Sequence[Mapping[str, Any]],
    filters: Mapping[str, float],
    family_scores: Mapping[str, float],
    buckets: pd.DataFrame,
) -> None:
    """Persist the frozen research selection for a later backtest-only run."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = {
        "config_sha256": _config_fingerprint(config),
        "signals_sha256": _signals_fingerprint(signals),
        "shortlist": [dict(row) for row in shortlist],
        "filters": dict(filters),
        "family_scores": dict(family_scores),
        "buckets": pd.DataFrame(buckets).to_dict(orient="records"),
    }
    path.write_text(json.dumps(payload), encoding="utf-8")


def load_selection_state(
    path: Path, signals: pd.DataFrame, config: Mapping[str, Any]
) -> dict[str, Any] | None:
    """Load a cached selection only when signals and config are unchanged."""
    path = Path(path)
    if not path.is_file():
        return None
    try:
        payload = json.loads(path.read_text(encoding="utf-8"))
    except (ValueError, OSError):
        return None
    if payload.get("config_sha256") != _config_fingerprint(config):
        return None
    if payload.get("signals_sha256") != _signals_fingerprint(signals):
        return None
    if not isinstance(payload.get("shortlist"), list) or not payload["shortlist"]:
        return None
    return payload


def main(argv: Sequence[str] | None = None) -> int:
    """Run one stage. Audit/screen do not evaluate; backtest writes reports.

    ``--stage backtest`` reuses the frozen shortlist cached by a prior
    ``screen`` or ``all`` run in this checkout, so audit and Stage 1 are not
    recomputed. If that cache is missing or stale it falls back to a full
    rebuild and prints why. Regardless of stage, all artifacts are written
    before returning: exit status 0 means the strict OOS gate passed, 1 means
    it failed ("no validated strategy found").
    """
    args = parse_args(argv)
    config = _load_config()
    reports_dir = REPORTS_DIR
    reports_dir.mkdir(parents=True, exist_ok=True)

    signals = data_loader.load_scanner_signals(SCANNER_CSV)
    sessions = data_loader.load_session_bars(signals, DB_PATH, CACHE_DIR)
    expected_bars = int(config["expected_bars_per_session"])
    print(f"Loaded {len(signals)} signals and {len(sessions)} sessions")

    if args.stage == "audit":
        prior_lookup = data_loader.prior_session_volume_lookup(signals, DB_PATH, CACHE_DIR)
        findings = run_audit_stage(sessions, signals, reports_dir, expected_bars, prior_lookup)
        errors = int((findings["severity"] == "error").sum())
        print(f"Audit: {len(findings)} findings ({errors} error rows) -> {DATA_QUALITY_REPORT}")
        write_manifest(signals, sessions, config, args.stage, reports_dir=reports_dir)
        return 0

    reconstructed = signal_time.reconstruct_all(signals, sessions)
    status_counts = reconstructed["reconstruction_status"].value_counts().to_dict()
    print(f"Reconstruction: {status_counts}")
    parts = validation.split_by_date(reconstructed, tuple(float(v) for v in config["splits"]))
    research_accepted = _accepted_signals(parts["research"])
    research_stage1_sessions = _restrict_sessions(sessions, _session_keys(research_accepted))

    cached = (
        load_selection_state(CACHE_DIR / SELECTION_STATE_FILE, signals, config)
        if args.stage == "backtest"
        else None
    )
    if cached is None:
        if args.stage == "backtest":
            print("No usable cached selection; rebuilding Stage 0/1 before Stage 2")
        prior_lookup = data_loader.prior_session_volume_lookup(signals, DB_PATH, CACHE_DIR)
        findings = run_audit_stage(sessions, signals, reports_dir, expected_bars, prior_lookup)
        errors = int((findings["severity"] == "error").sum())
        print(f"Audit: {len(findings)} findings ({errors} error rows) -> {DATA_QUALITY_REPORT}")
        # Stage 1 is structurally research-only: accepted research rows and only
        # their bars. No validation/OOS signal or bar reaches the screen.
        screened = stage1_screen.screen_events(research_accepted, research_stage1_sessions)
        buckets = stage1_screen.bucket_screen(screened)
        report.write_scanner_summary(buckets, reports_dir / "scanner_summary.md")
        print(f"Stage 1: {len(screened)} research signals, {len(buckets)} buckets")

        shortlist, filters, family_scores = build_shortlist(
            research_accepted,
            research_stage1_sessions,
            buckets,
            config,
            reports_dir,
        )
        print(f"Shortlist: {len(shortlist)} candidates frozen from research data")
        write_selection_state(
            CACHE_DIR / SELECTION_STATE_FILE,
            signals,
            config,
            shortlist,
            filters,
            family_scores,
            buckets,
        )
        if args.stage == "screen":
            write_manifest(signals, sessions, config, args.stage, shortlist, filters, reports_dir)
            return 0
    else:
        print("Stage 2 only: reusing cached frozen shortlist (audit/screen not rerun)")
        shortlist = [dict(row) for row in cached["shortlist"]]
        filters = dict(cached["filters"])
        family_scores = {str(key): float(value) for key, value in cached["family_scores"].items()}
        buckets = pd.DataFrame(cached["buckets"])

    evaluation = evaluate_shortlist(
        shortlist,
        parts["validation"],
        parts["oos"],
        _restrict_sessions(sessions, _session_keys(parts["validation"])),
        _restrict_sessions(sessions, _session_keys(parts["oos"])),
        config,
        family_scores,
        filters,
        buckets,
        research_frame=research_accepted,
        research_sessions=research_stage1_sessions,
    )
    write_reports(evaluation, config, reports_dir)
    passed = sum(1 for name, payload in evaluation["gate_results"].items() if payload["gate"][0])
    verdict = (
        f"validated strategy found ({passed} candidates)"
        if passed
        else "no validated strategy found"
    )
    print(f"Stage 2: {len(shortlist)} candidates evaluated; gate verdict: {verdict}")
    write_manifest(
        signals,
        sessions,
        config,
        args.stage,
        shortlist,
        filters,
        reports_dir,
        gate_verdict=verdict,
    )
    return 0 if passed else 1


if __name__ == "__main__":
    raise SystemExit(main())
