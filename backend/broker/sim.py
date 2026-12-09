"""Deterministic simulated Deriv broker for demos, tests and UI development.

It produces closed H1 candles on a configurable wall-clock cadence, exposes
realistic per-symbol metadata, and fills simulated market orders with spread.
No network, no MT5 terminal and no real money.
"""
from __future__ import annotations

import hashlib
import math
import random
import re
import threading
import time
from collections import deque
from dataclasses import replace

from backend.broker.base import OrderResult
from backend.config import Settings
from backend.core.models import (
    AccountSnapshot,
    Bar,
    ClosedTrade,
    Direction,
    Position,
    Quote,
    SymbolSpec,
)

_BASE_PRICE = {10: 6200.0, 25: 320.0, 50: 260.0, 75: 98000.0, 90: 8400.0,
               100: 1500.0, 150: 1700.0, 250: 4200.0}
_SYMBOLS = (10, 25, 50, 75, 90, 100, 150, 250)


def _index_of(name: str) -> int:
    match = re.search(r"Volatility\s+(\d+)", name)
    return int(match.group(1)) if match else 75


def _seed_for(name: str, base: int) -> int:
    digest = hashlib.sha256(name.encode()).hexdigest()[:8]
    return (base + int(digest, 16)) % (2**32)


class _SimSeries:
    def __init__(self, symbol: str, seed: int, history: int, bar_open_time: int,
                 bar_seconds: int = 300) -> None:
        self.symbol = symbol
        self.name = symbol
        self.bar_seconds = bar_seconds
        self.rng = random.Random(_seed_for(symbol, seed))
        self.bars: deque[Bar] = deque(maxlen=20000)
        index = _index_of(symbol)
        self.price = _BASE_PRICE.get(index, 1000.0)
        # Volatility is calibrated per hour, then scaled to the bar length so
        # an M5 series has the same hourly character as the old H1 series.
        self.sigma_hourly = 0.0035 * math.sqrt(index / 75.0)
        self.sigma = self.sigma_hourly * math.sqrt(bar_seconds / 3600.0)
        self.drift = 0.0
        self.regime_target = 0.0
        self.regime_left = 0
        self.spec = SymbolSpec(
            symbol=symbol,
            name=symbol,
            path="Synthetics/Simulated",
            digits=2,
            point=0.01,
            tick_size=0.01,
            tick_value_loss=0.01,
            contract_size=1.0,
            volume_min=0.01,
            volume_step=0.01,
            volume_max=100.0,
            stops_level=0,
            spread_points=30.0,
            currency="USD",
            margin_rate=1.0 / 1000.0,
        )

        start = bar_open_time - (history - 1) * bar_seconds
        for i in range(history):
            self._append(start + i * bar_seconds)

    # ------------------------------------------------------------------
    def _append(self, ts: int) -> Bar:
        rng = self.rng
        scale_bars = 3600.0 / self.bar_seconds
        if self.regime_left <= 0:
            self.regime_left = int(rng.randint(120, 420) * scale_bars)
            self.regime_target = rng.gauss(0.0, 0.0011)
        self.regime_left -= 1
        # Drift is an hourly process; update it in hour-equivalent steps and
        # convert the hourly return to this bar's length.
        decay = 0.97 ** (1.0 / scale_bars)
        self.drift = (decay * self.drift + (1.0 - decay) * self.regime_target
                      + rng.gauss(0.0, 0.00015 / math.sqrt(scale_bars)))
        sigma = self.sigma * (0.6 + 0.8 * rng.random())
        ret = self.drift / scale_bars + sigma * rng.gauss(0.0, 1.0)

        open_price = self.price
        close_price = open_price * math.exp(ret)
        scale = max(1e-9, sigma * 0.38 * close_price)
        upper = abs(rng.gauss(0.0, scale))
        lower = abs(rng.gauss(0.0, scale))
        # Occasional liquidity sweep / long wick keeps the simulator from being
        # unrealistically symmetric (and keeps rejection patterns possible).
        if rng.random() < 0.10:
            if rng.random() < 0.5:
                upper *= rng.uniform(1.5, 3.0)
            else:
                lower *= rng.uniform(1.5, 3.0)
        high = max(open_price, close_price) + upper
        low = min(open_price, close_price) - lower
        low = max(0.01, low)
        self.price = round(close_price, 2)

        spread = self.spec.spread_points * (1.0 + 0.6 * rng.random())
        bar = Bar(
            time=ts,
            open=round(open_price, 2),
            high=round(max(high, open_price, close_price), 2),
            low=round(min(low, open_price, close_price), 2),
            close=self.price,
            tick_volume=rng.randint(80, 400),
            spread=int(round(spread)),
        )
        self.bars.append(bar)
        return bar

    def next_bar(self) -> Bar:
        ts = (self.bars[-1].time if self.bars else int(time.time())) + self.bar_seconds
        return self._append(ts)


class SimBroker:
    name = "sim"
    connected = True

    def __init__(self, settings: Settings, start_time: int | None = None) -> None:
        self.settings = settings
        self._lock = threading.RLock()
        now = int(time.time()) if start_time is None else int(start_time)
        bar_open = now - (now % 300)
        self._series: dict[str, _SimSeries] = {}
        for index in _SYMBOLS:
            for suffix in ("", " (1s)"):
                if suffix and not settings.include_1s:
                    continue
                name = f"Volatility {index}{suffix} Index"
                self._series[name] = _SimSeries(
                    name, settings.sim_seed, settings.sim_history_bars, bar_open,
                    bar_seconds=300)

        self.balance = 10000.0
        self.currency = "USD"
        self.leverage = 1000
        self._positions: dict[int, Position] = {}
        self._closed: dict[int, ClosedTrade] = {}
        self._ticket = 500000
        self._last_advance = time.monotonic()
        self._pending_bars: list[str] = []

    # ------------------------------------------------------------------
    def connect(self) -> bool:
        return True

    def shutdown(self) -> None:
        return None

    def symbols(self) -> list[SymbolSpec]:
        return [s.spec for s in self._series.values()]

    def spec(self, symbol: str) -> SymbolSpec | None:
        series = self._series.get(symbol)
        return series.spec if series else None

    def rates(self, symbol: str, timeframe: str, count: int) -> list[Bar]:
        with self._lock:
            series = self._series.get(symbol)
            if series is None:
                return []
            data = list(series.bars)
        tf = timeframe.upper()
        seconds = {"M5": 300, "M15": 900, "H1": 3600, "H4": 14400}.get(tf)
        if seconds and seconds > 300:
            per = seconds // 300
            groups: dict[int, list[Bar]] = {}
            for bar in data:
                groups.setdefault(bar.time - bar.time % seconds, []).append(bar)
            data = [self._merge(g) for g in groups.values() if len(g) >= per]
        return data[-count:]

    @staticmethod
    def _merge(chunk: list[Bar]) -> Bar:
        return Bar(
            time=chunk[0].time,
            open=chunk[0].open,
            high=max(b.high for b in chunk),
            low=min(b.low for b in chunk),
            close=chunk[-1].close,
            tick_volume=sum(b.tick_volume for b in chunk),
            spread=chunk[-1].spread,
        )

    def tick(self, symbol: str) -> Quote | None:
        with self._lock:
            series = self._series.get(symbol)
            if not series or not series.bars:
                return None
            bar = series.bars[-1]
            spread = bar.spread * series.spec.point
            bid = bar.close
            return Quote(symbol=symbol, bid=bid, ask=round(bid + spread, 2),
                         time=bar.time + series.bar_seconds, spread_points=float(bar.spread))

    def account(self) -> AccountSnapshot:
        with self._lock:
            floating = sum(self._floating(p) for p in self._positions.values())
            margin = sum(abs(p.entry) * 1.0 * p.volume / self.leverage
                         for p in self._positions.values())
            equity = self.balance + floating
            return AccountSnapshot(
                balance=round(self.balance, 2),
                equity=round(equity, 2),
                margin=round(margin, 2),
                free_margin=round(equity - margin, 2),
                currency=self.currency,
                leverage=self.leverage,
            )

    def _floating(self, pos: Position) -> float:
        series = self._series.get(pos.symbol)
        if not series or not series.bars:
            return 0.0
        price = series.bars[-1].close
        direction = 1 if pos.direction is Direction.BULL else -1
        return (price - pos.entry) * direction / series.spec.tick_size * series.spec.tick_value_loss * pos.volume

    # ------------------------------------------------------------------
    def place_market(self, *, signal_id: str, symbol: str, direction: Direction,
                     volume: float, stop_loss: float, take_profit: float,
                     comment: str = "") -> OrderResult:
        with self._lock:
            series = self._series.get(symbol)
            if series is None or not series.bars:
                return OrderResult(False, message="unknown symbol")
            quote = self.tick(symbol)
            assert quote is not None
            price = quote.ask if direction is Direction.BULL else quote.bid
            margin = abs(price) * volume / self.leverage
            acct = self.account()
            if margin > acct.free_margin:
                return OrderResult(False, message="not enough free margin", retcode=10019)
            if volume < series.spec.volume_min:
                return OrderResult(False, message="volume below minimum", retcode=10014)
            if direction is Direction.BULL:
                if not (stop_loss < price < take_profit):
                    return OrderResult(False, message="invalid SL/TP")
            else:
                if not (take_profit < price < stop_loss):
                    return OrderResult(False, message="invalid SL/TP")

            self._ticket += 1
            ticket = self._ticket
            self._positions[ticket] = Position(
                ticket=ticket, symbol=symbol, direction=direction, volume=volume,
                entry=price, sl=stop_loss, tp=take_profit,
                open_time=int(time.time()), comment=comment[:31], magic=20261206,
            )
            return OrderResult(True, ticket=ticket, price=price, message="filled", retcode=10009)

    def positions(self) -> list[Position]:
        with self._lock:
            out = []
            for pos in self._positions.values():
                copy = replace(pos)
                series = self._series.get(pos.symbol)
                if series and series.bars:
                    copy.current_price = series.bars[-1].close
                copy.profit = round(self._floating(pos), 2)
                out.append(copy)
            return out

    def close_position(self, ticket: int) -> OrderResult:
        with self._lock:
            pos = self._positions.get(ticket)
            if pos is None:
                return OrderResult(False, message="position not found", retcode=10013)
            quote = self.tick(pos.symbol)
            if quote is None:
                return OrderResult(False, message="no quote")
            price = quote.bid if pos.direction is Direction.BULL else quote.ask
            self._settle(pos, price, "manual")
            return OrderResult(True, ticket=ticket, price=price, message="closed", retcode=10009)

    def closed_trade(self, ticket: int) -> ClosedTrade | None:
        with self._lock:
            return self._closed.get(ticket)

    def _settle(self, pos: Position, price: float, reason: str) -> None:
        series = self._series[pos.symbol]
        direction = 1 if pos.direction is Direction.BULL else -1
        pnl = (price - pos.entry) * direction / series.spec.tick_size * series.spec.tick_value_loss * pos.volume
        self.balance += pnl
        self._closed[pos.ticket] = ClosedTrade(
            ticket=pos.ticket, symbol=pos.symbol, direction=pos.direction,
            volume=pos.volume, entry=pos.entry, exit_price=price, pnl=round(pnl, 2),
            reason=reason, close_time=int(time.time()),
        )
        self._positions.pop(pos.ticket, None)

    def resync_clock(self) -> None:
        """Drop accumulated time without generating bars (used while paused)."""
        with self._lock:
            self._last_advance = time.monotonic()

    def advance(self) -> list[str]:
        """Generate M5 bars at the configured demo cadence.

        ``sim_bar_seconds`` keeps its user-facing meaning: seconds per simulated
        hour, so the clock speed is unchanged (default 3s = 1200x).
        """
        with self._lock:
            now = time.monotonic()
            elapsed = now - self._last_advance
            interval = max(0.01, self.settings.sim_bar_seconds / 12.0)
            steps = min(60, int(elapsed // interval))
            if steps <= 0:
                return []
            self._last_advance += steps * interval
            touched: list[str] = []
            for _ in range(steps):
                for symbol, series in self._series.items():
                    bar = series.next_bar()
                    self._check_bar(symbol, bar)
                    touched.append(symbol)
            return sorted(set(touched))

    def _check_bar(self, symbol: str, bar: Bar) -> None:
        for ticket, pos in list(self._positions.items()):
            if pos.symbol != symbol:
                continue
            if pos.direction is Direction.BULL:
                if bar.low <= pos.sl:
                    self._settle(pos, pos.sl, "SL")
                elif bar.high >= pos.tp:
                    self._settle(pos, pos.tp, "TP")
            else:
                if bar.high >= pos.sl:
                    self._settle(pos, pos.sl, "SL")
                elif bar.low <= pos.tp:
                    self._settle(pos, pos.tp, "TP")
