# Exact entry and exit rules

**Status: EXPLORATORY — rule specification, not a performance claim**

Labelling: `EXPLORATORY` means an observation from the research pass, not expectancy or a future-performance claim; `VALIDATED` requires every OOS acceptance condition to pass (see `conclusions.md`).

These are the deterministic presets from Tasks 7-8. Entries fire at the next available bar open after the trigger bar; stops win when a bar touches both stop and target; no overnight position is kept.

## Entry presets

| Rule | Fields |
| --- | --- |
| ema_pullback_15m_10 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_15m_10, timeframe_minutes=15, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_15m_15 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_15m_15, timeframe_minutes=15, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_15m_20 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_15m_20, timeframe_minutes=15, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_15m_9 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_15m_9, timeframe_minutes=15, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_5m_10 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_5m_10, timeframe_minutes=5, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_5m_15 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_5m_15, timeframe_minutes=5, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_5m_20 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_5m_20, timeframe_minutes=5, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| ema_pullback_5m_9 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=ema_pullback_5m_9, timeframe_minutes=5, trigger=ema_pullback, volume_multiple=1, vwap_required=yes |
| failed_breakout_long | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=failed_breakout_long, timeframe_minutes=15, trigger=failed_breakout, volume_multiple=1, vwap_required=no |
| failed_breakout_short | direction=short, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=failed_breakout_short, timeframe_minutes=15, trigger=failed_breakout, volume_multiple=1, vwap_required=no |
| momentum_continuation | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=momentum_continuation, timeframe_minutes=15, trigger=momentum_continuation, volume_multiple=1, vwap_required=yes |
| orb_15 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=orb_15, timeframe_minutes=15, trigger=orb_breakout, volume_multiple=1, vwap_required=no |
| orb_30 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=orb_30, timeframe_minutes=30, trigger=orb_breakout, volume_multiple=1, vwap_required=no |
| orb_45 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=orb_45, timeframe_minutes=45, trigger=orb_breakout, volume_multiple=1, vwap_required=no |
| orb_5 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=orb_5, timeframe_minutes=5, trigger=orb_breakout, volume_multiple=1, vwap_required=no |
| orb_60 | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=orb_60, timeframe_minutes=60, trigger=orb_breakout, volume_multiple=1, vwap_required=no |
| reversal_below_vwap | direction=short, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=reversal_below_vwap, timeframe_minutes=15, trigger=vwap_reclaim, volume_multiple=1, vwap_required=yes |
| vwap_pullback | direction=long, latest_entry_time=15:00, max_distance_from_breakout_pct=n/a, max_distance_from_vwap_pct=n/a, name=vwap_pullback, timeframe_minutes=15, trigger=vwap_reclaim, volume_multiple=1, vwap_required=yes |

## Exit variants

| Variant | Fields |
| --- | --- |
| atr_stop | atr_mult=1, atr_period=14, target_r=2 |
| ema_exit | ema_exit_period=9, target_r=2 |
| eod_exit | eod_exit=yes, target_r=2 |
| fixed_1_5r | target_r=1.5 |
| fixed_1r | target_r=1 |
| fixed_2_5r | target_r=2.5 |
| fixed_2r | target_r=2 |
| fixed_3r | target_r=3 |
| orb_opposite_stop | stop_pct=0, target_r=2 |
| previous_candle_stop | stop_pct=0, target_r=2 |
| time_exit | target_r=2, time_exit=30 |
| trailing_stop | target_r=2, trailing_r=1 |
| vwap_stop | target_r=2, vwap_loss_exit=yes |

Time / EMA / VWAP exits decide on the signal bar and fill at the next bar's open; stop, target and EOD fills use their stated prices.

## Variants NOT evaluated (no reference level)

The following presets are specified above but were **not tested**: `orb_opposite_stop`, `previous_candle_stop`. The engine has no opening-range or previous-candle reference level on the entry, so these variants would reduce to `fixed_2r`; they are excluded from shortlist ranking and no result is claimed for them.

Stage 1 `entry_hour` is degenerate: every scanner signal is sampled at the 09:29 15-minute bar close, so bucketing by it cannot identify a trading time window. The best trading time window is derived only from Stage 2 actual entry timestamps, not from Stage 1 buckets.
