"""NSE intraday transaction cost model.

Rates are **never** hardcoded here: ``CostModel.from_config`` reads them from a
``costs`` mapping in the pinned pipeline config (``research/config/pipeline.yaml``).
The values in that config were looked up from current broker tariff pages and
are cited, with access date, in ``research/docs/cost_model.md``.

Conventions (all deliberate, all documented in the docs file):

* brokerage is ``min(flat per-order fee, percentage * turnover)``, matching the
  cited tariff's "whichever is lower";
* GST is charged on brokerage + exchange transaction charge + SEBI charge;
* STT applies on the **sell** side only, matching the cited tariff;
* stamp duty applies on the **buy** side only, so a sell leg is dearer than a
  buy leg at identical price/quantity;
* ``direction`` is the **order side**: slippage and spread always move the
  execution price adversely, whether the order is an entry or an exit.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, fields
from typing import Any

BUY = "buy"
SELL = "sell"
LONG = "long"
SHORT = "short"
BPS_DENOMINATOR = 10_000.0

_BUY_LIKE = (LONG, BUY)
_SELL_LIKE = (SHORT, SELL)


@dataclass(frozen=True)
class CostModel:
    """Configurable NSE intraday cost rates as decimal fractions of turnover.

    ``brokerage_per_order`` is in rupees per executed order; ``slippage_bps``
    and ``spread_bps`` are in basis points; every ``*_pct`` field is a decimal
    fraction (e.g. 0.00025 == 0.025%).
    """

    brokerage_per_order: float
    brokerage_pct: float
    stt_intraday_pct: float
    exchange_txn_pct: float
    gst_pct: float
    sebi_pct: float
    stamp_duty_buy_pct: float
    slippage_bps: float
    spread_bps: float

    @classmethod
    def from_config(cls, config: Mapping[str, Any]) -> CostModel:
        """Build a model from the ``costs`` section of the pipeline config.

        All nine fields must be present; a missing section or field raises a
        ``ValueError`` naming what is missing rather than silently defaulting
        to a remembered rate.
        """
        rates = config.get("costs") if isinstance(config, Mapping) else None
        if not isinstance(rates, Mapping):
            raise ValueError("config must contain a 'costs' mapping of rate values")
        missing = [field.name for field in fields(cls) if field.name not in rates]
        if missing:
            raise ValueError(f"config['costs'] is missing required rates: {missing}")
        return cls(**{field.name: float(rates[field.name]) for field in fields(cls)})


def trade_cost(model: CostModel, side: str, price: float, quantity: int) -> float:
    """Total charges in rupees for one execution of ``side`` (``buy``/``sell``).

    Turnover is ``price * quantity``. Brokerage, exchange transaction charge,
    SEBI charge and GST apply to both sides. STT applies on the sell side and
    stamp duty on the buy side only, which makes the sell leg explicitly dearer
    than the buy leg at an identical price and quantity.
    """
    if side not in (BUY, SELL):
        raise ValueError(f"side must be 'buy' or 'sell', got {side!r}")

    turnover = float(price) * int(quantity)
    brokerage = min(model.brokerage_per_order, model.brokerage_pct * turnover)
    exchange = model.exchange_txn_pct * turnover
    sebi = model.sebi_pct * turnover
    gst = model.gst_pct * (brokerage + exchange + sebi)
    stt = model.stt_intraday_pct * turnover if side == SELL else 0.0
    stamp = model.stamp_duty_buy_pct * turnover if side == BUY else 0.0
    return brokerage + exchange + sebi + gst + stt + stamp


def slippage_price(model: CostModel, price: float, direction: str) -> float:
    """Return the adverse execution price for the given **order side**.

    Slippage and the full quoted spread are added together, then pushed in the
    unfavourable direction: a buy order pays up, a sell order receives less.
    ``long`` is an alias for ``buy`` and ``short`` for ``sell``. Exits must pass
    the exit order's side — ``"sell"`` for a long exit, ``"buy"`` for a short
    cover — so exits are adverse too, not just entries.
    """
    if direction not in _BUY_LIKE + _SELL_LIKE:
        raise ValueError(f"direction must be 'buy'/'long' or 'sell'/'short', got {direction!r}")

    factor = (model.slippage_bps + model.spread_bps) / BPS_DENOMINATOR
    if direction in _BUY_LIKE:
        return float(price) * (1.0 + factor)
    return float(price) * (1.0 - factor)
