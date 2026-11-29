"""Tests for the Stage 0 data audit checks and the quality report writer."""

from pathlib import Path

import pandas as pd
import pytest

from research.src.data_audit import (
    audit_scanner,
    audit_sessions,
    prev_volume_consistency,
    write_data_quality_report,
)


def _scanner_frame(**overrides) -> pd.DataFrame:
    """One valid scanner row, with any column overridable for a failing case."""
    row = {
        "date": ["2026-01-01"],
        "symbol": ["X"],
        "ltp": [102.5],
        "prev_close": [100.0],
        "chg_pct": [2.5],
        "volume": [1000.0],
        "prev_volume": [0.05],
        "vol_ratio": [20000.0],
        "ema10_prev": [1.0],
        "rsi14_15m": [70.0],
        "pct_ok": [True],
        "vol_ok": [True],
        "ema_ok": [True],
        "rsi_ok": [True],
        "matched": [True],
    }
    row.update(overrides)
    return pd.DataFrame(row)


def test_extreme_vol_ratio_flagged_not_dropped():
    df = pd.DataFrame(
        {
            "date": ["2026-01-01"],
            "symbol": ["X"],
            "chg_pct": [2.5],
            "volume": [1000.0],
            "prev_volume": [0.05],
            "vol_ratio": [20000.0],
            "ema10_prev": [1.0],
            "rsi14_15m": [70.0],
            "pct_ok": [True],
            "vol_ok": [True],
            "ema_ok": [True],
            "rsi_ok": [True],
            "matched": [True],
        }
    )
    findings = audit_scanner(df)
    assert len(df) == 1
    assert any(
        f.check == "extreme_vol_ratio" and f.rows_affected == 1 for f in findings.itertuples()
    )


def test_audit_sessions_flags_incomplete_and_invalid_ohlc():
    idx = pd.date_range("2026-01-01 09:15", periods=3, freq="min", tz="Asia/Kolkata")
    bars = pd.DataFrame(
        {
            "open": [1, 2, 3],
            "high": [1, 2, 3],
            "low": [1, 2, 3],
            "close": [1, 2, 3],
            "volume": [10, 0, 10],
        },
        index=idx,
    )
    findings = audit_sessions({("X", "2026-01-01"): bars}, expected_bars=375)
    assert set(findings.check) >= {"incomplete_session", "nonpositive_volume"}


def test_audit_scanner_never_mutates_input_and_flags_band_violation():
    df = _scanner_frame(chg_pct=[3.5])
    before = df.copy(deep=True)

    findings = audit_scanner(df)

    pd.testing.assert_frame_equal(df, before)
    band = findings.set_index("check").loc["chg_pct_out_of_band"]
    assert band.rows_affected == 1
    assert "2.0" in band.detail and "2.999" in band.detail


@pytest.mark.parametrize(
    ("chg_pct", "flagged"),
    [(2.0, False), (2.999, False), (2.9990001, True), (1.999, True)],
)
def test_chg_pct_band_boundaries_are_inclusive(chg_pct: float, flagged: bool):
    ltp = 100.0 * (1.0 + chg_pct / 100.0)
    df = _scanner_frame(chg_pct=[chg_pct], ltp=[ltp], prev_close=[100.0])

    findings = audit_scanner(df).set_index("check")

    assert findings.loc["chg_pct_out_of_band"].rows_affected == (1 if flagged else 0)
    assert findings.loc["price_field_invariants"].rows_affected == 0


def test_audit_scanner_flags_duplicates_nulls_and_price_invariants():
    df = pd.concat(
        [_scanner_frame(), _scanner_frame(rsi14_15m=[float("nan")], ltp=[0.0])],
        ignore_index=True,
    )

    findings = audit_scanner(df).set_index("check")

    assert findings.loc["duplicate_keys"].rows_affected == 1
    assert findings.loc["nulls"].rows_affected == 1
    assert findings.loc["price_field_invariants"].rows_affected == 1
    assert "rsi14_15m" in findings.loc["nulls"].detail


def test_audit_scanner_reports_missing_required_columns():
    df = _scanner_frame().drop(columns=["volume"])

    findings = audit_scanner(df).set_index("check")

    assert findings.loc["required_columns"].rows_affected == 1
    assert "volume" in findings.loc["required_columns"].detail


def test_audit_sessions_flags_duplicate_ohlc_and_corporate_action():
    idx = pd.DatetimeIndex(
        ["2026-01-01 09:15", "2026-01-01 09:15", "2026-01-01 09:16"],
        tz="Asia/Kolkata",
    )
    bars = pd.DataFrame(
        {
            "open": [10.0, 10.0, 100.0],
            "high": [11.0, 11.0, 100.0],
            "low": [9.0, 9.0, 99.0],
            "close": [10.5, 10.5, 101.0],
            "volume": [1.0, 1.0, 1.0],
        },
        index=idx,
    )

    findings = audit_sessions({("X", "2026-01-01"): bars}).set_index("check")

    assert findings.loc["duplicate_timestamps"].rows_affected == 1
    assert findings.loc["ohlc_invariant"].rows_affected == 1
    assert findings.loc["corporate_action_candidate"].rows_affected == 1


def test_audit_sessions_counts_empty_session_as_missing_and_incomplete():
    empty = pd.DataFrame(
        columns=["open", "high", "low", "close", "volume"],
        index=pd.DatetimeIndex([], tz="Asia/Kolkata"),
    )

    findings = audit_sessions({("X", "2026-01-01"): empty}).set_index("check")

    assert findings.loc["missing_session"].rows_affected == 1
    assert findings.loc["incomplete_session"].rows_affected == 1
    assert findings.loc["missing_minutes"].rows_affected == 375


def test_audit_sessions_counts_affected_sessions_not_bars():
    short_idx = pd.date_range("2026-01-01 09:15", periods=3, freq="min", tz="Asia/Kolkata")
    full_idx = pd.date_range("2026-01-02 09:15", periods=375, freq="min", tz="Asia/Kolkata")
    bars = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 10.0},
        index=short_idx,
    )
    full = bars.reindex(full_idx).fillna(1.0)

    findings = audit_sessions({("X", "2026-01-01"): bars, ("X", "2026-01-02"): full}).set_index(
        "check"
    )

    assert findings.loc["incomplete_session"].rows_affected == 1
    assert findings.loc["incomplete_session"].detail.startswith("1/2 sessions")
    assert findings.loc["missing_minutes"].rows_affected == 372


def test_audit_sessions_flags_excess_bars_without_type_error():
    idx = pd.date_range("2026-01-01 09:15", periods=5, freq="min", tz="Asia/Kolkata")
    bars = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": 10.0},
        index=idx,
    )

    findings = audit_sessions({("X", "2026-01-01"): bars}, expected_bars=3).set_index("check")

    assert findings.loc["excess_bars"].rows_affected == 1
    assert "5 bars" in findings.loc["excess_bars"].detail
    assert findings.loc["incomplete_session"].rows_affected == 0


def test_prev_volume_consistency_compares_both_interpretations():
    prior_idx = pd.DatetimeIndex(
        ["2026-01-01 09:15", "2026-01-01 09:29", "2026-01-01 10:00"],
        tz="Asia/Kolkata",
    )
    prior = pd.DataFrame(
        {"open": 1.0, "high": 1.0, "low": 1.0, "close": 1.0, "volume": [10.0, 20.0, 100.0]},
        index=prior_idx,
    )
    df = pd.DataFrame(
        {"date": [pd.Timestamp("2026-01-02")], "symbol": ["X"], "prev_volume": [30.0]}
    )
    before = df.copy(deep=True)

    result = prev_volume_consistency(df, {("X", "2026-01-01"): prior})

    pd.testing.assert_frame_equal(df, before)
    row = result.iloc[0]
    assert row["prev_volume_prior_session_0929"] == 30.0
    assert row["prev_volume_full_day"] == 130.0
    assert row["prev_volume_ratio_0929"] == pytest.approx(1.0)
    assert row["prev_volume_ratio_full_day"] == pytest.approx(30.0 / 130.0)


def test_prev_volume_consistency_uses_full_prior_trading_session():
    """A prior non-signal trading day must be the reference, not the prior signal day."""
    df = pd.DataFrame(
        {"date": [pd.Timestamp("2026-01-03")], "symbol": ["X"], "prev_volume": [30.0]}
    )
    signal_sessions = {("X", "2026-01-02"): pd.DataFrame({"volume": [999.0]})}
    full_lookup = {"X": {"2026-01-02": (30.0, 130.0)}}

    result = prev_volume_consistency(df, signal_sessions, prior_lookup=full_lookup)

    row = result.iloc[0]
    assert row["prev_volume_prior_session_0929"] == 30.0
    assert row["prev_volume_full_day"] == 130.0
    assert row["prev_volume_ratio_0929"] == pytest.approx(1.0)
    assert row["prev_volume_ratio_full_day"] == pytest.approx(30.0 / 130.0)


def test_prev_volume_consistency_is_nan_without_a_prior_session():
    df = pd.DataFrame(
        {"date": [pd.Timestamp("2026-01-02")], "symbol": ["X"], "prev_volume": [30.0]}
    )

    result = prev_volume_consistency(df, {})

    assert pd.isna(result.iloc[0]["prev_volume_prior_session_0929"])
    assert pd.isna(result.iloc[0]["prev_volume_full_day"])


def test_write_data_quality_report_has_heading_and_one_section_per_check(tmp_path: Path):
    findings = pd.DataFrame(
        [
            {
                "check": "extreme_vol_ratio",
                "severity": "warning",
                "rows_affected": 5,
                "detail": "5 rows with vol_ratio > 50; retained unchanged.",
            },
            {
                "check": "nonpositive_volume",
                "severity": "error",
                "rows_affected": 56,
                "detail": "56 bars have volume <= 0.",
            },
        ]
    )
    path = tmp_path / "reports" / "data_quality_report.md"

    write_data_quality_report(findings, path)

    text = path.read_text(encoding="utf-8")
    assert text.startswith("## Data Quality")
    assert text.count("### extreme_vol_ratio") == 1
    assert text.count("### nonpositive_volume") == 1
    assert "Rows affected: `5`" in text
    assert "### Downstream handling of incomplete sessions" in text
    assert "never padded" in text
    # The engine squares off at the last available bar; it does not exclude a
    # short session nor leave a stop unresolved after its final bar.
    assert "squared off" in text and "last available bar" in text
    assert "unresolved, not a fill" not in text
    assert "exclusion count" not in text
