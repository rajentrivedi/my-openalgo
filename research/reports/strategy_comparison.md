# Strategy comparison

**Status: EXPLORATORY — candidate ranking, not a validated result**

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).

Rows are Stage 2 candidate results supplied by the caller. Ranking them by expectancy does not validate them; only the OOS gate in `conclusions.md` can do that.

## All candidates

| rule | strategy | params | direction | timeframe_minutes | total_trades | oos_trades | win_rate | expectancy | profit_factor | max_drawdown | status |
| --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- | --- |
| vwap_pullback :: fixed_3r | vwap_pullback | fixed_3r | long | 15 | 164 | 100 | 0.29 | -139.6 | 0.4593 | 16.31 | FAIL |
| vwap_pullback :: fixed_2_5r | vwap_pullback | fixed_2_5r | long | 15 | 164 | 99 | 0.2929 | -149.9 | 0.4249 | 17.16 | FAIL |
| vwap_pullback :: fixed_1_5r | vwap_pullback | fixed_1_5r | long | 15 | 171 | 103 | 0.3301 | -154.3 | 0.3718 | 17.89 | FAIL |
| vwap_pullback :: atr_stop | vwap_pullback | atr_stop | long | 15 | 171 | 100 | 0.31 | -147.4 | 0.4293 | 17.16 | FAIL |
| orb_5 :: fixed_3r | orb_5 | fixed_3r | long | 5 | 237 | 182 | 0.2802 | -130.8 | 0.5238 | 24.5 | FAIL |
| orb_5 :: fixed_2_5r | orb_5 | fixed_2_5r | long | 5 | 245 | 188 | 0.2926 | -142.4 | 0.4727 | 27.4 | FAIL |
| orb_5 :: atr_stop | orb_5 | atr_stop | long | 5 | 265 | 186 | 0.3441 | -141.9 | 0.4714 | 26.46 | FAIL |
| orb_5 :: ema_exit | orb_5 | ema_exit | long | 5 | 265 | 186 | 0.3441 | -141.9 | 0.4714 | 26.46 | FAIL |
| ema_pullback_5m_9 :: fixed_2_5r | ema_pullback_5m_9 | fixed_2_5r | long | 5 | 265 | 194 | 0.2784 | -166.3 | 0.3967 | 32.94 | FAIL |
| ema_pullback_5m_9 :: fixed_3r | ema_pullback_5m_9 | fixed_3r | long | 5 | 254 | 187 | 0.262 | -154.1 | 0.4659 | 29.6 | FAIL |
| ema_pullback_5m_9 :: atr_stop | ema_pullback_5m_9 | atr_stop | long | 5 | 263 | 193 | 0.3005 | -182.9 | 0.3436 | 35.74 | FAIL |
| ema_pullback_5m_9 :: ema_exit | ema_pullback_5m_9 | ema_exit | long | 5 | 263 | 193 | 0.3005 | -182.9 | 0.3436 | 35.74 | FAIL |
| ema_pullback_5m_10 :: fixed_2_5r | ema_pullback_5m_10 | fixed_2_5r | long | 5 | 260 | 183 | 0.2678 | -183.3 | 0.3646 | 34.21 | FAIL |
| ema_pullback_5m_10 :: fixed_3r | ema_pullback_5m_10 | fixed_3r | long | 5 | 250 | 171 | 0.2573 | -171.7 | 0.4402 | 30.14 | FAIL |
| ema_pullback_5m_10 :: atr_stop | ema_pullback_5m_10 | atr_stop | long | 5 | 264 | 191 | 0.3037 | -183 | 0.346 | 35.39 | FAIL |
| ema_pullback_5m_10 :: ema_exit | ema_pullback_5m_10 | ema_exit | long | 5 | 264 | 191 | 0.3037 | -183 | 0.346 | 35.39 | FAIL |
| momentum_continuation :: fixed_3r | momentum_continuation | fixed_3r | long | 15 | 255 | 215 | 0.3395 | -51.61 | 0.752 | 12.41 | FAIL |
| momentum_continuation :: fixed_2_5r | momentum_continuation | fixed_2_5r | long | 15 | 271 | 213 | 0.3427 | -68.26 | 0.701 | 16.01 | FAIL |
| momentum_continuation :: time_exit | momentum_continuation | time_exit | long | 15 | 372 | 237 | 0.2236 | -149 | 0.2923 | 35.32 | FAIL |
| momentum_continuation :: fixed_1_5r | momentum_continuation | fixed_1_5r | long | 15 | 298 | 209 | 0.4067 | -105.1 | 0.5313 | 22.78 | FAIL |
| failed_breakout_short :: fixed_3r | failed_breakout_short | fixed_3r | short | 15 | 153 | 96 | 0.2917 | -157.4 | 0.2887 | 15.87 | FAIL |
| failed_breakout_short :: fixed_2_5r | failed_breakout_short | fixed_2_5r | short | 15 | 152 | 98 | 0.2959 | -154.4 | 0.2922 | 16.3 | FAIL |
| failed_breakout_short :: atr_stop | failed_breakout_short | atr_stop | short | 15 | 153 | 98 | 0.2959 | -157.5 | 0.2898 | 16.34 | FAIL |
| failed_breakout_short :: ema_exit | failed_breakout_short | ema_exit | short | 15 | 153 | 98 | 0.2959 | -157.5 | 0.2898 | 16.34 | FAIL |

## Best-performing strategy candidates (exploratory)

1. `momentum_continuation :: fixed_3r` — expectancy -51.61, trades 255 (exploratory until the gate passes).
2. `momentum_continuation :: fixed_2_5r` — expectancy -68.26, trades 271 (exploratory until the gate passes).
3. `momentum_continuation :: fixed_1_5r` — expectancy -105.1, trades 298 (exploratory until the gate passes).
4. `orb_5 :: fixed_3r` — expectancy -130.8, trades 237 (exploratory until the gate passes).
5. `vwap_pullback :: fixed_3r` — expectancy -139.6, trades 164 (exploratory until the gate passes).

Stage 1 MFE/MAE are true intraday excursions from the signal price; the per-stock ranking and window MFE/MAE are realised entry-to-exit excursions (a lower bound). They are not interchangeable.
