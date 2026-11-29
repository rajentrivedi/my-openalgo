"""Costed event-driven intraday backtest engine with a capital ledger.

The engine consumes precomputed :class:`~research.src.entries.Entry` fills and
walks each session's 1-minute bars in strict chronological order. Exits are
evaluated with :func:`~research.src.exits.evaluate_exit` on every bar; costs and
adverse slippage are applied to both the entry and the exit leg. Time, EMA and
VWAP exits carry ``price=nan`` from the exit module: the decision is made on the
signal bar and the fill is taken at the *next* bar's open, never at the signal
bar's own open. Stops, targets and EOD fills use their exact prices directly.

The ledger starts with the configured capital, risks a fixed fraction of it per
trade (``risk_amount / |fill - stop|`` shares, capped by available capital),
allows at most ``max_concurrent_positions`` open trades, and blocks *new*
entries for a date once that date's realised net loss reaches
``daily_max_loss``. Existing positions always continue to their own exits.
Every position is squared off on the last bar of its session — no overnight
holding. Short sessions (fewer than 375 bars) are tolerated without padding.

``Trade.price`` and ``Trade.exit_price`` are raw (pre-slippage) prices, matching
the ``Entry`` convention; slippage and fees flow into ``pnl_net``, ``fees`` and
``r_multiple``. ``pnl_gross`` uses raw prices only.
"""

from __future__ import annotations

from collections import defaultdict
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import numpy as np
import pandas as pd

from research.src import indicators
from research.src.costs import CostModel, slippage_price, trade_cost
from research.src.entries import Entry
from research.src.exits import EXIT_SPECS, evaluate_exit

DEFERRED_REASONS = frozenset({"ema_exit", "vwap_exit", "time_exit"})
EOD_REASON = "eod"
BLOCK_COLUMNS = ["signal_id", "symbol", "date", "timestamp", "reason"]
DEFAULTS: dict[str, float | int] = {
    "capital": 100000,
    "risk_per_trade_pct": 0.5,
    "daily_max_loss": 3000,
    "max_concurrent_positions": 5,
}


@dataclass(frozen=True)
class Trade:
    """One closed position: all ``Entry`` fields plus costed exit and P&L."""

    signal_id: str
    symbol: str
    date: str
    direction: str
    rule: str
    timestamp: pd.Timestamp
    price: float
    stop: float
    target: float
    exit_timestamp: pd.Timestamp
    exit_price: float
    exit_reason: str
    pnl_gross: float
    pnl_net: float
    r_multiple: float
    quantity: int
    fees: float


@dataclass
class BacktestResult:
    """Closed trades, a timestamp-indexed equity curve and blocked entries."""

    trades: list[Trade]
    equity_curve: pd.Series
    blocked_entries: pd.DataFrame


@dataclass
class _Position:
    """Mutable ledger state for one open trade."""

    entry: Entry
    quantity: int
    entry_fill: float
    entry_fee: float
    notional: float

    @property
    def short(self) -> bool:
        return str(self.entry.direction).lower() == "short"

    @property
    def entry_side(self) -> str:
        """Buy to open long; sell to open short."""
        return "sell" if self.short else "buy"

    @property
    def exit_side(self) -> str:
        """Sell to close long; buy to cover short — both adverse."""
        return "buy" if self.short else "sell"

    def price_pnl(self, fill: float, entry_fill: float | None = None) -> float:
        """Direction-signed P&L from two prices, before fees.

        Defaults to the slipped entry fill for cash accounting; pass the raw
        ``Entry.price`` to compute gross P&L excluding entry slippage.
        """
        base = self.entry_fill if entry_fill is None else float(entry_fill)
        difference = float(fill) - base
        return -difference * self.quantity if self.short else difference * self.quantity

    def planned_risk(self) -> float:
        """Rupees risked at entry, from the raw entry/stop distance."""
        return abs(float(self.entry.price) - float(self.entry.stop)) * self.quantity


def _resolve_exit_spec(raw: Any) -> Mapping[str, Any]:
    """Accept an ``EXIT_SPECS`` preset name, a raw mapping, or ``None``."""
    if raw is None:
        return {}
    if isinstance(raw, str):
        return EXIT_SPECS[raw]
    if isinstance(raw, Mapping):
        return dict(raw)
    raise TypeError(f"config['exit_spec'] must be a preset name or mapping, got {raw!r}")


def _resolve_fill(
    event: Any, bars: pd.DataFrame, signal_ts: pd.Timestamp, signal_bar: pd.Series
) -> tuple[pd.Timestamp, float]:
    """Return the fill timestamp and raw price for one exit event.

    Deferred signals (time/EMA/VWAP) fill at the next bar's open. Exact-price
    events (stop/target/EOD) use their trigger price on the signal bar.
    """
    price = float(event.price)
    if event.reason in DEFERRED_REASONS or not np.isfinite(price):
        later = bars.index[bars.index > signal_ts]
        if len(later):
            next_ts = later[0]
            return next_ts, float(bars.loc[next_ts, "open"])
        close = float(signal_bar.get("close", np.nan))
        if np.isfinite(close):
            return signal_ts, close
        return signal_ts, price
    return event.timestamp, price


def run_backtest(
    entries: Sequence[Entry],
    sessions: Mapping[tuple[str, str], pd.DataFrame],
    cost_model: CostModel,
    config: Mapping[str, Any],
) -> BacktestResult:
    """Simulate precomputed entries against 1m sessions with a capital ledger.

    Config keys: ``capital``, ``risk_per_trade_pct``, ``daily_max_loss``,
    ``max_concurrent_positions`` and an optional ``exit_spec`` (preset name or
    raw mapping). An empty/absent exit spec disables rule-driven exits; the EOD
    square-off is always enforced. Capital carries across dates; the realised
    loss gate is evaluated per session date.
    """
    capital = float(config.get("capital", DEFAULTS["capital"]))
    risk_amount = (
        capital * float(config.get("risk_per_trade_pct", DEFAULTS["risk_per_trade_pct"])) / 100.0
    )
    daily_limit = float(config.get("daily_max_loss", DEFAULTS["daily_max_loss"]))
    max_positions = int(
        config.get("max_concurrent_positions", DEFAULTS["max_concurrent_positions"])
    )
    spec = _resolve_exit_spec(config.get("exit_spec"))

    by_date: dict[str, list[Entry]] = defaultdict(list)
    for entry in entries:
        by_date[str(entry.date)].append(entry)
    for date in by_date:
        by_date[date].sort(key=lambda item: (item.timestamp, item.signal_id))

    trades: list[Trade] = []
    blocked: list[dict[str, Any]] = []
    equity_by_ts: dict[pd.Timestamp, float] = {}
    cash = capital
    committed = 0.0
    realised_by_date: dict[str, float] = defaultdict(float)

    def block(entry: Entry, reason: str) -> None:
        blocked.append(
            {
                "signal_id": entry.signal_id,
                "symbol": entry.symbol,
                "date": entry.date,
                "timestamp": entry.timestamp,
                "reason": reason,
            }
        )

    def close_position(
        position: _Position, raw_exit: float, fill_ts: pd.Timestamp, reason: str
    ) -> None:
        nonlocal cash, committed
        exit_fill = slippage_price(cost_model, raw_exit, position.exit_side)
        exit_fee = trade_cost(cost_model, position.exit_side, exit_fill, position.quantity)
        price_pnl = position.price_pnl(exit_fill)
        pnl_gross = position.price_pnl(raw_exit, float(position.entry.price))
        pnl_net = price_pnl - position.entry_fee - exit_fee
        planned_risk = position.planned_risk()
        r_multiple = pnl_net / planned_risk if planned_risk > 0 else 0.0

        committed -= position.notional
        cash += price_pnl - exit_fee
        realised_by_date[position.entry.date] += pnl_net
        trades.append(
            Trade(
                signal_id=position.entry.signal_id,
                symbol=position.entry.symbol,
                date=position.entry.date,
                direction=position.entry.direction,
                rule=position.entry.rule,
                timestamp=position.entry.timestamp,
                price=float(position.entry.price),
                stop=float(position.entry.stop),
                target=float(position.entry.target),
                exit_timestamp=fill_ts,
                exit_price=float(raw_exit),
                exit_reason=reason,
                pnl_gross=float(pnl_gross),
                pnl_net=float(pnl_net),
                r_multiple=float(r_multiple),
                quantity=position.quantity,
                fees=float(position.entry_fee + exit_fee),
            )
        )

    for date in sorted(by_date):
        date_entries = by_date[date]
        symbols = sorted({entry.symbol for entry in date_entries})
        bars_by_symbol: dict[str, pd.DataFrame] = {}
        for symbol in symbols:
            frame = sessions.get((symbol, date))
            if frame is not None and not frame.empty:
                # Exit presets read atr14 / vwap / ema9 from the bar. The loader
                # supplies raw OHLCV, so enrich here (causally) or those variants
                # silently collapse to the inherited fixed stop.
                bars_by_symbol[symbol] = indicators.add_exit_indicators(frame).sort_index(
                    kind="stable"
                )

        entries_at: dict[pd.Timestamp, list[Entry]] = defaultdict(list)
        for entry in date_entries:
            entries_at[entry.timestamp].append(entry)

        timeline: set[pd.Timestamp] = set()
        for frame in bars_by_symbol.values():
            timeline.update(frame.index)
        timeline.update(entries_at)
        ordered_ts = sorted(timeline)

        open_positions: list[_Position] = []

        def process_exits(
            timestamp: pd.Timestamp,
            positions: list[_Position],
            bars: dict[str, pd.DataFrame],
        ) -> None:
            for position in list(positions):
                frame = bars.get(position.entry.symbol)
                if frame is None or timestamp not in frame.index:
                    continue
                bar = frame.loc[timestamp]
                event = evaluate_exit(position.entry, bar, spec)
                if event is None:
                    continue
                fill_ts, raw_price = _resolve_fill(event, frame, timestamp, bar)
                if not np.isfinite(raw_price):
                    continue
                close_position(position, raw_price, fill_ts, event.reason)
                positions.remove(position)

        for timestamp in ordered_ts:
            # Exits first: a stop/target/EOD on this bar releases capital and
            # the concurrency slot before entries scheduled on the same bar.
            process_exits(timestamp, open_positions, bars_by_symbol)

            for entry in entries_at.get(timestamp, []):
                if realised_by_date[date] <= -daily_limit:
                    block(entry, "daily_loss_limit")
                    continue
                if len(open_positions) >= max_positions:
                    block(entry, "max_positions")
                    continue
                frame = bars_by_symbol.get(entry.symbol)
                if frame is None:
                    block(entry, "no_data")
                    continue

                short = str(entry.direction).lower() == "short"
                entry_side = "sell" if short else "buy"
                fill = slippage_price(cost_model, float(entry.price), entry_side)
                risk_per_unit = abs(fill - float(entry.stop))
                if (
                    not np.isfinite(fill)
                    or fill <= 0
                    or not np.isfinite(risk_per_unit)
                    or risk_per_unit <= 0
                ):
                    block(entry, "capital")
                    continue

                available = cash - committed
                quantity = min(int(risk_amount / risk_per_unit), int(available / fill))
                quantity = max(quantity, 0)
                entry_fee = 0.0
                while quantity > 0:
                    entry_fee = trade_cost(cost_model, entry_side, fill, quantity)
                    if fill * quantity + entry_fee <= available:
                        break
                    quantity -= 1
                if quantity <= 0:
                    block(entry, "capital")
                    continue

                notional = fill * quantity
                cash -= entry_fee
                committed += notional
                open_positions.append(_Position(entry, quantity, fill, entry_fee, notional))

            # An entry fills at this bar's open, so its stop/target can be
            # touched within the same bar. Re-check after opening. Existing
            # positions were already checked and are deterministic on this bar.
            process_exits(timestamp, open_positions, bars_by_symbol)

            mark = cash
            for position in open_positions:
                frame = bars_by_symbol.get(position.entry.symbol)
                if frame is None or timestamp not in frame.index:
                    continue
                close = float(frame.loc[timestamp, "close"])
                if np.isfinite(close):
                    mark += position.price_pnl(close)
            equity_by_ts[timestamp] = mark

        # Mandatory square-off: never carry an open position past the session.
        for position in list(open_positions):
            frame = bars_by_symbol[position.entry.symbol]
            last_ts = frame.index[-1]
            raw_price = float(frame.iloc[-1]["close"])
            close_position(position, raw_price, last_ts, EOD_REASON)
            open_positions.remove(position)
            equity_by_ts[last_ts] = cash

    curve = pd.Series(dict(sorted(equity_by_ts.items())), dtype=float, name="equity")
    blocked_frame = pd.DataFrame(blocked, columns=BLOCK_COLUMNS)
    return BacktestResult(trades=trades, equity_curve=curve, blocked_entries=blocked_frame)
