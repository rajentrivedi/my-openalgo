"""Tests for markdown report writers, chart PNGs and the run manifest.

The data-quality writer itself is owned by Task 2; this module checks that the
report package re-exports it and that every generated document carries an
EXPLORATORY / VALIDATED label. The key contract is that a failed acceptance
gate must never be promoted: ``no validated strategy found`` is written in
plain lowercase text.
"""

from __future__ import annotations

import hashlib
import re
from pathlib import Path

import numpy as np
import pandas as pd
import pytest

from research.src import report
from research.src.backtest import BacktestResult, Trade
from research.src.data_audit import FINDING_COLUMNS
from research.src.stage1_screen import STAGE1_LABEL

IST = "Asia/Kolkata"
CAPITAL = 100_000.0


# --- local helpers -----------------------------------------------------------


def _buckets() -> pd.DataFrame:
    """Stage 1 buckets with a single (degenerate) signal hour and clear leaders."""
    return pd.DataFrame(
        {
            "stage_label": [STAGE1_LABEL] * 3,
            "chg_pct_bucket": ["2.0-2.5", "2.5-3.0", "2.5-3.0"],
            "vol_ratio_bucket": ["<1.5", "2-2.5", "2-2.5"],
            "rsi_bucket": ["50-55", ">=70", ">=70"],
            "entry_hour": [9, 9, 9],
            "n_events": [40, 35, 30],
            "continuation_rate": [0.5, 0.6, 0.7],
            "avg_forward_return_pct": [0.1, 0.8, 0.6],
            "avg_mfe_pct": [1.0, 2.0, 1.5],
            "avg_mae_pct": [-1.0, -2.0, -1.5],
        }
    )


def _trade(signal_id: str, when: str, pnl_net: float) -> Trade:
    """A zero-fee long whose raw prices reproduce ``pnl_net`` exactly."""
    date = "2026-11-02"
    price = 100.0
    quantity = 10
    exit_price = price + pnl_net / quantity
    return Trade(
        signal_id=signal_id,
        symbol="AAA",
        date=date,
        direction="long",
        rule="orb_15",
        timestamp=pd.Timestamp(f"{date} {when}", tz=IST),
        price=price,
        stop=95.0,
        target=120.0,
        exit_timestamp=pd.Timestamp(f"{date} 15:29", tz=IST),
        exit_price=exit_price,
        exit_reason="eod",
        pnl_gross=pnl_net,
        pnl_net=pnl_net,
        r_multiple=pnl_net / (abs(price - 95.0) * quantity),
        quantity=quantity,
        fees=0.0,
    )


def _trades() -> list[Trade]:
    """Two trades in each of three windows; 09:30-10:00 has the best expectancy."""
    return [
        _trade("a", "09:35", 100.0),
        _trade("b", "09:45", 120.0),
        _trade("c", "10:05", 10.0),
        _trade("d", "10:15", -5.0),
        _trade("e", "14:35", 200.0),
        _trade("f", "14:45", -10.0),
    ]


def _result(trades: list[Trade]) -> BacktestResult:
    """Two equity marks per session, with the engine's closing-capital invariant."""
    if not trades:
        index = pd.DatetimeIndex([pd.Timestamp("2026-11-02 09:15", tz=IST)])
        curve = pd.Series([CAPITAL], index=index, dtype=float)
    else:
        index = pd.DatetimeIndex(
            [
                pd.Timestamp("2026-11-02 09:15", tz=IST),
                pd.Timestamp("2026-11-02 15:29", tz=IST),
            ]
        )
        pnl = float(sum(trade.pnl_net for trade in trades))
        curve = pd.Series([CAPITAL, CAPITAL + pnl], index=index, dtype=float)
    blocked = pd.DataFrame(columns=["signal_id", "symbol", "date", "timestamp", "reason"])
    return BacktestResult(trades=trades, equity_curve=curve, blocked_entries=blocked)


def _rankings() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "symbol": ["AAA", "BBB"],
            "rank": [1.0, np.nan],
            "status": ["ranked", "insufficient_sample"],
            "signals": [12, 2],
            "continuation_rate": [0.6, 0.5],
            "avg_return": [0.4, 0.1],
            "mfe": [1.2, 0.3],
            "mae": [-0.5, -0.2],
            "win_rate": [0.66, 0.5],
            "expectancy": [120.0, 10.0],
            "profit_factor": [2.0, np.inf],
            "drawdown": [1.5, 0.4],
            "wilson_low": [0.38, 0.09],
            "wilson_high": [0.86, 0.91],
        }
    )


def _stress() -> pd.DataFrame:
    return pd.DataFrame({"multiplier": [1.0, 2.0, 3.0], "expectancy": [123.4, 60.1, -5.5]})


def _sensitivity() -> pd.DataFrame:
    return pd.DataFrame(
        {
            "params": ["orb_5", "orb_15", "orb_30"],
            "total_trades": [40, 35, 30],
            "expectancy": [10.0, 300.0, 5.0],
            "profit_factor": [1.1, 2.5, 1.05],
            "max_drawdown_pct": [8.0, 3.0, 9.0],
            "dominance_share": [0.03, 0.9, 0.02],
            "fragile": [False, True, False],
        }
    )


# --- brief-mandated tests ----------------------------------------------------


def test_writers_emit_exploratory_and_data_quality_labels(tmp_path: Path) -> None:
    findings = pd.DataFrame(
        [
            {
                "check": "duplicate_keys",
                "severity": "error",
                "rows_affected": 0,
                "detail": "no duplicate keys",
            }
        ],
        columns=FINDING_COLUMNS,
    )
    report.write_data_quality_report(findings, tmp_path / "data_quality_report.md")
    report.write_scanner_summary(_buckets(), tmp_path / "scanner_summary.md")
    report.write_strategy_comparison(
        [{"rule": "orb_15", "expectancy": 10.0, "total_trades": 40}],
        tmp_path / "strategy_comparison.md",
    )
    report.write_strategy_rules(
        {"orb_15": {"trigger": "orb_breakout", "direction": "long"}},
        {"fixed_2r": {"target_r": 2.0}},
        tmp_path / "strategy_rules.md",
    )
    report.write_stock_rankings(_rankings(), tmp_path / "stock_rankings.md")
    report.write_robustness(_sensitivity(), _stress(), tmp_path / "robustness.md")

    assert "## Data Quality" in (tmp_path / "data_quality_report.md").read_text()
    for name in (
        "scanner_summary.md",
        "strategy_comparison.md",
        "strategy_rules.md",
        "stock_rankings.md",
        "robustness.md",
    ):
        text = (tmp_path / name).read_text(encoding="utf-8")
        assert "EXPLORATORY" in text, name
        assert "VALIDATED" in text, name


def test_failed_gate_writes_no_validated_strategy(tmp_path: Path) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions({"gate": (False, ["OOS trades 12 < 30 required"])}, path)
    text = path.read_text(encoding="utf-8")
    assert "no validated strategy found" in text
    assert "**Status: EXPLORATORY" in text
    assert "OOS trades 12 < 30 required" in text


def test_failed_bare_gate_tuple_never_validates(tmp_path: Path) -> None:
    """A bare (False, reasons) tuple must not be coerced by sequence truthiness."""
    path = tmp_path / "conclusions.md"
    report.write_conclusions((False, ["OOS trades 12 < 30 required"]), path)
    text = path.read_text(encoding="utf-8")
    assert "**Status: EXPLORATORY" in text
    assert "**Status: VALIDATED" not in text
    assert "no validated strategy found" in text
    assert "OOS trades 12 < 30 required" in text


def test_failed_gate_tuple_inside_list_never_validates(tmp_path: Path) -> None:
    """Non-empty tuples/strings in a list are not passing gate outcomes."""
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        [(False, ["CI includes zero"]), (False, ["profit factor too low"])], path
    )
    text = path.read_text(encoding="utf-8")
    assert "**Status: EXPLORATORY" in text
    assert "**Status: VALIDATED" not in text
    assert "no validated strategy found" in text
    assert "CI includes zero" in text
    assert "profit factor too low" in text


@pytest.mark.parametrize("ci_low", [None, float("nan"), -0.1, 0.0, "n/a"])
def test_reported_pass_without_positive_ci_is_not_validated(tmp_path: Path, ci_low: object) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions({"gate": (True, []), "ci_low": ci_low, "stress": _stress()}, path)
    text = path.read_text(encoding="utf-8")
    assert "**Status: EXPLORATORY" in text
    assert "**Status: VALIDATED" not in text
    assert "no validated strategy found" in text
    assert "VALIDATED status is withheld" in text


def test_reported_pass_with_negative_gate_stress_is_not_validated(tmp_path: Path) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        {
            "gate": (True, []),
            "ci_low": 0.5,
            "stress": pd.DataFrame(
                {"multiplier": [1.0, 2.0, 3.0], "expectancy": [123.4, -1.0, -5.5]}
            ),
        },
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "**Status: EXPLORATORY" in text
    assert "**Status: VALIDATED" not in text
    assert "gate-multiplier stress expectancy is not positive" in text


def test_data_quality_report_wrapper_adds_status_without_losing_heading(
    tmp_path: Path,
) -> None:
    findings = pd.DataFrame(
        [
            {
                "check": "duplicate_keys",
                "severity": "error",
                "rows_affected": 0,
                "detail": "no duplicate keys",
            }
        ],
        columns=FINDING_COLUMNS,
    )
    path = tmp_path / "data_quality_report.md"
    report.write_data_quality_report(findings, path)
    text = path.read_text(encoding="utf-8")
    status = "**Status: EXPLORATORY — data quality audit, not a strategy result**"
    assert status in text
    assert "## Data Quality" in text
    assert text.index(status) < text.index("## Data Quality")


def test_plot_equity_and_drawdown_writes_one_png(tmp_path: Path) -> None:
    report.plot_equity_and_drawdown(_result(_trades()), tmp_path)
    files = sorted(path.name for path in tmp_path.glob("*.png"))
    assert files == ["equity_and_drawdown.png"]
    data = (tmp_path / "equity_and_drawdown.png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) > 1000


def test_plot_monthly_returns_writes_one_png(tmp_path: Path) -> None:
    report.plot_monthly_returns(_result(_trades()), tmp_path)
    files = sorted(path.name for path in tmp_path.glob("*.png"))
    assert files == ["monthly_returns.png"]
    data = (tmp_path / "monthly_returns.png").read_bytes()
    assert data.startswith(b"\x89PNG\r\n\x1a\n")
    assert len(data) > 1000


# --- non-vacuous coverage of all 16 deliverables -----------------------------


def test_scanner_summary_flags_degenerate_entry_hour_and_best_buckets(
    tmp_path: Path,
) -> None:
    path = tmp_path / "scanner_summary.md"
    report.write_scanner_summary(_buckets(), path)
    text = path.read_text(encoding="utf-8")
    assert STAGE1_LABEL in text
    assert "degenerate" in text
    assert "09:29" in text
    assert "Stage 2" in text
    assert "2.5-3.0" in text  # best chg_pct bucket by exploratory forward return
    assert "2-2.5" in text  # best vol_ratio bucket
    assert ">=70" in text  # best RSI bucket
    assert "not expectancy" in text


def test_conclusions_name_thresholds_timeframe_and_stage2_entry_window(
    tmp_path: Path,
) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        {
            "gate": (True, []),
            "buckets": _buckets(),
            "best_timeframe": "orb_15 (15-minute ORB)",
            "oos_metrics": {
                "oos_trades": 42,
                "profit_factor": 1.8,
                "max_drawdown_pct": 4.2,
                "expectancy": 123.4,
            },
            "ci_low": 0.5,
            "ci_high": 2.0,
            "stress": _stress(),
            "monthly": pd.DataFrame(
                {"month": ["2026-11", "2026-10"], "trades": [20, 22], "pnl_net": [2500.0, -400.0]}
            ),
            "trades": _trades(),
            "candidates": pd.DataFrame(
                {"rule": ["orb_15"], "expectancy": [123.4], "total_trades": [42]}
            ),
        },
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "**Status: VALIDATED" in text
    assert "no validated strategy found" not in text
    assert "2.5-3.0" in text
    assert "orb_15 (15-minute ORB)" in text
    assert "09:30–10:00" in text
    assert "Stage 2 actual entry timestamps" in text
    assert "degenerate" in text
    assert "123.4" in text  # OOS expectancy
    assert "95% CI" in text
    assert "2026-11" in text  # monthly performance analysis
    assert "Why it worked" in text
    assert "2.0-2.999" in text  # risks / limitations
    assert "478" in text
    assert "prev_volume" in text
    assert "cost" in text.lower()


def test_conclusions_support_multiple_candidate_gate_results(tmp_path: Path) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        {
            "orb_15": {
                "gate": {"passed": True, "reasons": []},
                "oos_metrics": {"total_trades": 35, "profit_factor": 1.5},
                "ci_low": 0.25,
                "ci_high": 1.5,
            },
            "orb_5": {
                "gate": {"passed": False, "reasons": ["OOS trades 8 < 30 required"]},
            },
        },
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "**Status: VALIDATED" in text
    assert "orb_15" in text
    assert "OOS trades 8 < 30 required" in text
    assert "no validated strategy found" not in text


def test_conclusions_require_explicit_ci_when_gate_data_is_missing(
    tmp_path: Path,
) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions({}, path)
    text = path.read_text(encoding="utf-8")
    assert "no validated strategy found" in text
    assert "95% CI" in text
    assert "not established" in text.lower()


def test_conclusions_never_treats_evidence_keys_as_passing_candidates(
    tmp_path: Path,
) -> None:
    """A buckets/trades mapping is evidence, not a gate outcome."""
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        {"buckets": _buckets(), "trades": _trades(), "best_timeframe": "orb_15"},
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "no validated strategy found" in text
    assert "**Status: EXPLORATORY" in text
    assert "09:30–10:00" in text


def test_entry_times_only_window_uses_counts_and_says_expectancy_is_unknown(
    tmp_path: Path,
) -> None:
    path = tmp_path / "conclusions.md"
    report.write_conclusions(
        {
            "gate": (False, ["OOS trades 12 < 30 required"]),
            "entry_times": [
                pd.Timestamp("2026-11-02 09:35", tz=IST),
                pd.Timestamp("2026-11-02 09:45", tz=IST),
                pd.Timestamp("2026-11-02 10:05", tz=IST),
            ],
        },
        path,
    )
    text = path.read_text(encoding="utf-8")
    assert "**Best trading time window: 09:30–10:00**" in text
    assert "Only entry counts are available" in text
    assert "no validated strategy found" in text


def test_robustness_reports_fragility_and_gate_multiplier_row(tmp_path: Path) -> None:
    path = tmp_path / "robustness.md"
    report.write_robustness(_sensitivity(), _stress(), path)
    text = path.read_text(encoding="utf-8")
    assert "fragile" in text.lower()
    assert "orb_15" in text
    assert "0.9" in text
    assert "|" in text
    assert "2" in text  # gate multiplier row
    assert "fixed exposure" in text.lower()


def test_strategy_rules_flags_variants_not_evaluated(tmp_path: Path) -> None:
    """Unevaluated presets must be labelled, never presented as tested."""
    report.write_strategy_rules(
        {},
        {"fixed_2r": {"target_r": 2.0}, "orb_opposite_stop": {"stop_pct": 0.0}},
        tmp_path / "strategy_rules.md",
        unevaluated=("orb_opposite_stop",),
    )
    text = (tmp_path / "strategy_rules.md").read_text(encoding="utf-8")
    assert "Variants NOT evaluated" in text
    assert "`orb_opposite_stop`" in text
    assert "reduce to `fixed_2r`" in text


def test_baseline_risks_match_engine_incomplete_session_behavior() -> None:
    """Docs must not claim stops go unresolved or sessions get excluded."""
    text = " ".join(report.BASELINE_RISKS)
    assert "squared off" in text
    assert "retained" in text
    assert "unresolved" not in text
    assert "exclusion count" not in text


def test_write_robustness_renders_walk_forward_folds(tmp_path: Path) -> None:
    """The report must expose wired folds, not only sensitivity and stress."""
    folds = [
        {
            "candidate": "r :: fixed_2r",
            "fold": 1,
            "train_start": "2026-01-01",
            "train_end": "2026-01-03",
            "test_start": "2026-01-04",
            "test_end": "2026-01-05",
            "train_trades": 12,
            "train_expectancy": 1.5,
            "test_trades": 6,
            "test_expectancy": -0.25,
        }
    ]
    report.write_robustness(
        pd.DataFrame(), pd.DataFrame(), tmp_path / "robustness.md", walk_forward=folds
    )
    text = (tmp_path / "robustness.md").read_text(encoding="utf-8")
    assert "Walk-forward folds" in text
    assert "2026-01-04" in text and "r :: fixed_2r" in text
    assert "research and validation dates only" in text


def test_stock_rankings_keep_insufficient_sample_and_mfe_caveat(tmp_path: Path) -> None:
    path = tmp_path / "stock_rankings.md"
    report.write_stock_rankings(_rankings(), path)
    text = path.read_text(encoding="utf-8")
    assert "AAA" in text
    assert "insufficient_sample" in text
    assert "Wilson" in text
    assert "realised entry-to-exit" in text
    assert "Stage 1" in text


def test_write_run_manifest_records_hashes_version_and_utc_timestamp(
    tmp_path: Path,
) -> None:
    csv = tmp_path / "signals.csv"
    csv.write_text("abc", encoding="utf-8")
    expected_digest = hashlib.sha256(b"abc").hexdigest()
    path = tmp_path / "run_manifest.md"
    report.write_run_manifest(
        path,
        {"scanner_csv": str(csv), "audit_note": "sha256:deadbeef"},
    )
    text = path.read_text(encoding="utf-8")
    assert expected_digest in text
    assert "sha256:deadbeef" in text
    assert "scanner_csv" in text
    assert "UTC" in text
    assert re.search(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}", text)
    assert "code version" in text.lower()


def test_charts_handle_empty_results(tmp_path: Path) -> None:
    empty = _result([])
    report.plot_equity_and_drawdown(empty, tmp_path / "equity")
    report.plot_monthly_returns(empty, tmp_path / "monthly")
    assert (tmp_path / "equity" / "equity_and_drawdown.png").exists()
    assert (tmp_path / "monthly" / "monthly_returns.png").exists()


def test_default_report_paths_are_under_reports_dir() -> None:
    assert report.REPORTS_DIR.name == "reports"
    assert report.REPORTS_DIR.parent == report.RESEARCH_ROOT
    assert all(
        name.endswith(".md")
        for name in (
            report.SCANNER_SUMMARY,
            report.STRATEGY_COMPARISON,
            report.STRATEGY_RULES,
            report.STOCK_RANKINGS,
            report.ROBUSTNESS,
            report.CONCLUSIONS,
            report.RUN_MANIFEST,
        )
    )


if __name__ == "__main__":
    raise SystemExit(pytest.main([__file__, "-v"]))
