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

from backend.analytics.losses import summarize_losses
from backend.analytics.metrics import normalize_backtest_trade
from backend.backtesting.performance import summarize
from backend.config import RiskParams, StrategyParams
from backend.core.models import Bar, Direction, RawSignal, SymbolSpec
from backend.risk.position_sizing import size_position
from backend.strategy.engine import SymbolEngine
from backend.strategy.timeframes import resolve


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
    entry_requested: float = 0.0
    atr: float = 0.0
    bias: str = ""
    spread_points: float = 0.0
    point: float = 0.0
    ob_low: float = 0.0
    ob_high: float = 0.0
    ob_age_bars: int | None = None
    entry_path: str = ""
    penetration: float | None = None
    engulf_body: float | None = None
    rejection_body: float | None = None
    tp_source: str = ""
    ob_mitigated: bool = False
    mitigation_time: int | None = None
    mitigation_reason: str | None = None
    ob_structurally_invalidated: bool = False
    invalidated_time: int | None = None
    invalidated_reason: str | None = None
    commission: float = 0.0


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
        commission_per_lot: float = 0.0,
        slippage_points: float = 0.0,
    ) -> None:
        self.params = params
        self.risk = risk
        self.specs = specs
        self.initial_balance = initial_balance
        self.commission_per_lot = commission_per_lot
        self.slippage_points = slippage_points
        self.timeframes = resolve(getattr(params, "timeframe_config", "A"))
        self.trade_direction = getattr(params, "trade_direction", "BOTH")
        self.breaker_blocks_enabled = getattr(params, "breaker_blocks_enabled", False)

    def run(self, data: dict[str, list[Bar]], warmup_bars: int = 0,
            trade_window: tuple[int, int] | None = None) -> BacktestOutcome:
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
            if trade_window is not None and time > trade_window[1]:
                break
            engine = engines.get(symbol)
            spec = self.specs.get(symbol)
            if engine is None or spec is None:
                continue
            last_price[symbol] = bar.close

            if trade_window is not None and time < trade_window[0]:
                # Warm-up before the evaluated window: build indicators only.
                engine.on_bar(bar)
                continue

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
        last_time = int(events[-1][0]) if events else 0
        if trade_window is not None:
            last_time = min(last_time, trade_window[1])
        for symbol, pos in list(positions.items()):
            price = last_price.get(symbol, pos.entry)
            if pos.direction is Direction.BEAR:
                price += pos.spec.spread_points * pos.spec.point
            pnl = self._pnl(pos, price)
            equity += pnl
            trades.append(self._trade_record(pos, price, pnl, last_time, "EOD"))
            positions.pop(symbol, None)

        curve.append({"time": last_time, "equity": round(equity, 2)})
        for symbol in pending:
            funnel["skipped_existing"] += 1

        summary = summarize(trades, curve, self.initial_balance, funnel)
        summary["max_drawdown"] = round(max_dd, 2)
        summary["max_drawdown_pct"] = round(max_dd_pct, 2)
        summary["max_concurrent"] = max_concurrent
        summary["trade_window"] = list(trade_window) if trade_window else None
        summary["costs"] = {"commission_per_lot": self.commission_per_lot,
                           "slippage_points": self.slippage_points}
        summary["timeframes"] = self.timeframes.as_dict()
        summary["trade_direction"] = self.trade_direction
        summary["breaker_blocks_enabled"] = self.breaker_blocks_enabled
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
        slip = self.slippage_points * spec.point
        if raw.direction is Direction.BULL:
            entry = bar.open + spread + slip
            if entry <= raw.stop_loss or entry >= raw.take_profit:
                funnel["skipped_levels"] += 1
                return None
        else:
            entry = bar.open - slip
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
            entry_requested=raw.entry_ref, atr=raw.atr, bias=raw.bias.value,
            spread_points=spec.spread_points, point=spec.point,
            ob_low=raw.ob.low, ob_high=raw.ob.high,
            ob_age_bars=raw.meta.get("ob_age_bars"),
            entry_path=raw.entry_path,
            penetration=raw.meta.get("penetration"),
            engulf_body=raw.engulf_bar.body,
            rejection_body=raw.rejection_bar.body if raw.rejection_bar else None,
            tp_source=raw.tp_source,
            ob_mitigated=raw.ob.mitigated,
            mitigation_time=raw.ob.mitigation_time,
            mitigation_reason=raw.ob.mitigation_reason,
            ob_structurally_invalidated=raw.ob.structurally_invalidated,
            invalidated_time=raw.ob.invalidated_time,
            invalidated_reason=raw.ob.invalidated_reason,
            commission=self.commission_per_lot * sized.volume,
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

    def _gross_pnl(self, pos: OpenTrade, price: float) -> float:
        sign = 1 if pos.direction is Direction.BULL else -1
        return ((price - pos.entry) * sign / pos.spec.tick_size) * pos.spec.tick_value_loss * pos.volume

    def _pnl(self, pos: OpenTrade, price: float) -> float:
        return self._gross_pnl(pos, price) - pos.commission

    def _floating(self, pos: OpenTrade, price: float) -> float:
        return self._gross_pnl(pos, price)

    def _trade_record(self, pos: OpenTrade, price: float, pnl: float, time: int,
                      reason: str) -> dict[str, Any]:
        gross = self._gross_pnl(pos, price)
        return {
            "symbol": pos.symbol,
            "direction": pos.direction.value,
            "entry": round(pos.entry, 5),
            "entry_requested": round(pos.entry_requested, 5) if pos.entry_requested else None,
            "exit": round(price, 5),
            "sl": round(pos.sl, 5),
            "tp": round(pos.tp, 5),
            "volume": pos.volume,
            "risk_money": round(pos.risk_money, 2),
            "gross_pnl": round(gross, 2),
            "commission": round(pos.commission, 2),
            "pnl": round(pnl, 2),
            "r_multiple": round(pnl / pos.risk_money, 3) if pos.risk_money else 0.0,
            "rr": round(pos.rr, 2),
            "reason": reason,
            "entry_time": pos.entry_time,
            "exit_time": time,
            "duration_bars": max(0, (time - pos.entry_time) // 300),
            "ob_id": pos.ob_id,
            "regime": pos.regime,
            "bias": pos.bias,
            "atr": round(pos.atr, 5),
            "spread_points": pos.spread_points,
            "point": pos.point,
            "ob_low": pos.ob_low,
            "ob_high": pos.ob_high,
            "ob_age_bars": pos.ob_age_bars,
            "entry_path": pos.entry_path,
            "penetration": pos.penetration,
            "engulf_body": round(pos.engulf_body, 6) if pos.engulf_body else None,
            "rejection_body": round(pos.rejection_body, 6) if pos.rejection_body else None,
            "tp_source": pos.tp_source,
            "ob_mitigated": pos.ob_mitigated,
            "mitigation_time": pos.mitigation_time,
            "mitigation_reason": pos.mitigation_reason,
            "ob_structurally_invalidated": pos.ob_structurally_invalidated,
            "invalidated_time": pos.invalidated_time,
            "invalidated_reason": pos.invalidated_reason,
            "timeframes": self.timeframes.as_dict(),
            "trade_direction": self.trade_direction,
            "breaker_blocks_enabled": self.breaker_blocks_enabled,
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
    commission_per_lot: float = 0.0,
    slippage_points: float = 0.0,
    oos_ratio: float = 0.0,
    walk_forward_folds: int = 0,
) -> dict[str, Any]:
    backtester = Backtester(params, risk, specs, initial_balance,
                            commission_per_lot, slippage_points)
    outcome = backtester.run(data)
    summary = outcome.summary
    summary["loss_analysis"] = summarize_losses(
        [normalize_backtest_trade(t) for t in outcome.trades])
    summary["engine_version"] = "2.0"
    if oos_ratio and 0 < oos_ratio < 1:
        summary["out_of_sample"] = run_out_of_sample(
            backtester, data, ratio=oos_ratio)
    if walk_forward_folds and walk_forward_folds > 1:
        summary["walk_forward"] = run_walk_forward(
            backtester, data, folds=walk_forward_folds)
    return {
        "id": uuid.uuid4().hex[:12],
        "source": "backtest",
        "timeframes": backtester.timeframes.as_dict(),
        "trade_direction": backtester.trade_direction,
        "breaker_blocks_enabled": backtester.breaker_blocks_enabled,
        "summary": summary,
        "trades": outcome.trades,
    }


def _timeline(data: dict[str, list[Bar]]) -> list[int]:
    return sorted({bar.time for bars in data.values() for bar in bars})


def _slim(summary: dict[str, Any]) -> dict[str, Any]:
    """Drop bulky curves from nested segment summaries (kept at the top level)."""
    out = dict(summary)
    for key in ("equity_curve", "drawdown_curve", "daily", "weekly", "notes"):
        out.pop(key, None)
    return out


def run_out_of_sample(backtester: Backtester, data: dict[str, list[Bar]],
                      ratio: float = 0.3) -> dict[str, Any]:
    """Run the first part in-sample and the remainder out-of-sample.

    The OOS run warms its indicators on everything before the split, so no
    future candle is visible inside the evaluated window.
    """
    times = _timeline(data)
    if len(times) < 100:
        return {"ok": False, "message": "not enough bars for an out-of-sample split"}
    cutoff = times[int(len(times) * (1.0 - ratio))]
    in_sample = backtester.run(data, trade_window=(times[0], cutoff - 1))
    oos = backtester.run(data, trade_window=(cutoff, times[-1]))
    return {
        "ok": True,
        "ratio": ratio,
        "split_time": cutoff,
        "in_sample": _slim(in_sample.summary),
        "out_of_sample": _slim(oos.summary),
    }


def run_walk_forward(backtester: Backtester, data: dict[str, list[Bar]],
                     folds: int = 4, warmup_fraction: float = 0.2) -> dict[str, Any]:
    """Sequential rolling out-of-sample folds with a fixed strategy.

    No parameter optimization is performed: each fold is an independent
    out-of-sample evaluation with the warm-up of everything before it.
    """
    times = _timeline(data)
    start_index = int(len(times) * warmup_fraction)
    remaining = len(times) - start_index
    if folds < 2 or remaining < folds * 30:
        return {"ok": False, "message": "not enough bars for walk-forward folds"}
    fold_size = remaining // folds
    results: list[dict[str, Any]] = []
    all_trades: list[dict[str, Any]] = []
    for i in range(folds):
        i0 = start_index + i * fold_size
        i1 = (start_index + (i + 1) * fold_size - 1) if i < folds - 1 else len(times) - 1
        outcome = backtester.run(data, trade_window=(times[i0], times[i1]))
        results.append({
            "fold": i + 1,
            "start": times[i0],
            "end": times[i1],
            "summary": _slim(outcome.summary),
        })
        all_trades.extend(outcome.trades)

    equity = backtester.initial_balance
    curve = [{"time": None, "equity": round(equity, 2)}]
    for trade in sorted(all_trades, key=lambda t: t["exit_time"]):
        equity += trade["pnl"]
        curve.append({"time": trade["exit_time"], "equity": round(equity, 2)})
    aggregate = summarize(all_trades, curve, backtester.initial_balance, {})
    aggregate["loss_analysis"] = summarize_losses(
        [normalize_backtest_trade(t) for t in all_trades])
    return {"ok": True, "folds": results, "aggregate": _slim(aggregate)}
