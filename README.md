# Chris Turbo Trading Bot

Deterministic Smart Money Concepts (SMC) trading assistant for **Deriv Volatility
Indices** on **MetaTrader 5**. The bot scans multi-timeframe structure, proposes
trades, and by default waits for **manual approval** on the web dashboard or
Telegram. An optional **Auto Trading** mode can execute qualifying signals
automatically; it is **OFF on every start** and must be explicitly enabled. No
model, LLM, or randomness participates in the decision path.

> **Demo first.** The default configuration runs a deterministic simulated
> broker (`BROKER=sim`). Live execution requires an explicit two-key opt-in
> (`TRADING_MODE=live` **and** `LIVE_TRADING_ENABLED=true`) plus manual approval
> (or an explicit Auto Trading opt-in).

---

## What it does

1. **Trend** — confirmed swing structure (HH/HL vs LH/LL) plus
   close-based Break of Structure (BOS) with an ATR buffer.
2. **Order blocks** — only created when a BOS is accompanied by real
   **displacement** (body and leg measured in ATR). The order block is the last
   opposite candle before the displacement leg. Order blocks do **not** expire
   after a number of candles: an untouched block stays valid indefinitely. A
   completed order-block candle closing beyond the zone structurally
   invalidates it (a wick alone does not).
3. **Retracement + one of two independent entry paths** — price must trade back
   into the order block. Then either:
   - **Rejection** — a **rejection candle** closes (wick penetrates at least 50%
     of the zone height, plus wick, close-location and body filters). The
     proposal is generated immediately on that close; no engulfing candle is
     required or awaited.
   - **Engulfing** — a complete **engulfing pattern** (body-engulfing the
     previous entry candle, on the correct side of the zone) closes. No
     rejection candle is required.

   A qualifying rejection takes priority on its bar. The first touch of the
   zone (even a partial wick) is recorded as mitigation; once the first
   interaction ends without a proposal, the mitigated block can never propose
   again. Mitigation and structural invalidation are recorded as separate
   events with reason and timestamp.
4. **Risk** — ATR-based stop (optional), volatility regime filter (optional),
   instrument-aware position sizing from `tick_size` / `tick_value_loss`,
   aggregate risk cap, concurrent-trade cap, per-symbol cap, spread cap.
5. **Take profit** — the most recent confirmed trend-timeframe swing on the
   correct side of entry, provided it clears the minimum R:R.
6. **Approval** — by default a proposal is single-use and revalidated (price drift,
   spread, R:R, bias, risk capacity) immediately before the order is sent.
   Optionally, **Auto Trading** executes new qualifying signals without approval.
7. **Audit trail** — every setup, skip, approval, rejection, execution, close,
   mode change and config change is persisted to SQLite.
8. **Backtesting** — the same `SymbolEngine` replays history bar-by-bar with
   next-bar fills, spread, and conservative SL-before-TP assumptions.

### Selectable timeframe configurations

Choose exactly one complete configuration in **Risk Settings → Timeframe
configuration**. All three timeframes move together; they are never mixed:

| Option | Trend | Order block | Entry confirmation |
| --- | --- | --- | --- |
| **A** (default, current) | 1H | 15M | 5M |
| **B** (original) | 4H | 1H | 15M |

Every timeframe is derived from the same closed M5 data stream, so switching
configuration never changes the broker feed. Rejection and engulfing logic run
on the selected entry timeframe (5M for A, 15M for B). The selected
configuration is shown in the header and stored with every signal, proposal,
executed trade and backtest; historical records keep the configuration they were
generated under.

### Selectable trade direction

Choose exactly one option in **Risk Settings → Trade direction**:

| Option | Stored code | Behaviour |
| --- | --- | --- |
| Both (BUY & SELL) — default | `BOTH` | Proposals in either direction when all conditions are met |
| Bullish Only (BUY) | `BULL` | BUY proposals only; SELL proposals are suppressed |
| Bearish Only (SELL) | `BEAR` | SELL proposals only; BUY proposals are suppressed |

Both sides are still analysed (order blocks keep forming, invalidating and
expiring); the filter is applied before a proposal is generated. It works with
either timeframe configuration and never changes trend identification, order
block detection, rejection or engulfing rules. Changing it never closes open
positions or cancels approved trades. The setting is stored with every signal,
proposal, executed trade and backtest, and is shown in backtest history,
results and comparisons.

### Breaker block reversals (optional, default OFF)

**Risk Settings → Enable breaker block reversals** extends the same strategy:

- A bullish OB that is structurally invalidated by a completed OB-timeframe
  close below its lower boundary becomes a **bearish breaker block**; a
  bearish OB broken by a close above its upper boundary becomes a **bullish
  breaker block**.
- The breaker is a newly formed opposite-direction OB over the failed zone. It
  is then traded with the unchanged mitigation and rejection-or-engulfing entry
  logic, trend filter and direction selector.
- When OFF, standard OB identification and entry behaviour is exactly as
  before; no breaker setups are generated.

The toggle is persisted, included in the config hash, and recorded with every
signal, trade and backtest.

### Version 2 additions

- **Instrument Selection** page: dynamically discovered MT5 instruments with
  independent checkboxes, select/deselect all, saved selections and a visible
  count. An unconfigured selection monitors everything discovered; an explicitly
  empty selection monitors nothing (it never silently falls back to all).
- **Instrument recommendations**: `PROMISING`, `NEEDS REVIEW` or
  `INSUFFICIENT DATA`, based on sample size, win rate, profit factor, net P/L,
  expectancy, drawdown and out-of-sample evidence when available. Advisory only;
  it never changes your selection.
- **Analytics** page: instrument, direction, volatility-regime, setup-quality,
  equity/drawdown, hour/weekday/session and daily/weekly breakdowns, with a
  Live/Demo vs Backtest source switch and reliability flags for small samples.
- **Loss Analysis** page: deterministic categories (trend, order block,
  rejection, engulfing, late entry, stop distance, target, spread, volatility,
  unclassified), each labelled *confirmed* or *possible* and aggregated by
  instrument and direction.
- **Trade Explorer**: full diagnostics for any signal plus a scrollable,
  zoomable 5M chart around the trade with order-block, rejection, engulfing,
  entry, SL, TP and exit markers.
- **Backtest upgrades**: commission and slippage assumptions, out-of-sample
  split, sequential walk-forward folds, per-instrument/direction/regime
  breakdowns, loss classification, drawdown/equity curves, run comparison and
  CSV/JSON export. Every run stores its configuration and engine version.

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

| Area | Default (Option A) |
| --- | --- |
| Trend timeframe | `1H` (Option B: `4H`) |
| Order-block timeframe | `15M` (Option B: `1H`) |
| Entry timeframe | `5M` (Option B: `15M`) |
| Trade direction | Both (`BOTH`); `BULL` = BUY only, `BEAR` = SELL only |
| Breaker block reversals | Off (`breaker_blocks_enabled=false`) |
| Swing confirmation | `k = 2` bars per role timeframe (`swing_k_h1`, `swing_k_m15`, `swing_k_h4`) |
| BOS buffer | `0.10 × ATR` |
| Displacement | body `≥ 0.8 × ATR`, leg `≥ 1.5 × ATR` |
| Order block | last opposite candle, full range, no bar-count expiry; first touch mitigates |
| Rejection | wick `≥ 50%`, close location `≥ 50%`, `≥ 50%` zone penetration, with-trend body |
| Engulfing | independent entry path: larger body than the previous entry candle, body-engulfs-body, on the correct side of the zone |
| Stop loss | order block edge ± `0.25 × ATR` (ATR buffer) or `0.25 × ATR` minimum safety buffer |
| Take profit | most recent confirmed trend-timeframe swing on the correct side |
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

### Auto trading (optional, default OFF)

The top bar has an **AUTO TRADING: OFF / ON** toggle. It is backend state, not
just a visual switch:

- **OFF (default)** — the existing manual workflow is unchanged. Proposals arrive
  with Approve/Reject and execute only after explicit approval.
- **ON** — each new qualifying signal is executed through the same validation,
  sizing and order path **without** waiting for Telegram approval. Telegram
  receives two messages: an immediate `AUTO TRADE — EXECUTION IN PROGRESS`
  opportunity notice (no approval buttons) and, once MT5 responds, an
  `AUTO TRADE — SUCCESSFUL / PARTIALLY FILLED / REJECTED / FAILED` result.
  Both include the symbol, direction, signal entry, stop-loss, take-profit,
  volume, estimated risk, timeframe configuration and confirmation type; the
  result also includes the actual execution price, MT5 order reference and
  failure reason where applicable.
- Signals rejected by R:R, spread/level, sizing or risk checks produce a
  `SIGNAL REJECTED` Telegram message explaining why. Duplicate signals for the
  same order block do not generate a second notification.
- Notification delivery is retried with bounded exponential backoff; a Telegram
  outage is logged and never blocks or duplicates trade execution.
- Enabling asks for confirmation. Switching OFF takes effect immediately for any
  signal not yet executed, but never closes or modifies existing positions.
- The flag is **runtime-only**: an application/backend restart always returns to
  OFF. Pending manual proposals are never auto-executed by switching ON; each
  signal follows the mode active while it is processed.
- Every mode change is audited with previous mode, new mode, timestamp, actor and
  reason. Every automatic attempt records its validation outcome, MT5 response
  and final state (`REJECTED`, `STALE`, `FAILED` or `OPEN`).

Concurrent executions are serialised by an execution lock, and the
`PROPOSED → EXECUTING` claim is atomic, so duplicate or simultaneous signals
cannot bypass the aggregate-risk, concurrency or per-symbol limits.

---

## Safety model

- **Manual approval by default** — Auto Trading is OFF on every start and must be
  explicitly enabled after a confirmation prompt.
- **Kill switch** — blocks new executions from dashboard and Telegram instantly,
  including automatic executions.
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
  analytics/                Metrics, recommendations, losses, diagnostics, exports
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

With Auto Trading ON the `PROPOSED ──▶ EXECUTING` edge is taken immediately by
the service (actor `auto`) instead of a user action; every downstream guard and
transition is identical.

---

## Backtesting notes

Signals are generated on a closed bar and filled at the **next bar open**.
Spread is applied on entry and on sell-side exits. If both SL and TP are touched
inside one bar, **SL is assumed first**. Signals are queued in memory and only
executed if risk capacity allows at fill time, mirroring the live approval
constraints. The stored summary keeps a downsampled equity curve; the full curve
is returned by the run response, and exports are available as CSV or JSON.

### What each field actually does

| Field | Meaning | Practical note |
| --- | --- | --- |
| **Bars per symbol** | Number of **M5** candles replayed for each selected instrument. | `6000` ≈ 21 days of continuous synthetic data, `12000` ≈ 42 days, `20000` ≈ 69 days. The strategy warms up on this same data, so fewer than ~3000 bars leaves too little room for signals. |
| **Initial balance** | Starting equity for sizing and the equity curve. | Risk is percentage-based, so this mostly changes position volume and absolute P/L, not the trade count. Keep `10000` for comparability. |
| **Commission / lot** | Flat cost charged **once per position** (treat it as a round-turn cost) at entry. | Deriv synthetic indices are spread-priced, so `0` is realistic. Use `0.5`–`2` only to stress-test a broker that charges commission. |
| **Slippage (points)** | Adverse price movement applied at **entry only**. | `0` is the baseline. Stress with `1`–`5` points; 1-second indices need more because their prices move faster. |
| **Out-of-sample** | Splits the timeline; indicators warm up on the earlier data but trades are only counted in the test window. | `30%` is a sensible default. Requires at least ~100 M5 bars. The in-sample and out-of-sample segments are reported separately. |
| **Walk-forward folds** | Splits the post-warm-up timeline into sequential out-of-sample folds, all with **fixed parameters** (no optimisation). | Use `4` for a standard check, `6`–`8` on 20000 bars. Needs enough bars; the page reports "not enough bars" rather than faking it. |

The backtest always uses the instruments **currently selected on the Instruments
page** and the **live strategy/risk settings**. Changing instrument selection
changes which symbols replay, never the rules.

### Recommended presets

| Goal | Bars | Commission | Slippage | OOS | Folds |
| --- | --- | --- | --- | --- | --- |
| Quick smoke test | `3000` | `0` | `0` | Off | `0` |
| Normal evaluation | `12000` | `0` | `1` | `30%` | `4` |
| Conservative / stress | `20000` | `0.5` | `3` | `30%` | `6` |
| Cost sensitivity check | same bars as baseline | `0` → `1` | `0` → `5` | Off | `0` |

**How to read it**

- A single run is a sample, not a verdict. Compare the **in-sample** and
  **out-of-sample** blocks: if out-of-sample collapses while in-sample looks
  strong, the result is likely curve-fit noise.
- Walk-forward folds should be broadly consistent. Two strong folds and one
  deeply negative fold is a warning, not a green light.
- Check `funnel` on the summary card: many `skipped_rr` or `skipped_levels`
  entries mean costs or gaps are blocking entries, so the trade count is not
  representative.
- Treat any instrument with fewer than `MIN_SAMPLE_TRADES` closed trades as
  `INSUFFICIENT DATA` in the Instruments/Recommendations view — a backtest
  alone does not upgrade it.
- Synthetic indices are broker-generated; a positive backtest is **not**
  evidence of a durable edge. Results are descriptive, not predictive. Do not
  tune strategy parameters until the backtest looks good.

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
- **Analytics are descriptive** — recommendations and time/setup breakdowns
  never change strategy parameters or instrument selection automatically.
- **Historical equity is realized-only** — intratrade equity was never stored,
  so equity curves are reconstructed from closed trades (open floating P/L is
  shown on the Overview page instead).
- **Trade explorer charts** are limited to the M5 history currently loaded by
  the running engine (about 20 days); older trades show the full diagnostic
  record without a chart. Backtest trades have no per-trade chart.
- **Instrument recommendations require a real sample** - with fewer than
  `MIN_SAMPLE_TRADES` completed trades an instrument is always `INSUFFICIENT
  DATA`, regardless of its backtest results.

---

## Disclaimer

This software is provided for research and educational use. Trading leveraged
synthetic products carries substantial risk of loss. You are solely responsible
for every trade you approve. Past or simulated performance does not guarantee
future results.
