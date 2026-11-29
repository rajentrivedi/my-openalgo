"""Tests for the NSE intraday cost model.

The literal ``CostModel`` values below are fixed test inputs, not claims about
current tariff rates. Production rates live in ``config/pipeline.yaml`` and are
sourced/cited in ``research/docs/cost_model.md``.
"""

from __future__ import annotations

from pathlib import Path

import pytest
import yaml

from research.src.costs import CostModel, slippage_price, trade_cost

CONFIG_PATH = Path(__file__).resolve().parents[1] / "config" / "pipeline.yaml"


def test_trade_cost_includes_all_components():
    m = CostModel(
        brokerage_per_order=20,
        brokerage_pct=0.0003,
        stt_intraday_pct=0.00025,
        exchange_txn_pct=0.0000325,
        gst_pct=0.18,
        sebi_pct=0.000001,
        stamp_duty_buy_pct=0.00015,
        slippage_bps=5,
        spread_bps=2,
    )
    assert trade_cost(m, "buy", 100.0, 100) > trade_cost(m, "sell", 100.0, 100)
    assert trade_cost(m, "buy", 100.0, 100) >= 20


def test_slippage_is_adverse_both_sides():
    m = CostModel(
        brokerage_per_order=20,
        brokerage_pct=0,
        stt_intraday_pct=0,
        exchange_txn_pct=0,
        gst_pct=0,
        sebi_pct=0,
        stamp_duty_buy_pct=0,
        slippage_bps=10,
        spread_bps=0,
    )
    assert slippage_price(m, 100.0, "long") > 100.0
    assert slippage_price(m, 100.0, "short") < 100.0


def test_from_config_reads_sourced_rates():
    with CONFIG_PATH.open(encoding="utf-8") as handle:
        config = yaml.safe_load(handle)
    model = CostModel.from_config(config)
    assert model.brokerage_per_order == 20
    assert model.brokerage_pct == 0.0003
    assert model.stt_intraday_pct == 0.00025
    assert model.exchange_txn_pct == 0.0000307
    assert model.gst_pct == 0.18
    assert model.sebi_pct == 0.000001
    assert model.stamp_duty_buy_pct == 0.00003
    assert model.slippage_bps == 5
    assert model.spread_bps == 2


def test_buy_and_sell_asymmetry_is_explicit():
    m = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 20,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0.00025,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0.00003,
                "slippage_bps": 0,
                "spread_bps": 0,
            }
        }
    )
    # Buy pays stamp duty only; sell pays STT only at the sourced tariff. The
    # model applies STT on both legs (see docs), so the buy leg costs exactly
    # the buy-side stamp duty more than the sell leg.
    assert trade_cost(m, "buy", 100.0, 100) - trade_cost(m, "sell", 100.0, 100) == pytest.approx(
        0.3
    )


def test_spread_widens_adverse_adjustment_on_both_sides():
    no_spread = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 0,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0,
                "slippage_bps": 5,
                "spread_bps": 0,
            }
        }
    )
    with_spread = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 0,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0,
                "slippage_bps": 5,
                "spread_bps": 3,
            }
        }
    )
    assert slippage_price(with_spread, 100.0, "long") > slippage_price(no_spread, 100.0, "long")
    assert slippage_price(with_spread, 100.0, "short") < slippage_price(no_spread, 100.0, "short")


def test_invalid_side_and_direction_raise():
    m = CostModel.from_config(
        {
            "costs": {
                "brokerage_per_order": 0,
                "brokerage_pct": 0,
                "stt_intraday_pct": 0,
                "exchange_txn_pct": 0,
                "gst_pct": 0,
                "sebi_pct": 0,
                "stamp_duty_buy_pct": 0,
                "slippage_bps": 0,
                "spread_bps": 0,
            }
        }
    )
    with pytest.raises(ValueError):
        trade_cost(m, "hold", 100.0, 1)
    with pytest.raises(ValueError):
        slippage_price(m, 100.0, "flat")


def test_from_config_rejects_missing_costs():
    with pytest.raises(ValueError):
        CostModel.from_config({})
