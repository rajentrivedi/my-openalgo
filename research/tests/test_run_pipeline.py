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


def test_walk_forward_evaluates_frozen_candidates_on_research_validation_dates(monkeypatch) -> None:
    """Wired folds must be rolling, OOS-free and must not touch the shortlist."""
    from research.src import run_pipeline

    def dates(prefix: str, first: int, count: int) -> pd.DataFrame:
        return pd.DataFrame(
            {
                "date": [f"2026-01-{day:02d}" for day in range(first, first + count)],
                "symbol": [prefix] * count,
                "reconstruction_status": ["unique"] * count,
                "signal_time": [pd.Timestamp("2026-01-01 09:29", tz="Asia/Kolkata")] * count,
            }
        )

    research = dates("R", 1, 10)
    validation_frame = dates("V", 11, 10)
    oos = dates("O", 21, 10)
    shortlist = [
        {
            "rule": "momentum_continuation",
            "exit_spec": "fixed_2r",
            "direction": "long",
            "timeframe_minutes": 15,
        }
    ]
    before = [dict(row) for row in shortlist]
    config = {
        "gate": {"slippage_multiplier": 2},
        "walk_forward": {"train_days": 3, "test_days": 2},
    }
    monkeypatch.setattr(
        run_pipeline,
        "_generate_entries",
        lambda *args, **kwargs: {"momentum_continuation": []},
    )
    empty = BacktestResult([], pd.Series(dtype=float), pd.DataFrame())
    monkeypatch.setattr(run_pipeline, "_run_exit", lambda *args, **kwargs: empty)
    evaluation = run_pipeline.evaluate_shortlist(
        shortlist,
        validation_frame,
        oos,
        {},
        {},
        config,
        {},
        {},
        pd.DataFrame(),
        research_frame=research,
        research_sessions={},
    )
    folds = evaluation["walk_forward"]
    assert len(folds) > 1
    assert shortlist == before
    assert all(
        not (set(fold["train_dates"]) | set(fold["test_dates"])) & set(oos["date"])
        for fold in folds
    )
    tests = [set(fold["test_dates"]) for fold in folds]
    assert all(tests[i].isdisjoint(tests[j]) for i in range(len(tests)) for j in range(i))
    assert all(fold["candidate"] == "momentum_continuation :: fixed_2r" for fold in folds)


def test_parse_args_defaults_and_stage() -> None:
    assert parse_args([]).stage == "all"
    assert parse_args(["--stage", "audit"]).stage == "audit"
    assert parse_args(["--stage", "screen"]).stage == "screen"
    assert parse_args(["--stage", "backtest"]).stage == "backtest"


def test_selection_state_round_trip(tmp_path: Path) -> None:
    """The backtest-only stage must replay the exact frozen research selection."""
    from research.src.run_pipeline import load_selection_state, write_selection_state

    signals = pd.DataFrame({"symbol": ["A"], "date": ["2026-01-01"]})
    config = {"splits": [0.6, 0.2, 0.2], "shortlist": {"max_families": 2}}
    shortlist = [
        {"rule": "orb_5", "params": "fixed_2r", "exit_spec": "fixed_2r", "direction": "long"}
    ]
    buckets = pd.DataFrame({"params": ["a"], "expectancy": [1.0]})
    path = tmp_path / "selection_state.json"
    write_selection_state(path, signals, config, shortlist, {"chg_pct_min": 2.0}, {}, buckets)

    loaded = load_selection_state(path, signals, config)
    assert loaded is not None
    assert loaded["shortlist"] == shortlist
    assert loaded["filters"] == {"chg_pct_min": 2.0}
    assert pd.DataFrame(loaded["buckets"]).equals(buckets)
    other = pd.DataFrame({"symbol": ["B"], "date": ["2026-01-01"]})
    assert load_selection_state(path, other, config) is None


def test_backtest_stage_reuses_cached_selection_and_returns_gate_exit_code(
    monkeypatch, tmp_path: Path
) -> None:
    """--stage backtest skips audit/screen; a failed gate returns nonzero."""
    import yaml

    from research.src import run_pipeline

    config = {
        "splits": [0.6, 0.2, 0.2],
        "gate": {"slippage_multiplier": 2},
        "expected_bars_per_session": 375,
        "walk_forward": {"train_days": 3, "test_days": 2},
    }
    config_path = tmp_path / "pipeline.yaml"
    config_path.write_text(yaml.safe_dump(config), encoding="utf-8")
    signals = pd.DataFrame(
        {"symbol": ["A", "B", "C"], "date": ["2026-01-01", "2026-01-02", "2026-01-03"]}
    )
    sessions = {("A", "2026-01-01"): pd.DataFrame({"close": [1.0]})}
    monkeypatch.setattr(run_pipeline, "CONFIG_PATH", config_path)
    monkeypatch.setattr(run_pipeline, "REPORTS_DIR", tmp_path / "reports")
    monkeypatch.setattr(run_pipeline, "SCANNER_CSV", tmp_path / "signals.csv")
    monkeypatch.setattr(run_pipeline, "CACHE_DIR", tmp_path / "cache")
    monkeypatch.setattr(run_pipeline.data_loader, "load_scanner_signals", lambda _: signals)
    monkeypatch.setattr(run_pipeline.data_loader, "load_session_bars", lambda *a: sessions)

    def forbidden(*args, **kwargs):
        raise AssertionError("audit/screen must not rerun when cached selection exists")

    monkeypatch.setattr(run_pipeline, "run_audit_stage", forbidden)
    monkeypatch.setattr(run_pipeline, "build_shortlist", forbidden)
    monkeypatch.setattr(run_pipeline.stage1_screen, "screen_events", forbidden)
    monkeypatch.setattr(
        run_pipeline.signal_time,
        "reconstruct_all",
        lambda frame, bars: frame.assign(
            reconstruction_status="unique", signal_time=pd.Timestamp("2026-01-01 09:29")
        ),
    )
    monkeypatch.setattr(run_pipeline, "write_manifest", lambda *a, **k: None)
    monkeypatch.setattr(run_pipeline, "write_reports", lambda *a, **k: None)
    monkeypatch.setattr(
        run_pipeline,
        "evaluate_shortlist",
        lambda *a, **k: {
            "comparison": [],
            "gate_results": {"x": {"gate": (False, ["no edge"])}},
            "oos_results": {},
            "walk_forward": [],
        },
    )

    state_path = tmp_path / "cache" / "selection_state.json"
    state_path.parent.mkdir(parents=True, exist_ok=True)
    run_pipeline.write_selection_state(
        state_path,
        signals,
        config,
        [{"rule": "orb_5", "exit_spec": "fixed_2r", "direction": "long"}],
        {},
        {},
        pd.DataFrame(),
    )

    assert run_pipeline.main(["--stage", "backtest"]) == 1


def test_audit_stage_returns_before_reconstruction(monkeypatch, tmp_path: Path) -> None:
    """--stage audit writes only the data-quality report and exits zero."""
    from research.src import run_pipeline

    signals = pd.DataFrame({"symbol": ["A"], "date": ["2026-01-01"]})
    monkeypatch.setattr(run_pipeline.data_loader, "load_scanner_signals", lambda _: signals)
    monkeypatch.setattr(run_pipeline.data_loader, "load_session_bars", lambda *a: {})
    monkeypatch.setattr(run_pipeline.data_loader, "prior_session_volume_lookup", lambda *a: {})
    monkeypatch.setattr(run_pipeline, "REPORTS_DIR", tmp_path)
    monkeypatch.setattr(
        run_pipeline,
        "run_audit_stage",
        lambda *a, **k: pd.DataFrame({"severity": []}),
    )
    monkeypatch.setattr(run_pipeline, "write_manifest", lambda *a, **k: None)

    def forbidden(*args, **kwargs):
        raise AssertionError("Stage 1 must not run in the audit stage")

    monkeypatch.setattr(run_pipeline.signal_time, "reconstruct_all", forbidden)
    assert run_pipeline.main(["--stage", "audit"]) == 0
