# Chris Turbo Trading Bot

Deterministic Smart Money Concepts (SMC) trading assistant for **Deriv Volatility
Indices** on **MetaTrader 5**. The bot scans multi-timeframe structure, proposes
trades, and waits for **manual approval** on the web dashboard or Telegram. No
model, LLM, or randomness participates in the decision path.

> **Demo first.** The default configuration runs a deterministic simulated
> broker (`BROKER=sim`). Live execution requires an explicit two-key opt-in
> (`TRADING_MODE=live` **and** `LIVE_TRADING_ENABLED=true`) plus manual approval.

---

## What it does

1. **1H trend** — confirmed swing structure (HH/HL vs LH/LL) plus
   close-based Break of Structure (BOS) with an ATR buffer.
2. **15M order blocks** — only created when a 15M BOS is accompanied by real
   **displacement** (body and leg measured in ATR). The order block is the last
   opposite candle before the displacement leg. A completed 15M candle closing
   beyond the zone invalidates it (a wick alone does not).
3. **5M retracement + confirmation** — price must trade back into the 15M order
   block, print a **rejection candle** whose wick penetrates at least 50% of the
   zone height (wick + close location filters), then an **engulfing candle**
   within a configurable window. The signal is emitted only after the engulfing
   candle closes.
4. **Risk** — ATR-based stop (optional), volatility regime filter (optional),
   instrument-aware position sizing from `tick_size` / `tick_value_loss`,
   aggregate risk cap, concurrent-trade cap, per-symbol cap, spread cap.
5. **Take profit** — the most recent confirmed 1H swing on the correct side of
   entry, provided it clears the minimum R:R.
6. **Manual approval** — a proposal is single-use and revalidated (price drift,
   spread, R:R, bias, risk capacity) immediately before the order is sent.
7. **Audit trail** — every setup, skip, approval, rejection, execution, close and
   config change is persisted to SQLite.
8. **Backtesting** — the same `SymbolEngine` replays history bar-by-bar with
   next-bar fills, spread, and conservative SL-before-TP assumptions.

---

## Quick start (simulated demo)

```powershell
# 1. Create the virtual environment
python -m venv .venv

# 2. Install dependencies
.\.venv\Scripts\python.exe -m pip install -r requirements.txt

# 3. Copy configuration (defaults are safe: sim demo, loopback only)
Copy-Item .env.example .env

# 4. Run
.\.venv\Scripts\python.exe run.py
```

Open <http://127.0.0.1:8000>.

The simulator discovers the 16 Volatility index variants (including `(1s)`),
generates closed M5 candles at a configurable cadence, resamples them to
15M/1H/4H, and fills orders with spread. It is deterministic for a given
`SIM_SEED`.

### Why the simulated date is ahead of today

The simulator deliberately runs fast so you can see setups without waiting
hours: **one simulated H1 candle per `SIM_BAR_SECONDS`** (12 M5 candles).
At the default 3s that is a **1200× clock**, so simulated dates advance roughly
one week for every nine minutes of real time. The dashboard shows `SIM 1200×`
next to the clock. The `5M`/`15M`/`1H` labels on the chart describe bar size,
not how often a bar is produced.

Because a full hourly candle can print every few seconds, an accelerated price
can cross the approval drift guard (`MAX_PRICE_DRIFT_ATR`, default `0.15 × ATR`)
before you click **Approve**. With `SIM_PAUSE_ON_PENDING=true` (default) the
simulated clock freezes while any proposal is waiting, so the approval flow is
usable. Set `SIM_BAR_SECONDS` higher (e.g. `60` = 60× clock) for a calmer demo,
or use MT5 for real-time candles.

### Real-time data

Only the MT5 adapter consumes real market data. Set `BROKER=mt5` with a running,
logged-in Deriv MT5 terminal (demo account recommended) and the app reads live
ticks and closed M5/15M/1H candles from the broker. The simulator never contacts
Deriv and should not be used to judge real-time signal frequency.

### Run the tests

```powershell
.\.venv\Scripts\python.exe -m pytest -q
```

The suite covers ATR warm-up, swing confirmation timing, displacement/BOS order
blocks, rejection and engulfing definitions, 50% zone penetration, order-block
invalidation (close vs wick), ATR filter and stop-buffer toggles, swing-based
take profit, multi-instrument isolation, Telegram approval/rejection callbacks,
position sizing and min-lot rejection, atomic single-use approval, exposure
limits, expiry, no-look-ahead (prefix vs full engine), and backtest determinism.

---

## Connecting MetaTrader 5

MT5 is Windows-only. Install the Deriv MT5 terminal, log into a **demo**
account, and keep the terminal running. Then:

```ini
BROKER=mt5
TRADING_MODE=demo
LIVE_TRADING_ENABLED=false

# Leave empty to attach to the already logged-in terminal, or provide:
MT5_LOGIN=12345678
MT5_PASSWORD=your-demo-password
MT5_SERVER=Deriv-Demo
MT5_TERMINAL_PATH=C:\Program Files\MetaTrader 5\terminal64.exe
```

Order of operations:

1. `BROKER=mt5`, `TRADING_MODE=demo` — verify symbol discovery, quotes, sizing,
   and the approval flow on a demo account.
2. Only after that, and only if you accept the risk:
   `TRADING_MODE=live` **and** `LIVE_TRADING_ENABLED=true`.

> Validated against a running Deriv-Demo terminal (build 6380): 26 Volatility
> indices discovered, Market Watch subscription handled automatically, and live
> M5/M15/H1 rates + ticks read successfully. `MT5_TERMINAL_PATH` may be left
> blank to attach to an already-running, logged-in terminal.

> The first MT5 start is slower than the simulator because it warms up 6,000 M5
> bars per symbol (about 10 seconds for 26 indices once MT5 has cached history).

---

## Configuration

All values live in `.env` (see `.env.example`) and can be overridden from the
dashboard **Risk Settings** tab. Runtime overrides are validated, versioned with
a `config_hash`, persisted in SQLite, and audited.

Key defaults:

| Area | Default |
| --- | --- |
| Trend timeframe | `1H` |
| Order-block timeframe | `15M` |
| Entry timeframe | `5M` |
| Swing confirmation | `k = 2` bars (1H and 15M) |
| BOS buffer | `0.10 × ATR` |
| Displacement | body `≥ 0.8 × ATR`, leg `≥ 1.5 × ATR` |
| Order block | last opposite candle, full range, 50-bar (15M) expiry |
| Rejection | wick `≥ 50%`, close location `≥ 50%`, `≥ 50%` zone penetration, with-trend body |
| Engulfing | larger body within 2 (5M) bars, body-engulfs-body |
| Stop loss | order block edge ± `0.25 × ATR` (ATR buffer) or `0.25 × ATR` minimum safety buffer |
| Take profit | most recent confirmed 1H swing on the correct side |
| Minimum R:R | `1.5` |
| Risk per trade | `1%` |
| Aggregate risk cap | `3%` |
| Concurrent trades | `5` (one per symbol) |
| Spread guard | `0.10%` of price (optional absolute points backstop, off by default) |
| Volatility filter | allow `normal` + `elevated` (toggle: `ATR_VOL_FILTER_ENABLED`) |
| Signal approval TTL | `15` minutes |

### Dashboard security

`HOST` defaults to `127.0.0.1`. Binding any non-loopback address is refused
unless `DASHBOARD_PASSWORD` is set. The API uses HTTP Basic auth; set a strong
password before exposing the dashboard.

### Telegram (optional)

1. Create a bot with [@BotFather](https://t.me/BotFather).
2. Set `TELEGRAM_ENABLED=true`, `TELEGRAM_BOT_TOKEN=...`, and
   `TELEGRAM_ALLOWED_USER_IDS=123456789` (comma separated).
3. Restart. Proposals arrive with **Approve** / **Reject** buttons.

Only allow-listed user IDs can act. Telegram and the dashboard share the same
atomic `PROPOSED → EXECUTING` transition, so a signal can never be executed
twice even if both are clicked simultaneously.

Commands: `/status`, `/pending`, `/kill`, `/resume`. A daily summary is sent at
00:05 UTC.

---

## Safety model

- **Manual approval only** — the bot never opens a trade by itself.
- **Kill switch** — blocks new executions from dashboard and Telegram instantly.
- **Two-key live gate** — `TRADING_MODE=live` **and** `LIVE_TRADING_ENABLED=true`.
- **Revalidation before execution** — expiry, trend bias, price drift, spread,
  stops level, R:R, position sizing, aggregate risk, concurrency and per-symbol
  limits are checked again at approval time.
- **Single-use signals** — approval is an atomic database transition; stale,
  failed, expired and closed signals cannot be replayed.
- **Demo by default** — the simulator needs no broker, credentials, or network.

---

## Architecture

```
backend/
  config.py                 Settings + validated strategy/risk snapshots
  core/models.py            Enums, bars, signals, proposals, positions
  core/db.py                SQLite: signals, audit, settings, backtests
  indicators/atr.py         Streaming Wilder ATR (live + backtest)
  strategy/swings.py        Non-repainting swings (confirmed after k bars)
  strategy/structure.py     BOS / CHoCH / 1H trend
  strategy/order_blocks.py  Displacement + BOS order blocks
  strategy/patterns.py      Rejection, engulfing, volatility regime
  strategy/engine.py        Per-symbol state machine (single source of truth)
  risk/                     Sizing, level validation, exposure caps
  broker/base.py            Broker protocol
  broker/sim.py             Deterministic simulated broker
  broker/mt5.py             MetaTrader 5 adapter
  backtesting/              Event-driven backtester + metrics
  services/config_store.py  Persisted, validated runtime settings
  services/trading.py       Orchestration, approval, reconciliation, API models
  notifications/telegram.py Telegram polling, approvals, summaries
  api/app.py                FastAPI REST API + static dashboard
  main.py                   Application entry point
frontend/                   Zero-build responsive dashboard (no Node required)
tests/                      Pytest suite
```

### Approval lifecycle

```
PROPOSED ──approve──▶ EXECUTING ──order ok──▶ OPEN ──SL/TP/manual──▶ CLOSED
    │                     │
    │                     ├── stale / revalidation fail ──▶ STALE
    │                     └── broker reject / error ──────▶ FAILED
    ├── reject ────────────────────────────────────────────▶ REJECTED
    └── TTL elapsed ───────────────────────────────────────▶ EXPIRED
```

---

## Backtesting notes

- Signals are generated on a closed bar and filled at the **next bar open**.
- Spread is applied on entry and on sell-side exits.
- If both SL and TP are touched inside one bar, **SL is assumed first**.
- Synthetic indices are broker-generated; a positive backtest is **not**
  evidence of a durable edge. Results are descriptive, not predictive.
- Signals are queued in memory and only executed if risk capacity allows at fill
  time, mirroring the live approval constraints.

---

## Known limitations

- **MT5 AutoTrading must be enabled in the terminal** — the bot cannot click
  the terminal's AutoTrading button. If it is off, orders are refused with
  retcode `10027` and the dashboard shows `AutoTrading: DISABLED in MT5 terminal`.
- **Telegram needs a bot token** — without it the notifier is disabled and the
  dashboard is the only approval surface.
- **No partial closes / trailing stops** yet; positions exit at SL, TP, or manual
  close.
- **Single process** — the scanner, API and broker adapter share one process.
  For production, run the MT5 bridge separately if terminal stability matters.
- **Warm-up replays history** after a restart and intentionally discards
  historical signals; order blocks consumed during warm-up are not re-proposed
  (the unique `dedupe_key` also prevents duplicates).
- **Synthetic market hours** — the simulator always emits candles; MT5 follows
  the broker's real session calendar.
- **No account-level stop-out guard** beyond the aggregate risk cap, equity
  drawdown display, and kill switch.

---

## Disclaimer

This software is provided for research and educational use. Trading leveraged
synthetic products carries substantial risk of loss. You are solely responsible
for every trade you approve. Past or simulated performance does not guarantee
future results.
