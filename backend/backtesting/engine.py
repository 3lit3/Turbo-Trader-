"""Event-driven historical backtester.

Uses the *same* SymbolEngine as live scanning. Bars are processed strictly in
chronological order; signals execute at the next bar open. No swing, order
block, target or confirmation can use information that was not yet available
at that bar's close.
"""
from __future__ import annotations

import uuid
from dataclasses import dataclass
from typing import Any

from backend.backtesting.performance import summarize
from backend.config import RiskParams, StrategyParams
from backend.core.models import Bar, Direction, RawSignal, SymbolSpec
from backend.risk.position_sizing import size_position
from backend.strategy.engine import SymbolEngine


@dataclass
class OpenTrade:
    symbol: str
    direction: Direction
    entry: float
    sl: float
    tp: float
    volume: float
    risk_money: float
    entry_time: int
    ob_id: str
    regime: str
    rr: float
    spec: SymbolSpec


@dataclass
class BacktestOutcome:
    summary: dict[str, Any]
    trades: list[dict[str, Any]]


class Backtester:
    def __init__(
        self,
        params: StrategyParams,
        risk: RiskParams,
        specs: dict[str, SymbolSpec],
        initial_balance: float = 10000.0,
    ) -> None:
        self.params = params
        self.risk = risk
        self.specs = specs
        self.initial_balance = initial_balance

    def run(self, data: dict[str, list[Bar]], warmup_bars: int = 0) -> BacktestOutcome:
        engines = {
            symbol: SymbolEngine(symbol, self.params, self.specs.get(symbol))
            for symbol in data
        }
        positions: dict[str, OpenTrade] = {}
        pending: dict[str, RawSignal] = {}
        last_price: dict[str, float] = {}
        trades: list[dict[str, Any]] = []

        equity = self.initial_balance
        peak = equity
        max_dd = 0.0
        max_dd_pct = 0.0
        curve: list[dict[str, Any]] = [{"time": None, "equity": round(equity, 2)}]
        funnel = {
            "signals": 0, "taken": 0, "skipped_existing": 0, "skipped_rr": 0,
            "skipped_volume": 0, "skipped_exposure": 0, "skipped_levels": 0,
        }
        max_concurrent = 0

        events: list[tuple[int, str, Bar]] = [
            (bar.time, symbol, bar) for symbol, bars in data.items() for bar in bars
        ]
        events.sort(key=lambda item: (item[0], item[1]))

        for time, symbol, bar in events:
            engine = engines.get(symbol)
            spec = self.specs.get(symbol)
            if engine is None or spec is None:
                continue
            last_price[symbol] = bar.close

            # 1) Fill a signal generated on the previous bar, at this bar's open.
            signal = pending.pop(symbol, None)
            if signal is not None and symbol not in positions:
                trade = self._fill(signal, bar, spec, equity, positions, funnel)
                if trade is not None:
                    positions[symbol] = trade
                    max_concurrent = max(max_concurrent, len(positions))

            # 2) Manage the open position (SL evaluated before TP: conservative).
            pos = positions.get(symbol)
            if pos is not None:
                exit_info = self._check_exit(pos, bar, spec)
                if exit_info is not None:
                    price, reason = exit_info
                    pnl = self._pnl(pos, price)
                    equity += pnl
                    trades.append(self._trade_record(pos, price, pnl, time, reason))
                    positions.pop(symbol, None)

            # 3) Advance the strategy engine with the closed bar.
            signals = engine.on_bar(bar)

            unrealized = sum(
                self._floating(p, last_price.get(p.symbol, p.entry)) for p in positions.values()
            )
            mark = equity + unrealized
            curve.append({"time": time, "equity": round(mark, 2)})
            if mark > peak:
                peak = mark
            dd = peak - mark
            if dd > max_dd:
                max_dd = dd
                max_dd_pct = 100.0 * dd / peak if peak else 0.0

            # 4) Queue new signals for the next bar.
            for raw in signals:
                funnel["signals"] += 1
                if symbol in positions or symbol in pending:
                    funnel["skipped_existing"] += 1
                    continue
                pending[symbol] = raw

        # Close remaining positions at the final known price.
        for symbol, pos in list(positions.items()):
            price = last_price.get(symbol, pos.entry)
            if pos.direction is Direction.BEAR:
                price += pos.spec.spread_points * pos.spec.point
            pnl = self._pnl(pos, price)
            equity += pnl
            trades.append(self._trade_record(pos, price, pnl, int(events[-1][0]) if events else 0, "EOD"))
            positions.pop(symbol, None)

        curve.append({"time": events[-1][0] if events else None, "equity": round(equity, 2)})
        for symbol in pending:
            funnel["skipped_existing"] += 1

        summary = summarize(trades, curve, self.initial_balance, funnel)
        summary["max_drawdown"] = round(max_dd, 2)
        summary["max_drawdown_pct"] = round(max_dd_pct, 2)
        summary["max_concurrent"] = max_concurrent
        return BacktestOutcome(summary=summary, trades=trades)

    # ------------------------------------------------------------------
    def _fill(
        self,
        raw: RawSignal,
        bar: Bar,
        spec: SymbolSpec,
        equity: float,
        positions: dict[str, OpenTrade],
        funnel: dict[str, int],
    ) -> OpenTrade | None:
        spread = spec.spread_points * spec.point
        if raw.direction is Direction.BULL:
            entry = bar.open + spread
            if entry <= raw.stop_loss or entry >= raw.take_profit:
                funnel["skipped_levels"] += 1
                return None
        else:
            entry = bar.open
            if entry >= raw.stop_loss or entry <= raw.take_profit:
                funnel["skipped_levels"] += 1
                return None

        rr = self._rr(raw.direction, entry, raw.stop_loss, raw.take_profit)
        if rr < self.params.min_rr:
            funnel["skipped_rr"] += 1
            return None

        if len(positions) >= self.risk.max_concurrent_trades:
            funnel["skipped_exposure"] += 1
            return None

        new_risk_budget = equity * self.risk.risk_per_trade_pct / 100.0
        current_risk = sum(p.risk_money for p in positions.values())
        if current_risk + new_risk_budget > equity * self.risk.max_aggregate_risk_pct / 100.0 + 1e-6:
            funnel["skipped_exposure"] += 1
            return None

        sized = size_position(
            entry=entry, stop=raw.stop_loss, spec=spec, equity=equity,
            free_margin=equity, risk_pct=self.risk.risk_per_trade_pct,
            take_profit=raw.take_profit, min_free_margin_pct=0.0, leverage=1000,
        )
        if not sized.ok:
            funnel["skipped_volume"] += 1
            return None

        funnel["taken"] += 1
        return OpenTrade(
            symbol=raw.symbol, direction=raw.direction, entry=entry,
            sl=raw.stop_loss, tp=raw.take_profit, volume=sized.volume,
            risk_money=sized.risk_money, entry_time=bar.time, ob_id=raw.ob.id,
            regime=raw.regime.value, rr=rr, spec=spec,
        )

    def _check_exit(self, pos: OpenTrade, bar: Bar, spec: SymbolSpec) -> tuple[float, str] | None:
        spread = spec.spread_points * spec.point
        if pos.direction is Direction.BULL:
            if bar.low <= pos.sl:
                return pos.sl, "SL"
            if bar.high >= pos.tp:
                return pos.tp, "TP"
        else:
            if bar.high >= pos.sl:
                return pos.sl + spread, "SL"
            if bar.low <= pos.tp:
                return pos.tp + spread, "TP"
        return None

    def _pnl(self, pos: OpenTrade, price: float) -> float:
        sign = 1 if pos.direction is Direction.BULL else -1
        return ((price - pos.entry) * sign / pos.spec.tick_size) * pos.spec.tick_value_loss * pos.volume

    def _floating(self, pos: OpenTrade, price: float) -> float:
        return self._pnl(pos, price)

    def _trade_record(self, pos: OpenTrade, price: float, pnl: float, time: int,
                      reason: str) -> dict[str, Any]:
        return {
            "symbol": pos.symbol,
            "direction": pos.direction.value,
            "entry": round(pos.entry, 5),
            "exit": round(price, 5),
            "sl": round(pos.sl, 5),
            "tp": round(pos.tp, 5),
            "volume": pos.volume,
            "risk_money": round(pos.risk_money, 2),
            "pnl": round(pnl, 2),
            "r_multiple": round(pnl / pos.risk_money, 3) if pos.risk_money else 0.0,
            "rr": round(pos.rr, 2),
            "reason": reason,
            "entry_time": pos.entry_time,
            "exit_time": time,
            "duration_bars": max(0, (time - pos.entry_time) // 300),
            "ob_id": pos.ob_id,
            "regime": pos.regime,
        }

    @staticmethod
    def _rr(direction: Direction, entry: float, stop: float, target: float) -> float:
        if direction is Direction.BULL:
            risk, reward = entry - stop, target - entry
        else:
            risk, reward = stop - entry, entry - target
        return reward / risk if risk > 0 and reward > 0 else 0.0


def run_backtest(
    *,
    params: StrategyParams,
    risk: RiskParams,
    specs: dict[str, SymbolSpec],
    data: dict[str, list[Bar]],
    initial_balance: float = 10000.0,
) -> dict[str, Any]:
    outcome = Backtester(params, risk, specs, initial_balance).run(data)
    return {
        "id": uuid.uuid4().hex[:12],
        "summary": outcome.summary,
        "trades": outcome.trades,
    }
