# Frozen shortlist (research partition only)

**Status: EXPLORATORY — selection artifact, not a strategy result**

Selected from the first 60% of signal dates (config `splits`) and their bars only. Validation and OOS frames were not read by any selection function and cannot change this list. Family ranking used the pinned `fixed_2r` exit; exit levels were then ranked within each surviving family on research P&L.

- Research rows: 1405; unique signal dates: 258
- Scanner floors from research Stage 1 buckets (recorded, not applied): {'chg_pct_min': 2.0, 'rsi_min': 75.0}
- Candidate count: 24

The scanner floors above are a descriptive research finding (best scanner thresholds), not filters. No signal was removed or re-selected by them: the frozen candidates were ranked on all accepted research signals.

## Family ranking (research expectancy, net of costs)

| Rule | Expectancy | Selected |
| --- | --- | --- |
| `vwap_pullback` | -88.22 | yes |
| `orb_5` | -96.34 | yes |
| `ema_pullback_5m_9` | -96.43 | yes |
| `ema_pullback_5m_10` | -102.4 | yes |
| `momentum_continuation` | -104 | yes |
| `ema_pullback_5m_15` | -104.7 | no |
| `failed_breakout_short` | -107.6 | yes |
| `orb_30` | -110.4 | no |
| `reversal_below_vwap` | -118.1 | no |
| `orb_15` | -119.9 | no |
| `ema_pullback_5m_20` | -122.3 | no |
| `ema_pullback_15m_9` | -138.9 | no |
| `ema_pullback_15m_10` | -143.3 | no |
| `ema_pullback_15m_15` | -148.7 | no |
| `orb_60` | -152 | no |
| `ema_pullback_15m_20` | -152.3 | no |
| `failed_breakout_long` | -163.8 | no |
| `orb_45` | -165.9 | no |

## Frozen candidates

| Rule | Exit | Direction | Timeframe (min) | Research exit expectancy |
| --- | --- | --- | --- | --- |
| `vwap_pullback` | `fixed_3r` | long | 15 | -55.61 |
| `vwap_pullback` | `fixed_2_5r` | long | 15 | -68.97 |
| `vwap_pullback` | `fixed_1_5r` | long | 15 | -86.67 |
| `vwap_pullback` | `atr_stop` | long | 15 | -88.22 |
| `orb_5` | `fixed_3r` | long | 5 | -87.96 |
| `orb_5` | `fixed_2_5r` | long | 5 | -94.79 |
| `orb_5` | `atr_stop` | long | 5 | -96.34 |
| `orb_5` | `ema_exit` | long | 5 | -96.34 |
| `ema_pullback_5m_9` | `fixed_2_5r` | long | 5 | -89.4 |
| `ema_pullback_5m_9` | `fixed_3r` | long | 5 | -96.43 |
| `ema_pullback_5m_9` | `atr_stop` | long | 5 | -96.43 |
| `ema_pullback_5m_9` | `ema_exit` | long | 5 | -96.43 |
| `ema_pullback_5m_10` | `fixed_2_5r` | long | 5 | -92.45 |
| `ema_pullback_5m_10` | `fixed_3r` | long | 5 | -100.6 |
| `ema_pullback_5m_10` | `atr_stop` | long | 5 | -102.4 |
| `ema_pullback_5m_10` | `ema_exit` | long | 5 | -102.4 |
| `momentum_continuation` | `fixed_3r` | long | 15 | -86.59 |
| `momentum_continuation` | `fixed_2_5r` | long | 15 | -94.5 |
| `momentum_continuation` | `time_exit` | long | 15 | -97.7 |
| `momentum_continuation` | `fixed_1_5r` | long | 15 | -99.98 |
| `failed_breakout_short` | `fixed_3r` | short | 15 | -94.64 |
| `failed_breakout_short` | `fixed_2_5r` | short | 15 | -105.5 |
| `failed_breakout_short` | `atr_stop` | short | 15 | -107.6 |
| `failed_breakout_short` | `ema_exit` | short | 15 | -107.6 |
