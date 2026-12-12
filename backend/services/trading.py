from __future__ import annotations

import asyncio
import logging
import re
import time
from datetime import datetime, timezone
from typing import Any

from backend.analytics import exports, metrics, recommend
from backend.analytics.diagnostics import signal_diagnostics
from backend.analytics.losses import classify_loss, summarize_losses
from backend.analytics.metrics import normalize_backtest_trade, normalize_signal
from backend.backtesting.engine import run_backtest
from backend.broker.base import Broker
from backend.config import Settings
from backend.core.db import Database, iso, make_expiry, now_utc
from backend.core.models import (
    AccountSnapshot,
    Direction,
    OBState,
    Proposal,
    RawSignal,
    SignalStatus,
    SymbolSpec,
    now_ts,
)
from backend.notifications.base import Notifier, NullNotifier
from backend.risk.exposure import capacity_available, max_risk_money
from backend.risk.levels import drift_reason, rejection_invalidated, rr_ratio, validate_levels
from backend.risk.position_sizing import size_position
from backend.services.config_store import ConfigError, ConfigStore
from backend.strategy.engine import SymbolEngine

log = logging.getLogger(__name__)

#: MT5 TRADE_RETCODE_DONE_PARTIAL — the broker filled only part of the request.
MT5_DONE_PARTIAL = 10010
#: Upper bound on waiting for the pre-execution auto notification.
AUTO_NOTICE_TIMEOUT = 5.0


def ts_iso(ts: int) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat()


def _fmt_price(value: Any) -> str:
    try:
        return f"{float(value):.5f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_money(value: Any) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "—"


def _fmt_number(value: Any) -> str:
    try:
        return f"{float(value):.2f}"
    except (TypeError, ValueError):
        return "—"


def _direction_label(value: Any) -> str:
    code = str(value or "").upper()
    if code in ("BULL", "BUY"):
        return "BUY (BULL)"
    if code in ("BEAR", "SELL"):
        return "SELL (BEAR)"
    return code or "—"


def _confirmation_label(value: Any) -> str:
    code = str(value or "").strip().lower()
    return {
        "rejection": "rejection candle",
        "engulfing": "engulfing fallback",
    }.get(code, code or "—")


class TradingService:
    def __init__(self, store: ConfigStore, db: Database, broker: Broker,
                 notifier: Notifier | None = None) -> None:
        self.store = store
        self.db = db
        self.broker = broker
        self.notifier: Notifier = notifier or NullNotifier()

        self._engines: dict[str, SymbolEngine] = {}
        self._specs: dict[str, SymbolSpec] = {}
        self._discovered: dict[str, SymbolSpec] = {}
        self._symbols: list[str] = []
        self._config_hash = ""
        self._symbol_fingerprint: tuple = ()
        self._peak_equity = 0.0
        self._started_at = 0.0
        self._last_scan = 0.0
        self._last_error = ""
        self._warm = False
        self._last_connected: bool | None = None
        self._tasks: list[asyncio.Task] = []
        self._scan_lock = asyncio.Lock()
        self._background_running = False
        # Auto trading is deliberately runtime-only: it is never persisted, so
        # an application/backend restart always comes back in manual mode.
        self._auto_trading = False
        # Serialises "check limits + place order" across every execution path so
        # concurrent signals can never race the aggregate-risk / concurrent caps.
        self._exec_lock = asyncio.Lock()

    # ------------------------------------------------------------------
    # Auto trading mode (runtime-only, never persisted)
    # ------------------------------------------------------------------
    @property
    def auto_trading(self) -> bool:
        return self._auto_trading

    def set_auto_trading(self, enabled: bool, actor: str = "dashboard",
                         reason: str | None = None) -> dict[str, Any]:
        """Toggle automatic execution.

        The flag deliberately lives in memory only. The dashboard must ask the
        backend for the authoritative state after any restart, which is always
        OFF until a user explicitly enables it again.
        """
        enabled = bool(enabled)
        previous = self._auto_trading
        self._auto_trading = enabled
        if previous != enabled:
            self.db.audit("auto_trading_changed", actor=actor, detail={
                "from": "ON" if previous else "OFF",
                "to": "ON" if enabled else "OFF",
                "reason": reason or "",
                "changed_at": iso(now_utc()),
            })
        log.info("Auto trading %s (actor=%s)", "ENABLED" if enabled else "DISABLED", actor)
        return {
            "ok": True,
            "enabled": enabled,
            "previous": previous,
            "message": ("automatic execution enabled" if enabled
                        else "manual approval mode enabled"),
        }

    # ------------------------------------------------------------------
    # Lifecycle
    # ------------------------------------------------------------------
    async def start(self) -> None:
        self._started_at = time.time()
        # Safety: every start (including a backend restart) begins in manual mode.
        self._auto_trading = False
        if not self.broker.connect():
            self._last_error = "broker connection failed"
            log.error("Broker connection failed; scanner will retry")
        self._refresh_symbols()
        if self._symbols:
            self._rebuild_engines_sync()
        try:
            self._peak_equity = self.broker.account().equity
        except Exception:  # noqa: BLE001
            self._peak_equity = 0.0
        self._background_running = True
        self._tasks = [
            asyncio.create_task(self._scan_loop(), name="scan-loop"),
            asyncio.create_task(self._price_loop(), name="price-loop"),
            asyncio.create_task(self._expiry_loop(), name="expiry-loop"),
        ]
        await self.notifier.start(self)
        self.db.audit("service_started", detail={
            "broker": self.broker.name, "mode": self.store.settings.trading_mode,
            "symbols": len(self._symbols), "config_hash": self.store.config_hash(),
            "timeframes": self.store.settings.timeframes().as_dict(),
            "trade_direction": self.store.settings.trade_direction,
            "breaker_blocks_enabled": self.store.settings.breaker_blocks_enabled,
            "auto_trading": self._auto_trading,
        })
        log.info("Trading service started (%s, %d symbols)", self.broker.name, len(self._symbols))

    async def stop(self) -> None:
        self._background_running = False
        for task in self._tasks:
            task.cancel()
        for task in self._tasks:
            try:
                await task
            except (asyncio.CancelledError, Exception):  # noqa: BLE001
                pass
        self._tasks.clear()
        await self.notifier.stop()
        self.db.audit("service_stopped")
        self.broker.shutdown()

    # ------------------------------------------------------------------
    # Discovery / warm-up
    # ------------------------------------------------------------------
    def _refresh_symbols(self) -> None:
        settings = self.store.settings
        try:
            specs = self.broker.symbols()
        except Exception as exc:  # noqa: BLE001
            self._last_error = f"symbol discovery failed: {exc}"
            log.exception("symbol discovery failed")
            return
        rx = re.compile(settings.symbol_regex, re.IGNORECASE)
        discovered: list[SymbolSpec] = []
        for spec in specs:
            name = spec.name
            if not rx.search(name):
                continue
            if not settings.include_1s and "(1s)" in name:
                continue
            discovered.append(spec)
        discovered.sort(key=lambda s: s.name)
        self._discovered = {s.name: s for s in discovered}

        # An unconfigured selection means "all discovered". An explicitly empty
        # selection (configured=True, []) must stay empty - never fall back to all.
        if settings.symbols_configured:
            chosen = [s for s in discovered if s.name in settings.monitored_symbols]
        else:
            chosen = discovered
        chosen = chosen[: settings.max_symbols]
        self._specs = {s.name: s for s in chosen}
        self._symbols = [s.name for s in chosen]
        self._symbol_fingerprint = (
            tuple(self._symbols), settings.symbol_regex, settings.include_1s,
            settings.max_symbols, tuple(settings.monitored_symbols),
            settings.symbols_configured,
        )
        if settings.symbols_configured:
            log.info("Discovered %d instrument(s); %d selected",
                     len(self._discovered), len(self._symbols))
        else:
            log.info("Discovered %d tradable volatility indices", len(self._symbols))

    def _rebuild_engines_sync(self) -> None:
        settings = self.store.settings
        params = settings.strategy_params()
        engines: dict[str, SymbolEngine] = {}
        if self._symbols:
            log.info(
                "Warming up %d symbol(s) with %d M5 bars each; first MT5 start can take a while",
                len(self._symbols), settings.history_bars,
            )
        for symbol in self._symbols:
            engine = SymbolEngine(symbol, params, self._specs.get(symbol))
            try:
                bars = self.broker.rates(symbol, "M5", settings.history_bars)
            except Exception:  # noqa: BLE001
                log.exception("history fetch failed for %s", symbol)
                bars = []
            for bar in bars:
                engine.on_bar(bar)  # historical signals intentionally discarded
            # on_bar also appends to engine.signals; drop the warm-up replay so
            # the chart/UI only ever shows signals emitted after this rebuild.
            engine.signals.clear()
            engines[symbol] = engine
        self._engines = engines
        self._config_hash = self.store.config_hash()
        self._warm = True
        if engines:
            log.info("Warm-up complete for %d symbol(s)", len(engines))

    def _ensure_fresh(self) -> None:
        settings = self.store.settings
        fingerprint = (
            tuple(self._symbols), settings.symbol_regex, settings.include_1s,
            settings.max_symbols, tuple(settings.monitored_symbols),
            settings.symbols_configured,
        )
        if fingerprint != self._symbol_fingerprint:
            self._refresh_symbols()
        if self.store.config_hash() != self._config_hash:
            self.db.audit("strategy_reloaded", detail={"config_hash": self.store.config_hash()})
            self._rebuild_engines_sync()

    # ------------------------------------------------------------------
    # Loops
    # ------------------------------------------------------------------
    async def _scan_loop(self) -> None:
        while self._background_running:
            try:
                await self.scan_once()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                log.exception("scan failed")
            settings = self.store.settings
            interval = settings.scan_interval_seconds
            if self.broker.name == "sim":
                interval = max(0.5, min(interval, settings.sim_bar_seconds))
            await asyncio.sleep(interval)

    async def _price_loop(self) -> None:
        while self._background_running:
            try:
                if self.broker.name == "mt5" and not self.broker.connected:
                    if self.broker.connect():
                        self._refresh_symbols()
                        self._rebuild_engines_sync()
                self._track_connection()
                self._sync_positions()
            except asyncio.CancelledError:
                raise
            except Exception as exc:  # noqa: BLE001
                self._last_error = str(exc)
                log.debug("price loop error: %s", exc)
            await asyncio.sleep(self.store.settings.price_interval_seconds)

    def _track_connection(self) -> None:
        """Emit an alert whenever the broker connection changes state."""
        connected = bool(self.broker.connected)
        previous = self._last_connected
        self._last_connected = connected
        if previous is None or previous == connected:
            return
        self.db.audit("broker_connection_changed",
                      detail={"broker": self.broker.name, "connected": connected})
        if connected:
            self._schedule_message(f"🔌 Broker reconnected ({self.broker.name}).")
        else:
            self._schedule_message(
                f"⚠️ Broker disconnected ({self.broker.name}). "
                "Scanning/execution will resume automatically when it reconnects."
            )

    async def _expiry_loop(self) -> None:
        while self._background_running:
            try:
                self._expire()
            except Exception:  # noqa: BLE001
                log.exception("expiry sweep failed")
            await asyncio.sleep(10)

    # ------------------------------------------------------------------
    # Scanning
    # ------------------------------------------------------------------
    async def scan_once(self) -> None:
        async with self._scan_lock:
            if not self.broker.connected:
                if self.broker.name == "mt5" and not self.broker.connect():
                    return
            if not self._symbols:
                self._refresh_symbols()
                if not self._symbols:
                    return
                self._rebuild_engines_sync()
            self._ensure_fresh()
            settings = self.store.settings
            paused = (
                self.broker.name == "sim"
                and settings.sim_pause_on_pending
                and self.db.pending_count() > 0
            )
            if paused:
                # Keep the accelerated clock from running away while a human
                # decides, otherwise approval always trips the drift guard.
                resync = getattr(self.broker, "resync_clock", None)
                if callable(resync):
                    resync()
            else:
                self.broker.advance()

            for symbol in list(self._engines):
                engine = self._engines[symbol]
                try:
                    bars = self.broker.rates(symbol, "M5", 36)
                except Exception:  # noqa: BLE001
                    log.exception("rates failed for %s", symbol)
                    continue
                for bar in bars:
                    if engine.bars and bar.time <= engine.bars[-1].time:
                        continue
                    for raw in engine.on_bar(bar):
                        await self._on_raw_signal(raw)
                # A reliable live tick can record first-touch mitigation
                # before the current entry candle closes; signals still wait
                # for completed candles in the engine.
                try:
                    quote = self.broker.tick(symbol)
                except Exception:  # noqa: BLE001
                    quote = None
                if quote is not None:
                    engine.observe_price(quote.mid, quote.time)

            self._sync_positions()
            self._expire()
            self._last_scan = time.time()
            self._last_error = ""

    async def _on_raw_signal(self, raw: RawSignal) -> None:
        settings = self.store.settings
        spec = self._specs.get(raw.symbol)
        if spec is None:
            await self._notify_rejection(raw, "instrument metadata unavailable")
            return
        try:
            account = self.broker.account()
            quote = self.broker.tick(raw.symbol)
        except Exception as exc:  # noqa: BLE001
            log.warning("signal dropped, broker error: %s", exc)
            await self._notify_rejection(raw, f"market data unavailable: {exc}")
            return
        if quote is None:
            await self._notify_rejection(raw, "market data unavailable: no quote")
            return

        direction = raw.direction
        entry = quote.ask if direction is Direction.BULL else quote.bid
        rr = rr_ratio(direction, entry, raw.stop_loss, raw.take_profit)
        if rr < settings.min_rr:
            self.db.audit("signal_skipped", detail={
                "symbol": raw.symbol, "reason": "rr_below_min", "rr": round(rr, 2)})
            await self._notify_rejection(
                raw, f"R:R {rr:.2f} is below the {settings.min_rr:.2f} minimum", rr)
            return
        reason = validate_levels(
            direction=direction, entry=entry, stop=raw.stop_loss, target=raw.take_profit,
            atr=raw.atr, spec=spec, quote=quote,
            strategy=settings.strategy_params(), risk=settings.risk_params(),
        )
        if reason:
            self.db.audit("signal_skipped", detail={
                "symbol": raw.symbol, "reason": reason, "rr": round(rr, 2)})
            await self._notify_rejection(raw, reason, rr)
            return

        sized = size_position(
            entry=entry, stop=raw.stop_loss, spec=spec, equity=account.equity,
            free_margin=account.free_margin, risk_pct=settings.risk_per_trade_pct,
            take_profit=raw.take_profit, min_free_margin_pct=settings.min_free_margin_pct,
            leverage=account.leverage,
        )
        if not sized.ok:
            self.db.audit("signal_skipped", detail={
                "symbol": raw.symbol, "reason": f"sizing: {sized.reason}"})
            await self._notify_rejection(raw, f"position sizing failed: {sized.reason}", rr)
            return

        now = now_utc()
        proposal = Proposal(
            id=Proposal.new_id(),
            symbol=raw.symbol,
            direction=direction,
            status=SignalStatus.PROPOSED,
            entry=entry,
            stop_loss=raw.stop_loss,
            take_profit=raw.take_profit,
            volume=sized.volume,
            risk_money=sized.risk_money,
            reward_money=sized.reward_money,
            rr=rr,
            atr=raw.atr,
            atr_mult=float(raw.meta.get("sl_buffer_mult", settings.atr_sl_mult)),
            risk_pct=settings.risk_per_trade_pct,
            spread_points=quote.spread_points,
            bias=raw.bias,
            ob=raw.ob.as_dict() | {
                "rejection_time": (ts_iso(raw.rejection_bar.time)
                                   if raw.rejection_bar else None),
                "engulf_time": ts_iso(raw.engulf_bar.time),
            },
            confirmation={
                "rejection": (_bar_payload(raw.rejection_bar)
                              if raw.rejection_bar else None),
                "engulfing": _bar_payload(raw.engulf_bar),
                "type": raw.entry_path,
                "engulf_close_time": ts_iso(raw.engulf_time),
            },
            tp_source=raw.tp_source,
            volatility={
                "ratio": round(raw.volatility_ratio, 3),
                "regime": raw.regime.value,
                "allowed": list(settings.allowed_volatility),
            },
            created_at=iso(now),
            expires_at=make_expiry(settings.signal_ttl_minutes),
            config_hash=settings.config_hash(),
            symbol_spec={
                "digits": spec.digits, "point": spec.point, "tick_size": spec.tick_size,
                "tick_value_loss": spec.tick_value_loss, "volume_min": spec.volume_min,
                "volume_step": spec.volume_step, "volume_max": spec.volume_max,
                "stops_level": spec.stops_level, "spread_points": round(quote.spread_points, 1),
                "currency": account.currency,
            },
            meta={
                "ob_id": raw.ob.id, "signal_time": ts_iso(raw.signal_time),
                "h4_reference": raw.h4_reference,
                "dedupe_key": raw.key(),
                "diagnostics": signal_diagnostics(raw, settings.strategy_params()),
            },
            timeframes=raw.timeframes or settings.timeframes().as_dict(),
            trade_direction=raw.trade_direction or settings.trade_direction,
            breaker_blocks_enabled=settings.breaker_blocks_enabled,
        )
        payload = proposal.as_dict()
        payload["dedupe_key"] = raw.key()
        payload["equity"] = round(account.equity, 2)
        payload["risk_budget"] = round(
            max_risk_money(account.equity, settings.max_aggregate_risk_pct), 2)
        # Snapshot the mode that is active while this signal is processed. The
        # choice is made once and does not follow later toggle changes.
        auto_mode = self._auto_trading
        payload["auto_trading"] = auto_mode
        payload["execution_mode"] = "AUTO" if auto_mode else "MANUAL"

        ok, why = self.db.create_proposal(
            payload,
            equity=account.equity,
            max_aggregate_risk_pct=settings.max_aggregate_risk_pct,
            max_concurrent_trades=settings.max_concurrent_trades,
            max_per_symbol=settings.max_trades_per_symbol,
        )
        if not ok:
            self.db.audit("signal_rejected_risk", detail={
                "symbol": raw.symbol, "direction": direction.value, "reason": why})
            log.info("Proposal rejected for %s: %s", raw.symbol, why)
            # A duplicate is the expected de-dup path, not a new rejection; do
            # not emit a second notification for the same order block.
            duplicate = ("duplicate" in why.lower()
                         or self.db.find_by_dedupe(payload.get("dedupe_key")) is not None)
            if not duplicate:
                await self._notify_rejection(raw, why, rr)
            return

        self.db.audit("signal_created", signal_id=proposal.id, detail={
            "symbol": raw.symbol, "direction": direction.value, "entry": entry,
            "sl": raw.stop_loss, "tp": raw.take_profit, "volume": sized.volume,
            "risk": sized.risk_money, "rr": round(rr, 2),
        })
        log.info("PROPOSAL %s %s %s entry=%.5f sl=%.5f tp=%.5f vol=%s",
                 raw.symbol, direction.value, proposal.id[:8], entry,
                 raw.stop_loss, raw.take_profit, sized.volume)
        if auto_mode:
            # Notify first (no approval buttons), then execute and report the
            # actual MT5 outcome in a second message. The wait is bounded so a
            # slow/unreachable Telegram can never hold up execution for long.
            try:
                await asyncio.wait_for(self._notify_auto_started(payload),
                                       timeout=AUTO_NOTICE_TIMEOUT)
            except asyncio.TimeoutError:
                log.warning("auto opportunity notification timed out; executing anyway")
            result = await self._auto_execute(proposal.id, payload)
            if result.get("deferred"):
                # The mode was switched OFF before the guard acquired; keep the
                # new signal as a normal manual approval request.
                await self._notify_message(
                    "⚠️ AUTO TRADE — SKIPPED\n"
                    "Auto trading was switched OFF before execution; "
                    "this signal now requires manual approval.")
                await self._notify_proposal(payload)
            else:
                await self._notify_execution(payload, result)
        else:
            await self._notify_proposal(payload)

    # ------------------------------------------------------------------
    # Approval
    # ------------------------------------------------------------------
    async def approve(self, signal_id: str, actor: str) -> dict[str, Any]:
        settings = self.store.settings
        if settings.kill_switch:
            return {"ok": False, "message": "kill switch is enabled"}
        row = self.db.claim_for_execution(signal_id, actor)
        if row is None:
            existing = self.db.get(signal_id)
            msg = "signal not found" if existing is None else f"signal is {existing['status']}"
            return {"ok": False, "message": msg}

        try:
            result = await self._execute_claimed(row, settings, actor)
        except Exception as exc:  # noqa: BLE001
            log.exception("execution failed")
            self._fail(signal_id, "FAILED", f"execution error: {exc}", actor)
            return {"ok": False, "message": f"execution error: {exc}"}
        return result

    async def _auto_execute(self, signal_id: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a freshly created proposal without waiting for approval.

        Runs the exact same validation/execution path as a manual approval.
        The execution lock plus the atomic PROPOSED -> EXECUTING claim make
        duplicate or racing executions impossible.
        """
        actor = "auto"
        async with self._exec_lock:
            if not self._auto_trading:
                # OFF takes effect immediately, even for a signal that was
                # already being processed when the user flipped the switch.
                self.db.merge_payload(signal_id, {
                    "execution_mode": "MANUAL",
                    "auto_trading": False,
                    "auto_skip_reason": "auto trading disabled before execution",
                })
                self.db.audit("auto_execution_skipped", signal_id=signal_id,
                              actor=actor, detail={"reason": "mode switched off"})
                return {"ok": False, "deferred": True,
                        "message": "auto trading was disabled before execution"}

            row = self.db.claim_for_execution(signal_id, actor)
            if row is None:
                existing = self.db.get(signal_id)
                message = ("signal not found" if existing is None
                           else f"signal is {existing['status']}")
                self.db.audit("auto_execution_skipped", signal_id=signal_id,
                              actor=actor, detail={"reason": message})
                return {"ok": False, "status": "REJECTED", "message": message}

            settings = self.store.settings
            if settings.kill_switch:
                self._fail(signal_id, "REJECTED", "kill switch is enabled", actor)
                return {"ok": False, "status": "REJECTED",
                        "message": "kill switch is enabled"}

            try:
                result = await self._execute_locked(row, settings, actor)
            except Exception as exc:  # noqa: BLE001
                log.exception("automatic execution failed")
                self._fail(signal_id, "FAILED", f"execution error: {exc}", actor)
                result = {"ok": False, "status": "FAILED",
                          "message": f"execution error: {exc}"}
        self.db.audit("auto_execution_finished", signal_id=signal_id, actor=actor, detail={
            "ok": bool(result.get("ok")),
            "status": result.get("status"),
            "message": result.get("message"),
            "ticket": result.get("ticket"),
            "volume": result.get("volume"),
            "retcode": result.get("retcode"),
        })
        return result

    async def _execute_claimed(self, row: dict[str, Any], settings: Settings,
                               actor: str) -> dict[str, Any]:
        # Every execution path (manual or automatic) passes through this lock so
        # exposure checks and order placement are one atomic critical section.
        async with self._exec_lock:
            return await self._execute_locked(row, settings, actor)

    async def _execute_locked(self, row: dict[str, Any], settings: Settings,
                              actor: str) -> dict[str, Any]:
        signal_id = row["id"]
        payload = row.get("payload") or {}
        now = now_utc()

        def rejected(message: str) -> dict[str, Any]:
            return {"ok": False, "status": "REJECTED", "message": message}

        try:
            expiry = datetime.fromisoformat(row["expires_at"])
        except ValueError:
            expiry = now
        if now > expiry:
            self._fail(signal_id, "EXPIRED", "signal expired before approval", actor)
            return rejected("signal expired before execution")

        symbol = row["symbol"]
        direction = Direction(row["direction"])
        spec = self._specs.get(symbol) or self.broker.spec(symbol)
        quote = self.broker.tick(symbol)
        account = self.broker.account()
        if spec is None or quote is None:
            self._fail(signal_id, "STALE", "symbol metadata or quote unavailable", actor)
            return rejected("market data unavailable")

        if settings.require_with_trend:
            engine = self._engines.get(symbol)
            if engine is not None and engine.state()["bias"] != direction.value:
                self._fail(signal_id, "STALE", "1H trend bias changed", actor)
                return rejected("trend bias changed")

        entry = quote.ask if direction is Direction.BULL else quote.bid
        atr = float(payload.get("atr") or 0.0)

        # Structural check first: a confirmation candle is void once price
        # trades through its wick, regardless of the ATR drift tolerance.
        rejection = (payload.get("confirmation") or {}).get("rejection") or {}
        invalid = rejection_invalidated(
            direction, entry,
            rejection.get("low") if rejection else None,
            rejection.get("high") if rejection else None,
        )
        if invalid:
            self._fail(signal_id, "STALE", invalid, actor)
            return rejected("confirmation invalidated; fresh signal required")

        drift = drift_reason(float(row["entry"]), entry, atr, settings.max_price_drift_atr)
        if drift:
            self._fail(signal_id, "STALE", drift, actor, extra={
                "drift": round(abs(entry - float(row["entry"])), 5),
                "tolerance": round(settings.max_price_drift_atr * atr, 5),
                "atr": round(atr, 5),
                "reference_entry": float(row["entry"]),
                "current_entry": entry,
            })
            return rejected("price moved; fresh signal required")

        reason = validate_levels(
            direction=direction, entry=entry, stop=float(row["sl"]), target=float(row["tp"]),
            atr=atr, spec=spec, quote=quote,
            strategy=settings.strategy_params(), risk=settings.risk_params(),
        )
        if reason:
            status = "STALE" if "spread" not in reason else "REJECTED"
            self._fail(signal_id, status, reason, actor)
            return rejected(reason)

        rr = rr_ratio(direction, entry, float(row["sl"]), float(row["tp"]))
        sized = size_position(
            entry=entry, stop=float(row["sl"]), spec=spec, equity=account.equity,
            free_margin=account.free_margin, risk_pct=settings.risk_per_trade_pct,
            take_profit=float(row["tp"]), min_free_margin_pct=settings.min_free_margin_pct,
            leverage=account.leverage,
        )
        if not sized.ok:
            self._fail(signal_id, "STALE", f"sizing: {sized.reason}", actor)
            return rejected(f"position sizing failed: {sized.reason}")

        current_risk = self.db.aggregate_risk(exclude_id=signal_id)
        ok, why = capacity_available(
            equity=account.equity,
            max_aggregate_risk_pct=settings.max_aggregate_risk_pct,
            current_risk=current_risk,
            new_risk=sized.risk_money,
        )
        if not ok:
            self._fail(signal_id, "STALE", why, actor)
            return rejected(why)
        if self.db.count_concurrent(exclude_id=signal_id) >= settings.max_concurrent_trades:
            self._fail(signal_id, "STALE", "concurrent trade limit reached", actor)
            return rejected("concurrent trade limit reached")
        if self.db.count_active_symbol(symbol, exclude_id=signal_id) >= settings.max_trades_per_symbol:
            self._fail(signal_id, "STALE", "per-symbol limit reached", actor)
            return rejected("per-symbol limit reached")

        if settings.trading_mode == "live" and not settings.live_trading_enabled:
            self._fail(signal_id, "REJECTED", "live trading is disabled", actor)
            return rejected("live trading is disabled")

        order = self.broker.place_market(
            signal_id=signal_id, symbol=symbol, direction=direction,
            volume=sized.volume, stop_loss=float(row["sl"]), take_profit=float(row["tp"]),
        )
        if not order.ok:
            message = order.message or "order rejected"
            self._fail(signal_id, "FAILED", message, actor)
            return {
                "ok": False,
                "status": "REJECTED" if order.retcode is not None else "FAILED",
                "message": message,
                "retcode": order.retcode,
            }

        fill = order.price or entry
        filled_volume = float(getattr(order, "volume", 0.0) or sized.volume)
        partial = (order.retcode == MT5_DONE_PARTIAL
                   or filled_volume + 1e-9 < sized.volume)
        fill_status = "PARTIALLY FILLED" if partial else "SUCCESSFUL"
        self.db.mark_open(
            signal_id, entry=fill, sl=float(row["sl"]), tp=float(row["tp"]),
            volume=sized.volume, risk_money=sized.risk_money, rr=round(rr, 2),
            ticket=order.ticket,
        )
        self.db.audit("trade_opened", signal_id=signal_id, actor=actor, detail={
            "symbol": symbol, "direction": direction.value, "entry": fill,
            "volume": filled_volume, "requested_volume": sized.volume,
            "ticket": order.ticket, "status": fill_status,
            "risk": round(sized.risk_money, 2), "rr": round(rr, 2),
        })
        # Automatic executions send their own combined result notification.
        if actor != "auto":
            await self._notify_message(
                f"✅ TRADE OPENED\n{symbol} {direction.value}\n"
                f"Entry {fill:.5f} | SL {float(row['sl']):.5f} | TP {float(row['tp']):.5f}\n"
                f"Volume {filled_volume} | Risk {sized.risk_money:.2f} | RR {rr:.2f}"
            )
        return {
            "ok": True,
            "status": fill_status,
            "message": f"executed {direction.value} {symbol} at {fill}",
            "ticket": order.ticket,
            "entry": fill,
            "volume": filled_volume,
            "requested_volume": sized.volume,
            "risk_money": round(sized.risk_money, 2),
            "retcode": order.retcode,
        }

    def reject(self, signal_id: str, actor: str) -> dict[str, Any]:
        if not self.db.transition(signal_id, "PROPOSED", "REJECTED", actor, error="rejected by user"):
            return {"ok": False, "message": "signal is not awaiting approval"}
        self.db.audit("signal_rejected", signal_id=signal_id, actor=actor)
        return {"ok": True, "message": "rejected"}

    def _fail(self, signal_id: str, status: str, reason: str, actor: str,
              extra: dict[str, Any] | None = None) -> None:
        self.db.transition(signal_id, "EXECUTING", status, actor, error=reason)
        detail: dict[str, Any] = {"status": status, "reason": reason}
        if extra:
            detail.update(extra)
        self.db.audit("execution_failed", signal_id=signal_id, actor=actor, detail=detail)
        log.warning("Signal %s -> %s: %s", signal_id[:8], status, reason)

    # ------------------------------------------------------------------
    # Positions
    # ------------------------------------------------------------------
    def _sync_positions(self) -> None:
        try:
            open_tickets = {p.ticket for p in self.broker.positions()}
        except Exception:  # noqa: BLE001
            return
        for row in self.db.open_signals():
            ticket = row.get("ticket")
            if ticket is None or int(ticket) in open_tickets:
                continue
            closed = self.broker.closed_trade(int(ticket))
            if closed is None:
                continue
            self.db.close_signal(row["id"], pnl=closed.pnl, close_price=closed.exit_price,
                                 reason=closed.reason)
            self.db.audit("trade_closed", signal_id=row["id"], detail={
                "ticket": ticket, "pnl": closed.pnl, "reason": closed.reason,
                "exit": closed.exit_price,
            })
            emoji = "🎯" if closed.reason == "TP" else "🛑" if closed.reason == "SL" else "📕"
            self._schedule_message(
                f"{emoji} TRADE CLOSED ({closed.reason})\n{row['symbol']} {row['direction']}\n"
                f"Exit {closed.exit_price:.5f} | P/L {closed.pnl:+.2f}"
            )

    def manual_close(self, ticket: int, actor: str) -> dict[str, Any]:
        row = self.db.find_by_ticket(ticket)
        result = self.broker.close_position(ticket)
        self.db.audit("manual_close_requested", signal_id=row["id"] if row else None,
                      actor=actor, detail={"ticket": ticket, "ok": result.ok,
                                           "message": result.message})
        if not result.ok:
            return {"ok": False, "message": result.message}
        self._sync_positions()
        return {"ok": True, "message": "close submitted"}

    def _expire(self) -> None:
        for signal_id in self.db.expire_stale():
            self.db.audit("signal_expired", signal_id=signal_id)
            self._schedule_message(f"⌛ Signal {signal_id[:8]} expired without approval.")

    # ------------------------------------------------------------------
    # Read models
    # ------------------------------------------------------------------
    def overview(self) -> dict[str, Any]:
        settings = self.store.settings
        try:
            account = self.broker.account()
        except Exception:  # noqa: BLE001
            account = AccountSnapshot(0, 0)
        try:
            positions = self.broker.positions()
        except Exception:  # noqa: BLE001
            positions = []
        counts = self.db.counts()
        risk = self.db.aggregate_risk()
        equity = account.equity
        self._peak_equity = max(self._peak_equity, equity)
        dd = (self._peak_equity - equity) / self._peak_equity * 100 if self._peak_equity > 0 else 0.0
        active = sum(counts.get(s, 0) for s in ("PROPOSED", "APPROVED", "EXECUTING"))
        return {
            "account": account.as_dict(),
            "connected": self.broker.connected,
            "broker": self.broker.name,
            "trade_allowed": getattr(self.broker, "trade_allowed", lambda: None)(),
            "mode": settings.trading_mode,
            "live_enabled": settings.live_trading_enabled,
            "kill_switch": settings.kill_switch,
            "balance": account.balance,
            "equity": account.equity,
            "drawdown_pct": round(dd, 2),
            "open_positions": len(positions),
            "aggregate_risk": round(risk, 2),
            "risk_budget": round(max_risk_money(equity, settings.max_aggregate_risk_pct), 2),
            "active_signals": active,
            "pending_approvals": counts.get("PROPOSED", 0),
            "instruments": len(self._symbols),
            "timeframes": settings.timeframes().as_dict(),
            "trade_direction": settings.trade_direction,
            "breaker_blocks_enabled": settings.breaker_blocks_enabled,
            "auto_trading": self._auto_trading,
            "engine_running": self._background_running,
            "last_scan": self._last_scan,
            "last_error": self._last_error,
            "config_hash": self._config_hash,
            "uptime_seconds": int(time.time() - self._started_at) if self._started_at else 0,
            "simulated": self.broker.name == "sim",
            "sim_clock": self._sim_clock(),
            "sim_speed": round(3600.0 / max(settings.sim_bar_seconds, 0.25), 1)
                         if self.broker.name == "sim" else None,
            "sim_paused": bool(
                self.broker.name == "sim"
                and settings.sim_pause_on_pending
                and counts.get("PROPOSED", 0) > 0
            ),
        }

    def scanner(self) -> dict[str, Any]:
        settings = self.store.settings
        rows = []
        pending = self.db.list_signals("PROPOSED", 200)
        pending_symbols: dict[str, int] = {}
        for p in pending:
            pending_symbols[p["symbol"]] = pending_symbols.get(p["symbol"], 0) + 1

        for symbol in self._symbols:
            engine = self._engines.get(symbol)
            if engine is None:
                continue
            try:
                quote = self.broker.tick(symbol)
            except Exception:  # noqa: BLE001
                quote = None
            state = engine.state()
            ob = state["active_ob"]
            if state["bias"] == "NEUTRAL":
                status = "no_trend"
            elif pending_symbols.get(symbol, 0) > 0:
                status = "valid_setup"
            elif ob is None:
                status = "no_setup"
            elif ob["state"] == "FRESH":
                status = "waiting_retracement"
            elif ob["state"] == "TOUCHED":
                status = "waiting_confirmation"
            elif ob["state"] == "CONFIRMED":
                status = "valid_setup"
            else:
                status = "no_setup"
            rows.append({
                **state,
                "name": symbol,
                "price": quote.bid if quote else state.get("price"),
                "ask": quote.ask if quote else None,
                "spread_points": quote.spread_points if quote else None,
                "pending_signals": pending_symbols.get(symbol, 0),
                "status": status,
            })
        return {"rows": rows, "timeframes": settings.timeframes().as_dict(),
                "trade_direction": settings.trade_direction, "filters": [
            "bullish", "bearish", "no_trend", "valid_setup",
            "waiting_retracement", "waiting_confirmation", "no_setup",
        ]}

    def chart(self, symbol: str, timeframe: str | None = None,
              limit: int = 300) -> dict[str, Any]:
        engine = self._engines.get(symbol)
        timeframes = self.store.settings.timeframes()
        tf = (timeframe or timeframes.order_block).upper()
        if engine is None:
            return {"symbol": symbol, "candles": [], "overlays": {},
                    "timeframes": timeframes.as_dict(), "timeframe": tf}
        candles = engine.candles(tf, limit)
        state = engine.state()
        signals = [
            s for s in engine.signals if s.symbol == symbol
        ][-5:]
        return {
            "symbol": symbol,
            "timeframe": tf,
            "timeframes": timeframes.as_dict(),
            "candles": [
                {"time": b.time, "open": b.open, "high": b.high, "low": b.low,
                 "close": b.close} for b in candles
            ],
            "overlays": {
                "bias": state["bias"],
                "timeframes": state["timeframes"],
                "swings": state["swings"],
                "bos": state["ob_bos"],
                "trend_bos": state["trend_bos"],
                "order_blocks": [
                    ob.as_dict() | {"state": ob.state.value}
                    for ob in engine.obs[-12:]
                ],
                "active_ob": state["active_ob"],
            },
            "signals": [
                {
                    "time": s.engulf_bar.time, "direction": s.direction.value,
                    "entry": s.entry_ref, "stop": s.stop_loss, "target": s.take_profit,
                } for s in signals
            ],
        }

    # ------------------------------------------------------------------
    # Instrument selection
    # ------------------------------------------------------------------
    def instruments(self) -> dict[str, Any]:
        settings = self.store.settings
        if not self._discovered:
            self._refresh_symbols()
        live = [normalize_signal(r) for r in self.db.list_signals("CLOSED", 10_000)]
        live_by = metrics.by_instrument(live)
        bt_rows, bt_run = self._backtest_rows()
        bt_by = metrics.by_instrument(bt_rows)
        oos_by: dict[str, dict[str, Any]] = {}
        if bt_run:
            oos = (bt_run.get("summary") or {}).get("out_of_sample") or {}
            if oos.get("ok"):
                for name, b in ((oos.get("out_of_sample") or {}).get("by_symbol") or {}).items():
                    oos_by[name] = {
                        "trades": b.get("trades", 0),
                        "expectancy_r": b.get("avg_r", 0.0),
                        "win_rate": b.get("win_rate", 0.0),
                        "profit_factor": b.get("profit_factor"),
                        "net": b.get("net", 0.0),
                    }

        if settings.symbols_configured:
            selected = set(settings.monitored_symbols)
        else:
            selected = set(self._discovered)

        names = sorted(self._discovered)
        if settings.symbols_configured:
            names += sorted(n for n in settings.monitored_symbols if n not in self._discovered)

        rows = []
        for name in names:
            spec = self._discovered.get(name)
            stats = live_by.get(name) or metrics.performance([])
            bt_stats = bt_by.get(name) or metrics.performance([])
            rec = recommend.classify(
                stats, min_sample=settings.min_sample_trades,
                oos_stats=oos_by.get(name),
            )
            rows.append({
                "symbol": name,
                "name": name,
                "mt5_symbol": name,
                "category": (_category_from_path(spec.path)
                             if (spec and spec.path) else _instrument_category(name)),
                "discovered": spec is not None,
                "available": spec is not None and self.broker.connected,
                "selected": name in selected,
                "stats": stats,
                "backtest": bt_stats,
                "recommendation": rec.classification,
                "reasons": rec.reasons,
            })
        return {
            "instruments": rows,
            "selected_count": sum(1 for r in rows if r["selected"]),
            "discovered_count": len(self._discovered),
            "configured": settings.symbols_configured,
            "min_sample": settings.min_sample_trades,
            "backtest_run": bt_run.get("id") if bt_run else None,
        }

    def update_instrument_selection(self, symbols: list[str], configured: bool,
                                    actor: str) -> dict[str, Any]:
        if not self._discovered:
            self._refresh_symbols()
        settings = self.store.settings
        if configured:
            known = set(self._discovered) | set(settings.monitored_symbols)
            unknown = sorted(set(symbols) - known)
            if unknown:
                raise ConfigError(f"unknown instrument(s): {unknown}")
            self.store.update({
                "monitored_symbols": sorted(dict.fromkeys(symbols)),
                "symbols_configured": True,
            }, actor=actor)
        else:
            self.store.update({"symbols_configured": False}, actor=actor)
        return self.instruments()

    # ------------------------------------------------------------------
    # Analytics
    # ------------------------------------------------------------------
    def _backtest_rows(self, run_id: str | None = None
                       ) -> tuple[list[dict[str, Any]], dict[str, Any] | None]:
        run: dict[str, Any] | None = None
        if run_id:
            run = self.db.get_backtest(run_id)
        else:
            recent = self.db.list_backtests(limit=1)
            if recent:
                run = self.db.get_backtest(recent[0]["id"])
        if run is None:
            return [], None
        rows = [normalize_backtest_trade(t) for t in (run.get("trades") or [])]
        return rows, run

    def trade_rows(self, source: str = "live",
                   run_id: str | None = None) -> list[dict[str, Any]]:
        if source == "backtest":
            return self._backtest_rows(run_id)[0]
        return [normalize_signal(r) for r in self.db.list_signals("CLOSED", 10_000)]

    def analytics(self, source: str = "live", run_id: str | None = None) -> dict[str, Any]:
        settings = self.store.settings
        if source == "backtest":
            rows, run = self._backtest_rows(run_id)
        else:
            rows, run = self.trade_rows("live"), None
        initial = 0.0
        if run:
            initial = float((run.get("params") or {}).get("initial_balance") or 0.0)
        data = metrics.aggregate(rows, min_sample=settings.min_sample_trades,
                                 initial_balance=initial)
        data["losses"] = summarize_losses(rows)
        data["recommendations"] = recommend.classify_many(
            data["by_instrument"], min_sample=settings.min_sample_trades)
        data["source"] = source
        data["min_sample"] = settings.min_sample_trades
        data["run"] = None if run is None else {
            "id": run.get("id"), "created_at": run.get("created_at"),
            "params": run.get("params"), "summary": run.get("summary"),
        }
        return data

    def loss_analysis(self, source: str = "live",
                      run_id: str | None = None) -> dict[str, Any]:
        rows = self.trade_rows(source, run_id)
        return summarize_losses(rows) | {"source": source}

    def trade_detail(self, signal_id: str) -> dict[str, Any] | None:
        row = self.db.get(signal_id)
        if row is None:
            return None
        trade = normalize_signal(row)
        trade["classifications"] = classify_loss(trade)
        trade["record"] = row
        return trade

    def trade_chart(self, signal_id: str, limit: int = 600) -> dict[str, Any]:
        row = self.db.get(signal_id)
        if row is None:
            return {"available": False, "reason": "trade not found"}
        engine = self._engines.get(row["symbol"])
        if engine is None or not engine.bars:
            return {"available": False,
                    "reason": "instrument is not currently monitored or has no loaded history"}
        payload = row.get("payload") or {}
        anchors = [
            (payload.get("meta") or {}).get("signal_time"),
            (payload.get("confirmation") or {}).get("rejection", {}).get("time"),
            (payload.get("confirmation") or {}).get("engulfing", {}).get("time"),
        ]
        epoch = None
        for value in anchors:
            when = metrics.parse_time(value)
            if when is not None:
                epoch = int(when.timestamp())
                break
        bars = engine.bars
        if epoch is None:
            epoch = bars[-1].time
        index = next((i for i, b in enumerate(bars) if b.time >= epoch), None)
        if index is None:
            return {"available": False,
                    "reason": "trade is older than the loaded candle history"}
        half = max(20, limit // 2)
        window = bars[max(0, index - half): index + half]
        if not window:
            return {"available": False, "reason": "no candles around this trade"}
        ob = payload.get("ob") or {}
        confirmation = payload.get("confirmation") or {}
        return {
            "available": True,
            "symbol": row["symbol"],
            "timeframe": "M5",
            "candles": [
                {"time": b.time, "open": b.open, "high": b.high, "low": b.low, "close": b.close}
                for b in window
            ],
            "markers": {
                "direction": row["direction"],
                "ob_low": ob.get("low"), "ob_high": ob.get("high"),
                "rejection_time": (confirmation.get("rejection") or {}).get("time"),
                "engulf_time": (confirmation.get("engulfing") or {}).get("time"),
                "entry": row.get("entry"), "sl": row.get("sl"), "tp": row.get("tp"),
                "exit": row.get("close_price"), "exit_reason": row.get("close_reason"),
            },
        }

    def compare_backtests(self, ids: list[str]) -> dict[str, Any]:
        runs = []
        for run_id in ids[:4]:
            run = self.db.get_backtest(run_id)
            if run:
                runs.append(run)
        keys = ("net_profit", "trades", "win_rate", "profit_factor",
                "expectancy_r", "max_drawdown", "max_drawdown_pct", "return_pct")
        table = {
            key: [{"id": r["id"], "value": (r.get("summary") or {}).get(key)}
                  for r in runs]
            for key in keys
        }
        table["trade_direction"] = [
            {"id": r["id"],
             "value": ((r.get("params") or {}).get("trade_direction")
                       or (r.get("summary") or {}).get("trade_direction"))}
            for r in runs
        ]
        return {"runs": [{"id": r["id"], "created_at": r["created_at"],
                          "summary": r.get("summary"),
                          "timeframes": ((r.get("params") or {}).get("timeframes")
                                         or (r.get("summary") or {}).get("timeframes")),
                          "trade_direction": ((r.get("params") or {}).get("trade_direction")
                                              or (r.get("summary") or {}).get("trade_direction"))}
                         for r in runs],
                "metrics": table}

    def backtest_export(self, run_id: str, fmt: str = "json") -> dict[str, Any] | None:
        run = self.db.get_backtest(run_id)
        if run is None:
            return None
        if fmt.lower() == "csv":
            return {"content": exports.backtest_csv(run), "media_type": "text/csv",
                    "filename": f"backtest-{run_id}.csv"}
        return {"content": exports.backtest_json(run), "media_type": "application/json",
                "filename": f"backtest-{run_id}.json"}

    def _sim_clock(self) -> int | None:
        if self.broker.name != "sim":
            return None
        try:
            first = next(iter(self._engines.values()), None)
            if first and first.bars:
                return first.bars[-1].time + 300
        except Exception:  # noqa: BLE001
            return None
        return None

    def daily_summary(self, hours: int = 24) -> str:
        """Plain-text performance digest for Telegram."""
        settings = self.store.settings
        rows = self.db.closed_since(hours)
        net = sum(float(r.get("pnl") or 0.0) for r in rows)
        wins = [r for r in rows if (r.get("pnl") or 0) > 0]
        losses = [r for r in rows if (r.get("pnl") or 0) <= 0]
        try:
            account = self.broker.account()
            equity, balance = account.equity, account.balance
        except Exception:  # noqa: BLE001
            equity = balance = 0.0
        counts = self.db.counts()
        win_rate = (100.0 * len(wins) / len(rows)) if rows else 0.0
        lines = [
            "📊 DAILY SUMMARY",
            f"Period: last {hours}h",
            "",
            f"Trades closed: {len(rows)} ({len(wins)}W / {len(losses)}L)",
            f"Win rate: {win_rate:.1f}%",
            f"Net P/L: ${net:+.2f}",
            f"Balance: ${balance:.2f} · Equity: ${equity:.2f}",
            "",
            f"Open positions: {counts.get('OPEN', 0)}",
            f"Pending approvals: {counts.get('PROPOSED', 0)}",
            f"Aggregate risk: ${self.db.aggregate_risk():.2f}",
            f"Kill switch: {'ON' if settings.kill_switch else 'off'}",
        ]
        if rows:
            lines.append("")
            lines.append("Recent closes:")
            for r in rows[-5:]:
                lines.append(
                    f"· {r['symbol']} {r['direction']} "
                    f"{float(r.get('pnl') or 0):+.2f} ({r.get('close_reason') or '—'})"
                )
        return "\n".join(lines)

    # ------------------------------------------------------------------
    # Backtesting
    # ------------------------------------------------------------------
    async def run_backtest_async(self, symbols: list[str] | None = None,
                                 bars: int | None = None,
                                 initial_balance: float | None = None,
                                 commission_per_lot: float | None = None,
                                 slippage_points: float | None = None,
                                 oos_ratio: float = 0.0,
                                 walk_forward_folds: int = 0) -> dict[str, Any]:
        settings = self.store.settings
        chosen = symbols or self._symbols
        count = bars or settings.history_bars
        data_holder: dict[str, Any] = {}

        def load() -> None:
            data = {}
            for symbol in chosen:
                if symbol not in self._specs:
                    continue
                series = self.broker.rates(symbol, "M5", count)
                if series:
                    data[symbol] = series
            data_holder["data"] = data

        import asyncio
        await asyncio.to_thread(load)
        data = data_holder.get("data", {})
        if not data:
            return {"ok": False, "message": "no historical data available"}

        try:
            account = self.broker.account()
            balance = initial_balance or account.balance
        except Exception:  # noqa: BLE001
            balance = initial_balance or 10000.0

        commission = (settings.commission_per_lot if commission_per_lot is None
                      else commission_per_lot)
        slippage = settings.slippage_points if slippage_points is None else slippage_points
        result = await asyncio.to_thread(
            run_backtest,
            params=settings.strategy_params(),
            risk=settings.risk_params(),
            specs={s: self._specs[s] for s in data if s in self._specs},
            data=data,
            initial_balance=balance,
            commission_per_lot=commission,
            slippage_points=slippage,
            oos_ratio=oos_ratio,
            walk_forward_folds=walk_forward_folds,
        )
        params = {
            "symbols": list(data), "bars": {s: len(b) for s, b in data.items()},
            "initial_balance": balance, "risk_pct": settings.risk_per_trade_pct,
            "min_rr": settings.min_rr, "atr_sl_mult": settings.atr_sl_mult,
            "atr_vol_filter_enabled": settings.atr_vol_filter_enabled,
            "atr_sl_buffer_enabled": settings.atr_sl_buffer_enabled,
            "commission_per_lot": commission, "slippage_points": slippage,
            "oos_ratio": oos_ratio, "walk_forward_folds": walk_forward_folds,
            "timeframes": settings.timeframes().as_dict(),
            "trade_direction": settings.trade_direction,
            "breaker_blocks_enabled": settings.breaker_blocks_enabled,
            "engine_version": "2.0",
            "config_hash": settings.config_hash(),
        }
        self.db.save_backtest(result["id"], params, _stored_summary(result["summary"]),
                              result["trades"])
        self.db.audit("backtest_completed", detail={
            "id": result["id"], "symbols": len(data), "trades": result["summary"]["trades"],
        })
        return {"ok": True, **result}

    # ------------------------------------------------------------------
    # Notifications
    # ------------------------------------------------------------------
    async def _notify_proposal(self, proposal: dict[str, Any]) -> None:
        try:
            await self.notifier.send_proposal(proposal)
        except Exception:  # noqa: BLE001
            log.exception("telegram proposal notification failed")

    def _timeframe_label(self, payload: dict[str, Any]) -> str:
        tf = payload.get("timeframes") or self.store.settings.timeframes().as_dict()
        arrow = tf.get("arrow") or (
            f"{tf.get('trend', '?')} → {tf.get('order_block', '?')} → {tf.get('entry', '?')}")
        return f"Config {tf.get('config', self.store.settings.timeframe_config)} · {arrow}"

    def _confirmation_from(self, source: dict[str, Any]) -> str:
        confirmation = source.get("confirmation") or {}
        value = confirmation.get("type") if isinstance(confirmation, dict) else None
        return _confirmation_label(value or source.get("entry_path"))

    async def _notify_auto_started(self, payload: dict[str, Any]) -> None:
        """Immediate opportunity notification while automatic execution starts."""
        text = "\n".join([
            "🤖 AUTO TRADE — EXECUTION IN PROGRESS",
            "",
            f"Instrument: {payload.get('symbol')}",
            f"Direction: {_direction_label(payload.get('direction'))}",
            f"Signal entry: {_fmt_price(payload.get('entry'))}",
            f"Stop loss: {_fmt_price(payload.get('stop_loss'))}",
            f"Take profit: {_fmt_price(payload.get('take_profit'))}",
            f"Volume: {_fmt_number(payload.get('volume'))}",
            (f"Estimated risk: ${_fmt_money(payload.get('risk_money'))} "
             f"({_fmt_number(payload.get('risk_pct'))}%)"),
            f"R:R: {_fmt_number(payload.get('rr'))}",
            f"Timeframes: {self._timeframe_label(payload)}",
            f"Confirmation: {self._confirmation_from(payload)}",
            "Status: automatic execution in progress — no approval required",
            f"ID: {str(payload.get('id') or '')[:8]}",
        ])
        await self._notify_message(text)

    async def _notify_execution(self, payload: dict[str, Any], result: dict[str, Any]) -> None:
        """Automatic-execution result (never shows approval buttons)."""
        ok = bool(result.get("ok"))
        status = str(result.get("status") or ("SUCCESSFUL" if ok else "FAILED"))
        ticket = result.get("ticket")
        retcode = result.get("retcode")
        actual = result.get("entry")
        volume = result.get("volume") if ok else 0.0
        risk_money = result.get("risk_money") or payload.get("risk_money")
        emoji = {"SUCCESSFUL": "✅", "PARTIALLY FILLED": "⚠️"}.get(status, "❌")
        lines = [
            f"{emoji} AUTO TRADE — {status}",
            "",
            f"Instrument: {payload.get('symbol')}",
            f"Direction: {_direction_label(payload.get('direction'))}",
            f"Signal entry: {_fmt_price(payload.get('entry'))}",
            f"Execution price: {_fmt_price(actual) if ok else 'not filled'}",
            f"Stop loss: {_fmt_price(payload.get('stop_loss'))}",
            f"Take profit: {_fmt_price(payload.get('take_profit'))}",
            f"Executed volume: {_fmt_number(volume) if ok else '0.00'}",
            (f"Estimated risk: ${_fmt_money(risk_money)} "
             f"({_fmt_number(payload.get('risk_pct'))}%)"),
            f"Timeframes: {self._timeframe_label(payload)}",
            f"Confirmation: {self._confirmation_from(payload)}",
            f"Status: {status}",
        ]
        if ticket is not None:
            lines.append(f"MT5 order: #{ticket}")
        if retcode is not None:
            lines.append(f"MT5 retcode: {retcode}")
        if not ok:
            lines.append(f"Reason: {result.get('message') or 'validation failed'}")
        await self._notify_message("\n".join(lines))

    async def _notify_rejection(self, raw: RawSignal, reason: str,
                                rr: float | None = None) -> None:
        """Report a detected opportunity that failed risk/validation checks."""
        lines = [
            "⚠️ SIGNAL REJECTED",
            "",
            f"Instrument: {raw.symbol}",
            f"Direction: {_direction_label(raw.direction.value)}",
            f"Reason: {reason}",
        ]
        if rr is not None:
            lines.append(f"R:R: {_fmt_number(rr)}")
        lines.extend([
            f"Timeframes: {self._timeframe_label({'timeframes': raw.timeframes})}",
            f"Confirmation: {_confirmation_label(raw.entry_path)}",
            f"ID: {raw.ob.id}",
        ])
        await self._notify_message("\n".join(lines))

    async def _notify_message(self, text: str) -> None:
        try:
            await self.notifier.send_message(text)
        except Exception:  # noqa: BLE001
            log.exception("telegram notification failed")

    def _schedule_message(self, text: str) -> None:
        try:
            asyncio.get_running_loop().create_task(self._notify_message(text))
        except RuntimeError:
            pass


def _downsample(points: list[dict[str, Any]], limit: int = 400) -> list[dict[str, Any]]:
    if len(points) <= limit:
        return points
    step = len(points) / limit
    out = [points[int(i * step)] for i in range(limit)]
    out[-1] = points[-1]
    return out


def _stored_summary(summary: dict[str, Any]) -> dict[str, Any]:
    """Persist a compact summary; full curves are only needed for the live response."""
    stored = dict(summary)
    for key in ("equity_curve", "drawdown_curve"):
        if isinstance(stored.get(key), list):
            stored[key] = _downsample(stored[key])
    return stored


def _category_from_path(path: str) -> str:
    parts = [part for part in path.replace("/", "\\").split("\\") if part]
    return parts[0] if parts else ""


def _instrument_category(name: str) -> str:
    if "Boom" in name:
        return "Boom"
    if "Crash" in name:
        return "Crash"
    if "(1s)" in name:
        return "Volatility 1s"
    if name.startswith("Volatility"):
        return "Volatility"
    return "Synthetic"


def _bar_payload(bar) -> dict[str, Any]:
    return {
        "time": ts_iso(bar.time),
        "open": bar.open, "high": bar.high, "low": bar.low, "close": bar.close,
        "body": round(bar.body, 5), "range": round(bar.range, 5),
    }
