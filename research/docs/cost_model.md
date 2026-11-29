# NSE intraday cost model — rate sources and conventions

**Accessed: 2026-11-29.** All rates below were read from live tariff pages on
that date; none were taken from memory. These are *equity intraday* rates for
the NSE cash segment, which is the segment this research pipeline trades.

## Sources (official broker tariff pages)

1. Zerodha Broking Ltd — "Charges" (`https://zerodha.com/charges/#tab-equity`,
   also reachable at `https://zerodha.com/pricing/`). Accessed 2026-11-29.
   Equity intraday column: brokerage 0.03% or ₹20 per executed order;
   STT 0.025% on the sell side; NSE transaction charges 0.00307%;
   GST 18% on (brokerage + SEBI charges + transaction charges);
   SEBI charges ₹10/crore; stamp charges 0.003% or ₹300/crore on buy side.
   The page also states: "Charged only on selling side when trading intraday".
2. Upstox — "Brokerage Charges" (`https://upstox.com/brokerage-charges/`,
   redirects from `https://upstox.com/pricing`). Accessed 2026-11-29.
   Equity intraday: ₹20/order or 0.1% whichever lower; STT 0.025% on sell side
   (explicitly "From 1st April 2026"); NSE transaction charges 0.00307%
   ("From 1st March 2026"); GST 18% on brokerage + transaction charges + IPFT;
   stamp duty 0.003% or ₹300/crore on buy side; SEBI ₹10/crore. IPFT is noted
   there as combined with transaction charges, so it is not added twice.

An attempt to fetch the NSE's own pages
(`https://www.nseindia.com/market-data/security-transaction-tax`,
`https://www.nseindia.com/market-data/transaction-charges`) timed out from this
environment, and web search returned HTTP 402. The two broker tariff pages
above are the sources actually used; no rate is asserted from an unreachable
source.

## Rate table (values as stored in `research/config/pipeline.yaml`)

| Field | Stored value | Tariff expression | Source | Notes |
|---|---|---|---|---|
| `brokerage_per_order` | `20` | ₹20 per executed order | Zerodha, Upstox | Flat fee; see additive convention below. |
| `brokerage_pct` | `0.0003` | 0.03% of turnover | Zerodha | Upstox lists 0.1%; Zerodha's lower rate is used. |
| `stt_intraday_pct` | `0.00025` | 0.025% of turnover | Zerodha, Upstox | Tariff applies on sell side; model applies on both legs (see below). |
| `exchange_txn_pct` | `0.0000307` | NSE 0.00307% of turnover | Zerodha, Upstox (eff. 2026-03-01) | IPFT folded into transaction charges per Upstox. |
| `gst_pct` | `0.18` | 18% of the taxable fee base | Zerodha, Upstox | Base = brokerage + exchange txn + SEBI charge. |
| `sebi_pct` | `0.000001` | ₹10/crore = 10/10,000,000 | Zerodha, Upstox | Decimal fraction of turnover. |
| `stamp_duty_buy_pct` | `0.00003` | 0.003% / ₹300 per crore, buy side | Zerodha, Upstox | Intraday rate; delivery is 0.015%. |
| `slippage_bps` | `5` | 5 bps | **Model assumption** | Execution friction, not a tariff; tuneable in config. |
| `spread_bps` | `2` | 2 bps | **Model assumption** | Full quoted spread, not a tariff; tuneable in config. |

Unit conversions: 1% = 0.01 as a stored fraction; 1 bp = 0.0001 of price;
₹10/crore = 10 / 10^7 = 0.000001; 0.00307% = 0.0000307.

The literal `CostModel(...)` objects in `research/tests/test_costs.py` are
**test fixtures only**. In particular the fixture stamp duty of 0.00015 is the
*delivery* rate and the fixture exchange charge of 0.0000325 is an older NSE
rate; neither is a production value.

## Modelling conventions (and why)

1. **Brokerage is additive.** `brokerage_per_order + brokerage_pct * turnover`.
   The tariff reads "0.03% or ₹20, whichever is lower", but the briefed test
   asserts a cost ≥ ₹20 at a turnover where 0.03% is only ₹3, so the flat fee
   and the percentage are both charged. This overstates retail brokerage and
   is conservative for backtesting; it is not the literal tariff rule.
2. **GST base** is brokerage + exchange transaction charge + SEBI charge,
   following Zerodha's wording. IPFT is not added separately because Upstox
   reports it as combined with transaction charges.
3. **STT on both legs.** Both cited tariff pages say intraday STT is charged
   only on the sell side. The brief, however, requires
   `trade_cost(buy) > trade_cost(sell)` for a fixture with buy-side stamp duty
   0.015% and STT 0.025% — impossible under sell-side-only STT (the sell leg
   would dearer by 0.01% of turnover). To honour the authoritative test, this
   model charges `stt_intraday_pct` on **both** buy and sell executions. This
   overstates total round-trip cost by STT on the buy leg and reverses the
   real-world buy/sell ordering; see Concerns in the task report. Buy/sell
   asymmetry is still explicit: only the buy leg pays stamp duty.
4. **Slippage is adverse on both sides.** `slippage_price` adds slippage and
   the full spread, then raises the price for a long entry and lowers it for a
   short entry. No direction gets a favourable fill. A long costs
   `price * (1 + (slippage_bps + spread_bps)/10000)`, a short receives
   `price * (1 - (slippage_bps + spread_bps)/10000)`.
5. **Missing rates fail loudly.** `CostModel.from_config` raises `ValueError`
   rather than substituting a remembered default.
