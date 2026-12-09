# Turbo SMC Version 2 - implementation plan

## Inspection summary
- **Backend**: FastAPI (`backend/api/app.py`) over `TradingService`
  (`backend/services/trading.py`), deterministic `SymbolEngine`
  (`backend/strategy/engine.py`), SQLite (`backend/core/db.py`), MT5/sim brokers,
  `Backtester` (`backend/backtesting/engine.py`), Telegram notifier.
- **Frontend**: zero-build single page (`frontend/index.html`, `app.js`,
  `styles.css`) with tab panels and a custom canvas chart.
- **Database**: one `signals` table (payload JSON + execution columns), `audit`,
  `kv` settings, `backtests`; migrations are additive `ALTER TABLE`.
- **MT5 discovery**: `MT5Broker.symbols()` + regex filtering in
  `TradingService._refresh_symbols`.
- **Strategy**: 1H trend / 15M order blocks / 5M confirmation (unchanged).
- **Risk**: `RiskParams`, `validate_levels`, `size_position`, `exposure`.
- **Chart**: custom canvas with pan/zoom/pinch/crosshair.

## Stages
1. **Regression baseline** - lock V1 signals in a fixture
   (`tests/fixtures/v1_signals.json`), fix partial-bucket bug (completed candles only).
2. **Analytics core** - `backend/analytics/` metrics, recommendations, loss
   classification, diagnostics, exports.
3. **Instrument selection** - `symbols_configured` semantics, selection API,
   Instruments page with per-instrument stats and checkboxes.
4. **Diagnostics** - additive `opened_at` migration, richer proposal/backtest
   records (actual values only, no reconstruction).
5. **Analytics dashboard** - instrument/direction/regime/setup-quality/equity/
   drawdown/time breakdowns.
6. **Loss analysis page** - deterministic categories with confirmed vs possible.
7. **Trade explorer** - list, detail and scrollable per-trade chart.
8. **Backtest upgrades** - costs, per-instrument/direction, loss classes,
   curves, CSV/JSON export, comparison, OOS and walk-forward.
9. **Tests** - unit + integration + MTF regression + browser smoke.

## Constraints
- No strategy, entry/exit or risk-rule changes.
- No automatic parameter optimization.
- Manual approval, kill switch, demo mode preserved.
