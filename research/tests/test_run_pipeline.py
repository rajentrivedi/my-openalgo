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

from research.src.backtest import BacktestResult, Trade
from research.src.run_pipeline import (
    _accepted_signals,
    _restrict_sessions,
    _session_keys,
    _trade_records,
    _write_shortlist_report,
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


def test_shortlist_report_marks_floors_as_recorded_not_applied(tmp_path: Path) -> None:
    """Derived scanner floors are descriptive research findings, not applied filters."""
    research = pd.DataFrame({"date": pd.to_datetime(["2026-01-01"]), "symbol": ["TEST"]})
    _write_shortlist_report(tmp_path, [], {"rsi_min": 75.0}, {}, [], research)
    text = (tmp_path / "shortlist.md").read_text(encoding="utf-8")
    assert "recorded, not applied" in text
    assert "{'rsi_min': 75.0}" in text


def test_trade_records_use_entry_timestamp() -> None:
    """The time-window table must bucket on actual entries, not on exits."""
    entry = pd.Timestamp("2026-01-02 09:31:00", tz="Asia/Kolkata")
    exit_stamp = pd.Timestamp("2026-01-02 10:15:00", tz="Asia/Kolkata")
    trade = Trade(
        signal_id="2026-01-02|TEST",
        symbol="TEST",
        date="2026-01-02",
        direction="long",
        rule="orb_5",
        timestamp=entry,
        price=100.0,
        stop=99.0,
        target=102.0,
        exit_timestamp=exit_stamp,
        exit_price=101.0,
        exit_reason="target",
        pnl_gross=100.0,
        pnl_net=80.0,
        r_multiple=0.8,
        quantity=100,
        fees=20.0,
    )
    rows = _trade_records(
        BacktestResult(
            trades=[trade],
            equity_curve=pd.Series(dtype=float),
            blocked_entries=pd.DataFrame(),
        )
    )
    assert len(rows) == 1
    assert rows[0]["timestamp"] == entry
    assert rows[0]["timestamp"] != exit_stamp
    assert rows[0]["exit_timestamp"] == exit_stamp
    assert rows[0]["pnl_net"] == 80.0


def test_stage1_input_is_restricted_to_accepted_research_rows() -> None:
    """Stage 1 receives only unique research signals and only their bars."""
    accepted_time = pd.Timestamp("2026-01-01 09:29:00", tz="Asia/Kolkata")
    frame = pd.DataFrame(
        {
            "reconstruction_status": ["unique", "ambiguous", "unique"],
            "signal_time": [accepted_time, pd.NaT, accepted_time],
            "symbol": ["A", "B", "C"],
            "date": ["2026-01-01"] * 3,
        }
    )
    sessions = {
        (symbol, "2026-01-01"): pd.DataFrame({"close": [1.0]}) for symbol in ("A", "B", "C", "D")
    }
    accepted = _accepted_signals(frame)
    assert list(accepted["symbol"]) == ["A", "C"]
    assert set(_restrict_sessions(sessions, _session_keys(accepted))) == {
        ("A", "2026-01-01"),
        ("C", "2026-01-01"),
    }


def test_parse_args_defaults_and_stage() -> None:
    assert parse_args([]).stage == "all"
    assert parse_args(["--stage", "audit"]).stage == "audit"
    assert parse_args(["--stage", "screen"]).stage == "screen"
    assert parse_args(["--stage", "backtest"]).stage == "backtest"
