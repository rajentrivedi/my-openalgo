# Robustness and sensitivity analysis

**Status: EXPLORATORY — diagnostics from OOS results**

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).

Both tables use OOS-only results. Fragility is one parameter level holding more than half of total positive profit contribution; the gate, not this table, decides validation.

## Parameter sensitivity

| params | total_trades | expectancy | profit_factor | max_drawdown_pct | dominance_share | fragile |
| --- | --- | --- | --- | --- | --- | --- |
| vwap_pullback :: fixed_3r | 100 | -139.6 | 0.4593 | 16.31 | n/a | no |
| vwap_pullback :: fixed_2_5r | 99 | -149.9 | 0.4249 | 17.16 | n/a | no |
| vwap_pullback :: fixed_1_5r | 103 | -154.3 | 0.3718 | 17.89 | n/a | no |
| vwap_pullback :: atr_stop | 100 | -147.4 | 0.4293 | 17.16 | n/a | no |
| orb_5 :: fixed_3r | 182 | -130.8 | 0.5238 | 24.5 | n/a | no |
| orb_5 :: fixed_2_5r | 188 | -142.4 | 0.4727 | 27.4 | n/a | no |
| orb_5 :: atr_stop | 186 | -141.9 | 0.4714 | 26.46 | n/a | no |
| orb_5 :: ema_exit | 186 | -141.9 | 0.4714 | 26.46 | n/a | no |
| ema_pullback_5m_9 :: fixed_2_5r | 194 | -166.3 | 0.3967 | 32.94 | n/a | no |
| ema_pullback_5m_9 :: fixed_3r | 187 | -154.1 | 0.4659 | 29.6 | n/a | no |
| ema_pullback_5m_9 :: atr_stop | 193 | -182.9 | 0.3436 | 35.74 | n/a | no |
| ema_pullback_5m_9 :: ema_exit | 193 | -182.9 | 0.3436 | 35.74 | n/a | no |
| ema_pullback_5m_10 :: fixed_2_5r | 183 | -183.3 | 0.3646 | 34.21 | n/a | no |
| ema_pullback_5m_10 :: fixed_3r | 171 | -171.7 | 0.4402 | 30.14 | n/a | no |
| ema_pullback_5m_10 :: atr_stop | 191 | -183 | 0.346 | 35.39 | n/a | no |
| ema_pullback_5m_10 :: ema_exit | 191 | -183 | 0.346 | 35.39 | n/a | no |
| momentum_continuation :: fixed_3r | 215 | -51.61 | 0.752 | 12.41 | n/a | no |
| momentum_continuation :: fixed_2_5r | 213 | -68.26 | 0.701 | 16.01 | n/a | no |
| momentum_continuation :: time_exit | 237 | -149 | 0.2923 | 35.32 | n/a | no |
| momentum_continuation :: fixed_1_5r | 209 | -105.1 | 0.5313 | 22.78 | n/a | no |
| failed_breakout_short :: fixed_3r | 96 | -157.4 | 0.2887 | 15.87 | n/a | no |
| failed_breakout_short :: fixed_2_5r | 98 | -154.4 | 0.2922 | 16.3 | n/a | no |
| failed_breakout_short :: atr_stop | 98 | -157.5 | 0.2898 | 16.34 | n/a | no |
| failed_breakout_short :: ema_exit | 98 | -157.5 | 0.2898 | 16.34 | n/a | no |

Fragile levels (dominance_share > 0.5 of positive profit contribution): none flagged.

## Cost / slippage stress

| multiplier | expectancy |
| --- | --- |
| 1 | -51.61 |
| 2 | -119.2 |
| 3 | -186.7 |
Gate-multiplier row (2x): expectancy -119.2; it must be strictly positive.

The stress test re-costs each recorded trade at fixed exposure (quantity and fees recomputed on scaled fills). It is an analytic re-cost, not a fresh backtest: position resizing and daily-loss gate changes from a full replay are out of scope.

Stage 1 MFE/MAE are true intraday excursions from the signal price; the per-stock ranking and window MFE/MAE are realised entry-to-exit excursions (a lower bound). They are not interchangeable.
