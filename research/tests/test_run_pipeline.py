"""Tests for the Task 13 pipeline orchestrator.

The orchestrator must be thin: it wires existing modules together, never
re-implements research logic. These tests pin the two load-bearing contracts of
that wiring -- an additive, labelled audit report and a research-only shortlist
-- plus the OOS expectancy confidence interval that feeds the acceptance gate.
"""

from __future__ import annotations

import math
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.src.run_pipeline import (
    apply_scanner_filters,
    expectancy_ci,
    parse_args,
    run_audit_stage,
    scanner_filters_from_buckets,
)


def _sessions(signals: pd.DataFrame) -> dict[tuple[str, str], pd.DataFrame]:
    """Two-bar tz-aware sessions for the sample rows (no padding, no invention)."""
    sessions: dict[tuple[str, str], pd.DataFrame] = {}
    for row in signals.itertuples(index=False):
        date = pd.Timestamp(row.date).strftime("%Y-%m-%d")
        index = pd.to_datetime([f"{date} 09:29:00", f"{date} 09:30:00"]).tz_localize("Asia/Kolkata")
        sessions[(str(row.symbol), date)] = pd.DataFrame(
            {
                "open": [float(row.ltp), float(row.ltp)],
                "high": [float(row.ltp) + 1, float(row.ltp) + 2],
                "low": [float(row.ltp) - 1, float(row.ltp) - 2],
                "close": [float(row.ltp), float(row.ltp)],
                "volume": [float(row.volume), 1.0],
            },
            index=index,
        )
    return sessions


def test_pipeline_audit_stage_writes_report(tmp_path: Path, sample_signals: pd.DataFrame) -> None:
    """The audit stage writes a labelled additive report with no silent cleaning."""
    findings = run_audit_stage(_sessions(sample_signals), sample_signals, tmp_path)
    path = tmp_path / "data_quality_report.md"
    assert path.is_file()

    text = path.read_text(encoding="utf-8")
    assert "## Data Quality" in text
    assert "**Status: EXPLORATORY" in text
    assert "### prev_volume_interpretation" in text
    # The cleaning log is explicit: nothing was dropped, padded or winsorised.
    assert "input_rows=5; output_rows=5; dropped=0; padded=0; winsorised=0; action=none" in text
    assert not re.search(r"action=(?!none\b)", text)
    for forbidden in (
        "silently dropped",
        "silently removed",
        "rows were dropped",
        "we removed",
        "filter out",
    ):
        assert forbidden not in text
    # Every finding row is additive: row counts are logged, never acted upon.
    assert list(findings.columns) == ["check", "severity", "rows_affected", "detail"]


def test_expectancy_ci_is_from_pnl_not_win_rate() -> None:
    """A 90%-win sample with one large loss must have a negative expectancy CI."""
    pnl = [1.0] * 9 + [-100.0]
    low, high = expectancy_ci(pnl)
    assert low < np.mean(pnl) < high
    assert low < 0.0  # a Wilson win-rate interval would be positive here

    constant_low, constant_high = expectancy_ci([5.0, 5.0, 5.0])
    assert constant_low == pytest.approx(5.0)
    assert constant_high == pytest.approx(5.0)
    single_low, single_high = expectancy_ci([3.0])
    assert math.isnan(single_low) and math.isnan(single_high)


def test_scanner_filters_come_from_research_buckets_only() -> None:
    """The best bucket must clear the minimum event count; labels parse to floors."""
    buckets = pd.DataFrame(
        {
            "chg_pct_bucket": ["2.0-2.5", "2.5-3.0"],
            "vol_ratio_bucket": ["<1.5", "3-4"],
            "rsi_bucket": [">=75", "50-55"],
            "avg_forward_return_pct": [9.0, 1.0],
            "n_events": [2, 100],
        }
    )
    filters = scanner_filters_from_buckets(buckets)
    assert filters == {"chg_pct_min": 2.5, "vol_ratio_min": 3.0, "rsi_min": 50.0}


def test_apply_scanner_filters_does_not_mutate() -> None:
    signals = pd.DataFrame(
        {
            "chg_pct": [2.0, 2.5, 2.5],
            "vol_ratio": [3.0, 2.0, 4.0],
            "rsi14_15m": [60.0, 70.0, 50.0],
        }
    )
    original = signals.copy(deep=True)
    filtered = apply_scanner_filters(
        signals, {"chg_pct_min": 2.5, "vol_ratio_min": 3.0, "rsi_min": 50.0}
    )
    assert list(filtered.index) == [2]
    pd.testing.assert_frame_equal(signals, original)


def test_parse_args_defaults_and_stage() -> None:
    assert parse_args([]).stage == "all"
    assert parse_args(["--stage", "audit"]).stage == "audit"
    assert parse_args(["--stage", "screen"]).stage == "screen"
    assert parse_args(["--stage", "backtest"]).stage == "backtest"
