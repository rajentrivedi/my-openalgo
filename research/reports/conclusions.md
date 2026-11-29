# Final research conclusions

**Status: EXPLORATORY — no validated strategy found**

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).

Every figure below is either an OOS result that cleared the five acceptance conditions or is explicitly labelled exploratory.

## Out-of-sample validation results

| Candidate | Gate | Failed conditions |
| --- | --- | --- |
| vwap_pullback :: fixed_3r | FAIL | OOS profit factor 0.45925930151376443 < 1.3 required; OOS max drawdown 16.3086829752626% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-231.69503524308902); doubled slippage (2x) expectancy -216.1348272715917 is not positive |
| vwap_pullback :: fixed_2_5r | FAIL | OOS profit factor 0.42487331924277905 < 1.3 required; OOS max drawdown 17.164148594994597% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-238.34456605039068); doubled slippage (2x) expectancy -227.23140471513975 is not positive |
| vwap_pullback :: fixed_1_5r | FAIL | OOS profit factor 0.3718247257367417 < 1.3 required; OOS max drawdown 17.89130334182272% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-229.1723914734892); doubled slippage (2x) expectancy -230.69870435958876 is not positive |
| vwap_pullback :: eod_exit | FAIL | OOS profit factor 0.42925212874884106 < 1.3 required; OOS max drawdown 17.155908480569686% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-232.87361838506843); doubled slippage (2x) expectancy -224.7566349233115 is not positive |
| orb_5 :: fixed_3r | FAIL | OOS profit factor 0.5238284704407716 < 1.3 required; OOS max drawdown 24.4967911004903% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-207.90601913564214); doubled slippage (2x) expectancy -205.35058419240386 is not positive |
| orb_5 :: fixed_2_5r | FAIL | OOS profit factor 0.472731857979128 < 1.3 required; OOS max drawdown 27.39902370064386% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-211.41294228996873); doubled slippage (2x) expectancy -216.26701108432238 is not positive |
| orb_5 :: vwap_stop | FAIL | OOS profit factor 0.4772864801216132 < 1.3 required; OOS max drawdown 25.912198832903726% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-185.44409408744087); doubled slippage (2x) expectancy -203.28288006105265 is not positive |
| orb_5 :: eod_exit | FAIL | OOS profit factor 0.471356383660739 < 1.3 required; OOS max drawdown 26.456726660085224% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-208.02434585634472); doubled slippage (2x) expectancy -219.33835806374876 is not positive |
| ema_pullback_5m_9 :: fixed_2_5r | FAIL | OOS profit factor 0.3966640020560152 < 1.3 required; OOS max drawdown 32.94017635925076% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-227.77994875781894); doubled slippage (2x) expectancy -248.8673860379389 is not positive |
| ema_pullback_5m_9 :: fixed_3r | FAIL | OOS profit factor 0.46585408410759693 < 1.3 required; OOS max drawdown 29.597137332250696% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-225.57831206846598); doubled slippage (2x) expectancy -240.71127553486892 is not positive |
| ema_pullback_5m_9 :: eod_exit | FAIL | OOS profit factor 0.34361759923292334 < 1.3 required; OOS max drawdown 35.73662994084584% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-238.90847681342422); doubled slippage (2x) expectancy -268.2084992670215 is not positive |
| ema_pullback_5m_9 :: fixed_2r | FAIL | OOS profit factor 0.34361759923292334 < 1.3 required; OOS max drawdown 35.73662994084584% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-238.90847681342422); doubled slippage (2x) expectancy -268.2084992670215 is not positive |
| ema_pullback_5m_10 :: fixed_2_5r | FAIL | OOS profit factor 0.3645843724053816 < 1.3 required; OOS max drawdown 34.209039768685464% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-246.25466072014586); doubled slippage (2x) expectancy -267.05976826719854 is not positive |
| ema_pullback_5m_10 :: fixed_3r | FAIL | OOS profit factor 0.44022594884673344 < 1.3 required; OOS max drawdown 30.138508371564495% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-246.838099562301); doubled slippage (2x) expectancy -261.7850373848703 is not positive |
| ema_pullback_5m_10 :: eod_exit | FAIL | OOS profit factor 0.346047754147599 < 1.3 required; OOS max drawdown 35.39302069403787% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-239.95994611844924); doubled slippage (2x) expectancy -267.1958588468909 is not positive |
| ema_pullback_5m_10 :: fixed_2r | FAIL | OOS profit factor 0.346047754147599 < 1.3 required; OOS max drawdown 35.39302069403787% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-239.95994611844924); doubled slippage (2x) expectancy -267.1958588468909 is not positive |
| momentum_continuation :: fixed_3r | FAIL | OOS profit factor 0.752026286373432 < 1.3 required; OOS max drawdown 12.405099954429378% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-119.63520013967491); doubled slippage (2x) expectancy -119.15680866241019 is not positive |
| momentum_continuation :: fixed_2_5r | FAIL | OOS profit factor 0.7010123780107139 < 1.3 required; OOS max drawdown 16.014637647559297% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-135.3343366479525); doubled slippage (2x) expectancy -141.88324076811352 is not positive |
| momentum_continuation :: time_exit | FAIL | OOS profit factor 0.2923073940717946 < 1.3 required; OOS max drawdown 35.32002395830082% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-189.43188342730022); doubled slippage (2x) expectancy -230.28809499367637 is not positive |
| momentum_continuation :: ema_exit | FAIL | OOS profit factor 0.15815831995543633 < 1.3 required; OOS max drawdown 36.87473449323279% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-173.09935500436703); doubled slippage (2x) expectancy -234.34191496918325 is not positive |
| failed_breakout_short :: fixed_3r | FAIL | OOS profit factor 0.2886603354307295 < 1.3 required; OOS max drawdown 15.865843263280127% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-228.91320971423016); doubled slippage (2x) expectancy -226.12386036790994 is not positive |
| failed_breakout_short :: fixed_2_5r | FAIL | OOS profit factor 0.2921521378736725 < 1.3 required; OOS max drawdown 16.297395954055556% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-223.80286866082133); doubled slippage (2x) expectancy -222.9264873979629 is not positive |
| failed_breakout_short :: eod_exit | FAIL | OOS profit factor 0.2897690912348439 < 1.3 required; OOS max drawdown 16.339194274181473% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-226.00818157068724); doubled slippage (2x) expectancy -227.62269556506934 is not positive |
| failed_breakout_short :: fixed_2r | FAIL | OOS profit factor 0.2897690912348439 < 1.3 required; OOS max drawdown 16.339194274181473% > 10.0% allowed; 95% CI on expectancy includes zero (ci_low=-226.00818157068727); doubled slippage (2x) expectancy -227.62269556506934 is not positive |

### OOS metrics (net of costs)

| Metric | Value |
| --- | --- |
| oos_trades | 100 |
| win_rate | 0.29 |
| expectancy | -139.6 |
| profit_factor | 0.4593 |
| max_drawdown_pct | 16.31 |

95% CI on OOS expectancy: lower -231.7, upper -47.52. The lower bound must be strictly above zero for the gate to pass; if it is missing the gate must fail.

## Best scanner thresholds (Stage 1, exploratory)

- Best price-change threshold (supplied evidence): `2`.
- Best relative-volume bucket: `<1.5` (avg forward return 0.6593%, 56 events; exploratory, not expectancy).
- Best RSI threshold (supplied evidence): `75`.

Stage 1 `entry_hour` is degenerate: every scanner signal is sampled at the 09:29 15-minute bar close, so bucketing by it cannot identify a trading time window. The best trading time window is derived only from Stage 2 actual entry timestamps, not from Stage 1 buckets.

## Best intraday timeframe

- Best intraday timeframe: `15` (Stage 2 evidence).

## Best trading time window (Stage 2 actual entry timestamps)

Stage 1 `entry_hour` is degenerate: every scanner signal is sampled at the 09:29 15-minute bar close, so bucketing by it cannot identify a trading time window. The best trading time window is derived only from Stage 2 actual entry timestamps, not from Stage 1 buckets.

| window | trades | win_rate | expectancy | profit_factor | mfe | mae |
| --- | --- | --- | --- | --- | --- | --- |
| 09:15–09:30 | 0 | n/a | n/a | n/a | n/a | n/a |
| 09:30–10:00 | 2 | 0 | -612.8 | 0 | 0 | 0.5 |
| 10:00–10:30 | 7 | 0 | -637.7 | 0 | 0 | 0.5 |
| 10:30–11:30 | 15 | 0.4 | -58.65 | 0.826 | 0.4499 | 0.3 |
| 11:30–13:30 | 38 | 0.3421 | -90.95 | 0.585 | 0.3403 | 0.2624 |
| 13:30–14:30 | 22 | 0.2727 | -67.75 | 0.5824 | 0.3657 | 0.2315 |
| 14:30–15:15 | 16 | 0.25 | -152.8 | 0.2299 | 0.2208 | 0.2911 |
**Best trading time window: 10:30–11:30** — 15 trades, expectancy -58.65, win rate 0.4. Chosen from Stage 2 entry timestamps and net P&L, not Stage 1 `entry_hour` buckets.

The 09:15–09:30 window is impossible by construction: the 09:29 signal precedes it and the earliest entry is 09:30.
Stage 1 MFE/MAE are true intraday excursions from the signal price; the per-stock ranking and window MFE/MAE are realised entry-to-exit excursions (a lower bound). They are not interchangeable.

## Monthly performance analysis

| month | trades | pnl_net |
| --- | --- | --- |
| 2026-07 | 20 | -1237 |
| 2026-08 | 21 | -6722 |
| 2026-09 | 11 | -1349 |
| 2026-10 | 18 | -1167 |
| 2026-11 | 30 | -3485 |

See `monthly_returns.png` for the monthly chart and `equity_and_drawdown.png` for equity and drawdown (deliverables 10-12).

## Why it worked / under which conditions it failed

No strategy is recommended. Exploratory leaders are not evidence of future profitability, and no validated strategy exists under the pinned gate.
## Risks and limitations

- The scanner CSV is restricted to chg_pct 2.0-2.999%, so the 1%, 1.5% and 4% price-change thresholds in prompt section 5 cannot be tested from it.
- 478 of 2,530 signal sessions in the source DuckDB have fewer than the expected 375 one-minute bars (minimum 327). Short sessions are retained and never padded or excluded; a stop or target can fire only on a bar that exists, and every open position is squared off at the last available bar's close. The short-session count (478) must be reported with any result; there is no excluded-session count.
- prev_volume provenance is unverified: it may be the prior session's 09:29 cumulative volume or that session's full-day total. The audit computes both candidates and their ratios; extreme vol_ratio values are flagged, never dropped or winsorised.
- Cost rates were sourced from public broker tariff pages accessed 2026-11-29 and may change; slippage_bps/spread_bps are model assumptions, not observed execution prices, and the stress test holds quantity fixed so it cannot reproduce position resizing or daily-loss gate effects.
- Shorts assume borrow is available and no price-band filter is applied; neither assumption is verified. Corporate-action and price-adjustment status of the DuckDB bars is also unverified (the jump scan is indicative).
- The 09:29 signal makes a 09:15-09:30 entry impossible, and Stage 1 entry_hour buckets are degenerate; entry-time evidence is Stage 2 only.
- Stage 1 figures are exploratory event counts, not costs or expectancy; no result is a live performance claim and no trading is executed.
- CI is a 95% Student-t interval on OOS net P&L (ci_low=-231.7).
- Gate multiplier 2x expectancy -216.1; short borrow and price-band filters are unverified assumptions.
- Scanner floors listed above are recorded, not applied: descriptive research findings only. The frozen shortlist used all accepted signals.

## Final conclusions

no validated strategy found. The exploratory screen and any candidate comparison are research artifacts only.
