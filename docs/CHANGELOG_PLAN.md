# Improvement plan (inspection result)

## 1. Files that need modification
- `backend/config.py` — new tunables: `swing_k_m15`, `reject_min_penetration`,
  `atr_vol_filter_enabled`, `atr_sl_buffer_enabled`.
- `backend/strategy/engine.py` — M5 base stream resampled to M15 (order blocks)
  and H1 (trend); 50% penetration; M15 close-based invalidation; swing TP.
- `backend/strategy/patterns.py` — penetration rule + volatility gate helper.
- `backend/broker/sim.py` — M5 base series, resampling to M15/H1/H4.
- `backend/services/trading.py` — M5 data feed, timestamps, chart overlays.
- `backend/backtesting/engine.py` — M5 bar duration.
- `frontend/index.html`, `frontend/app.js`, `frontend/styles.css` — chart
  pan/zoom/pinch/crosshair/reset/latest, timeframe buttons, labels.
- `tests/*` + new `tests/test_strategy_mtf.py`, `tests/test_atr_options.py`,
  `tests/test_telegram_callbacks.py`.

## 2. Reusable existing functions
- `SwingTracker` / `MarketStructure` (non-repainting swings + BOS).
- `OBDetection.find_ob_bar` / `build` (M15 order blocks).
- `is_rejection` / `is_engulfing` / `volatility_regime`.
- `size_position` (already uses |entry-stop|).
- `Backtester` (event-driven, next-bar fill, SL-before-TP).
- `ConfigStore` persistence + `TUNABLE_FIELDS` dashboard editing.

## 3. New functions needed
- `_TimeframeAggregator` (M5 → M15/H1 closed candles).
- `select_swing_target` (most recent confirmed swing on the correct side).
- `volatility_allowed` (ATR filter toggle).
- Engine M15 management (invalidation/mitigation) and M5 interaction.
- Chart viewport helpers (pan/zoom/pinch/crosshair/load-older).

## 4. Potential conflicts
- Old H4-based tests and chart overlays (`h4_swings`).
- `RawSignal` timestamps assumed 1H (`-3600` in trading.py).
- Sim broker generated H1; now M5 (clock speed preserved by generating 12 M5
  bars per configured simulated hour).
- Entry paths are independent (rejection or engulfing); no engulfing window, and order blocks have no bar-count expiry.
- Existing pattern tests must still satisfy the 50% penetration rule.

## 5. Tests per change
- MTF bullish/bearish setup, 50% penetration, rejection-without-engulfing,
  engulfing-without-rejection, invalidation (close vs wick), no repaint.
- ATR filter on/off, SL buffer on/off, penetration threshold.
- Swing TP selection (correct side, min RR).
- Multi-instrument isolation, Telegram approve/reject, position sizing.
