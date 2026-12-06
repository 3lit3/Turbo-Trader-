"""Deterministic per-symbol strategy engine.

Timeframes (all derived from one closed M5 stream):

* **H1**  - trend identification (:class:`MarketStructure` bias).
* **M15** - order-block identification, invalidation and expiry.
* **M5**  - entry confirmation (rejection + engulfing).

The engine is fed one *closed* M5 bar at a time and is the single source of
truth for both the live scanner and the historical backtester. It never looks
at future bars: swings are only usable after ``k`` confirming closes, targets
only use confirmed H1 swings, and every signal is emitted on the confirmation
bar's close.
"""
from __future__ import annotations

from collections import defaultdict
from collections.abc import Sequence

from backend.config import StrategyParams
from backend.core.models import (
    Bar,
    Bias,
    Direction,
    OBState,
    OrderBlock,
    RawSignal,
    Swing,
    SymbolSpec,
    VolatilityRegime,
)
from backend.indicators.atr import ATR
from backend.strategy.order_blocks import OBDetection
from backend.strategy.patterns import (
    is_engulfing,
    is_rejection,
    volatility_allowed,
    volatility_regime,
)
from backend.strategy.structure import MarketStructure

M5_SECONDS = 5 * 60
M15_SECONDS = 15 * 60
H1_SECONDS = 60 * 60


class _TimeframeAggregator:
    """Merge closed base bars into a higher timeframe, emitting only complete candles."""

    def __init__(self, seconds: int, expected: int) -> None:
        self.seconds = seconds
        self.expected = expected
        self._bucket: int | None = None
        self._bars: list[Bar] = []

    def feed(self, bar: Bar) -> Bar | None:
        bucket = bar.time - bar.time % self.seconds
        if self._bucket is None:
            self._bucket = bucket
        if bucket != self._bucket:
            merged = self._merge(self._bars) if self._bars else None
            self._bucket = bucket
            self._bars = [bar]
            return merged
        self._bars.append(bar)
        if len(self._bars) >= self.expected:
            merged = self._merge(self._bars)
            self._bars = []
            return merged
        return None

    @staticmethod
    def _merge(chunk: Sequence[Bar]) -> Bar:
        return Bar(
            time=chunk[0].time,
            open=chunk[0].open,
            high=max(b.high for b in chunk),
            low=min(b.low for b in chunk),
            close=chunk[-1].close,
            tick_volume=sum(b.tick_volume for b in chunk),
            spread=chunk[-1].spread,
        )


def select_swing_target(
    direction: Direction,
    entry: float,
    stop: float,
    highs: Sequence[Swing],
    lows: Sequence[Swing],
    min_rr: float,
) -> tuple[float, str, float] | None:
    """Most recent confirmed swing on the correct side of entry, if RR allows.

    Only swings already confirmed by the tracker are passed in, so no future
    candle can influence the target.
    """
    if direction is Direction.BULL:
        risk = entry - stop
        swing = next((s for s in reversed(highs) if s.price > entry), None)
        source = "h1_swing_high"
    else:
        risk = stop - entry
        swing = next((s for s in reversed(lows) if s.price < entry), None)
        source = "h1_swing_low"

    if swing is None or risk <= 0:
        return None
    reward = (swing.price - entry) if direction is Direction.BULL else (entry - swing.price)
    if reward <= 0:
        return None
    rr = reward / risk
    if rr < min_rr:
        return None
    return swing.price, source, rr


class SymbolEngine:
    def __init__(self, symbol: str, params: StrategyParams, spec: SymbolSpec | None = None) -> None:
        self.symbol = symbol
        self.params = params
        self.spec = spec

        # Base M5 stream.
        self.bars: list[Bar] = []
        self.m5_atr = ATR(params.atr_period)

        # M15 stream: order blocks.
        self.m15_bars: list[Bar] = []
        self.m15_atr = ATR(params.atr_period)
        self.m15_structure = MarketStructure(params.swing_k_m15, params.break_buffer_atr)

        # H1 stream: trend + target swings.
        self.h1_bars: list[Bar] = []
        self.h1_atr = ATR(params.atr_period)
        self.h1_structure = MarketStructure(params.swing_k_h1, params.break_buffer_atr)

        self._m15_agg = _TimeframeAggregator(M15_SECONDS, M15_SECONDS // M5_SECONDS)
        self._h1_agg = _TimeframeAggregator(H1_SECONDS, H1_SECONDS // M5_SECONDS)

        self.obs: list[OrderBlock] = []
        self.signals: list[RawSignal] = []
        self.stats: dict[str, int] = defaultdict(int)

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------
    def on_bar(self, bar: Bar) -> list[RawSignal]:
        if self.bars and bar.time <= self.bars[-1].time:
            return []
        self.bars.append(bar)
        idx = len(self.bars) - 1
        self.m5_atr.update(bar)

        # Higher timeframes are processed before M5 interaction on the same
        # close, so a zone invalidated by the completed M15 candle can never
        # produce a signal from that same bar.
        h1_bar = self._h1_agg.feed(bar)
        if h1_bar is not None:
            self._on_h1(h1_bar)
        m15_bar = self._m15_agg.feed(bar)
        if m15_bar is not None:
            self._on_m15(m15_bar, idx)

        emitted = self._manage_obs_m5(idx, bar)
        if emitted:
            self.signals.extend(emitted)
        return emitted

    def _on_h1(self, bar: Bar) -> None:
        self.h1_bars.append(bar)
        atr = self.h1_atr.update(bar)
        self.h1_structure.on_bar(self.h1_bars, atr, len(self.h1_bars) - 1)

    def _on_m15(self, bar: Bar, m5_index: int) -> None:
        self.m15_bars.append(bar)
        idx = len(self.m15_bars) - 1
        atr = self.m15_atr.update(bar)
        events = self.m15_structure.on_bar(self.m15_bars, atr, idx)
        self._manage_obs_m15(idx, bar)
        if atr is None or atr <= 0:
            return
        for event in events:
            if event.kind == "BOS":
                self._maybe_create_ob(event.index, event.direction, atr, event.time, m5_index)

    # ------------------------------------------------------------------
    # Order blocks
    # ------------------------------------------------------------------
    def _maybe_create_ob(self, bos_index: int, direction: Direction, atr: float,
                         bos_time: int, m5_index: int) -> None:
        params = self.params
        if params.require_with_trend and self.h1_structure.bias.value != direction.value:
            return
        ob_index = OBDetection.find_ob_bar(
            self.m15_bars, bos_index, direction, params, atr)
        if ob_index is None:
            return
        ob = OBDetection.build(
            self.symbol, self.m15_bars, ob_index, bos_index, direction, params, bos_time)
        if any(existing.id == ob.id for existing in self.obs):
            return
        ob.meta["born_m5_index"] = m5_index
        ob.meta["tf"] = "M15"
        self.obs.append(ob)
        self.stats["ob_created"] += 1

    def _manage_obs_m15(self, idx: int, bar: Bar) -> None:
        """Expiry / trend / close-based invalidation on completed M15 candles."""
        bias = self.h1_structure.bias
        for ob in self.obs:
            if ob.consumed or ob.state in (OBState.CONFIRMED, OBState.INVALIDATED, OBState.EXPIRED):
                continue
            if ob.bos_index >= idx:
                continue
            if idx > ob.expiry_index:
                ob.state = OBState.EXPIRED
                self.stats["ob_expired"] += 1
                continue
            if self.params.require_with_trend and bias.value != ob.direction.value:
                ob.state = OBState.INVALIDATED
                self.stats["ob_invalidated_bias"] += 1
                continue
            # Only a completed M15 *close* beyond the boundary invalidates;
            # a temporary wick through the zone does not.
            if ob.direction is Direction.BULL:
                if bar.close < ob.low:
                    ob.state = OBState.INVALIDATED
                    self.stats["ob_invalidated_close"] += 1
            elif bar.close > ob.high:
                ob.state = OBState.INVALIDATED
                self.stats["ob_invalidated_close"] += 1

    def _manage_obs_m5(self, idx: int, bar: Bar) -> list[RawSignal]:
        out: list[RawSignal] = []
        params = self.params
        atr = self.m15_atr.value
        if atr is None or atr <= 0:
            return out

        for ob in self.obs:
            if ob.consumed or ob.state in (OBState.CONFIRMED, OBState.INVALIDATED,
                                           OBState.EXPIRED):
                continue
            if idx <= int(ob.meta.get("born_m5_index", -1)):
                continue

            if ob.direction is Direction.BULL:
                touched = bar.low <= ob.high and bar.high >= ob.low
            else:
                touched = bar.high >= ob.low and bar.low <= ob.high

            if ob.state in (OBState.FRESH, OBState.TOUCHED):
                if touched:
                    ob.state = OBState.TOUCHED
                    if ob.touched_index is None:
                        ob.touched_index = idx
                        ob.meta["touched_time"] = bar.time
                        self.stats["ob_touched"] += 1
                if ob.state is OBState.TOUCHED and is_rejection(bar, ob, params):
                    self._mark_rejection(ob, idx, bar)

            elif ob.state is OBState.REJECTION:
                rejection_index = ob.rejection_index
                if rejection_index is None:
                    ob.state = OBState.TOUCHED
                    continue
                rejection_bar = self.bars[rejection_index]
                if idx > rejection_index and is_engulfing(bar, rejection_bar, ob, params):
                    self.stats["engulf"] += 1
                    signal = self._build_signal(ob, idx, rejection_index, atr)
                    if signal is not None:
                        ob.state = OBState.CONFIRMED
                        ob.consumed = True
                        self.stats["signal"] += 1
                        out.append(signal)
                elif idx - rejection_index > params.max_confirm_bars:
                    # The interaction expired: never pair this rejection with a
                    # later, unrelated engulfing candle.
                    ob.state = OBState.TOUCHED
                    if touched and is_rejection(bar, ob, params):
                        self._mark_rejection(ob, idx, bar)
        return out

    def _mark_rejection(self, ob: OrderBlock, idx: int, bar: Bar) -> None:
        ob.state = OBState.REJECTION
        ob.rejection_index = idx
        ob.meta["rejection_time"] = bar.time
        ob.meta["rejection_bar"] = _bar_meta(bar)
        ob.meta["penetration"] = round(
            (ob.high - bar.low) / ob.zone_height if ob.direction is Direction.BULL
            else (bar.high - ob.low) / ob.zone_height, 4) if ob.zone_height > 0 else 0.0
        self.stats["rejection"] += 1

    # ------------------------------------------------------------------
    # Signal construction
    # ------------------------------------------------------------------
    def _stop_buffer(self, atr: float) -> float:
        params = self.params
        if params.atr_sl_buffer_enabled:
            return params.atr_sl_mult * atr
        # Disabled: order-block boundary plus the configured minimum safety
        # buffer, so the stop is never exactly at the zone edge.
        return params.min_sl_atr * atr

    def _build_signal(self, ob: OrderBlock, idx: int, rejection_index: int,
                      atr: float) -> RawSignal | None:
        params = self.params
        bar = self.bars[idx]
        direction = ob.direction
        bias = self.h1_structure.bias

        if params.require_with_trend and bias.value != direction.value:
            return None
        if params.bias_max_age_h4_bars and self.h1_structure.stale(
                len(self.h1_bars) - 1, params.bias_max_age_h4_bars):
            self.stats["reject_bias_age"] += 1
            return None

        entry = bar.close
        buffer = self._stop_buffer(atr)
        if direction is Direction.BULL:
            stop = ob.low - buffer
            risk = entry - stop
        else:
            stop = ob.high + buffer
            risk = stop - entry
        if risk <= 0:
            self.stats["reject_sl"] += 1
            return None
        # The min/max SL checks are relative to the same M15 ATR used for the
        # buffer; they bound risk regardless of which buffer mode is active.
        if risk < params.min_sl_atr * atr or risk > params.max_sl_atr * atr:
            self.stats["reject_sl"] += 1
            return None

        target = self._find_target(direction, entry, stop)
        if target is None:
            self.stats["reject_target"] += 1
            return None
        tp, tp_source, rr = target

        ratio = self.m15_atr.sma(params.vol_sma_period)
        vol_ratio = atr / ratio if ratio else None
        regime = volatility_regime(vol_ratio, params)
        if not volatility_allowed(regime, params):
            self.stats["reject_vol"] += 1
            return None

        rejection_bar = self.bars[rejection_index]
        return RawSignal(
            symbol=self.symbol,
            direction=direction,
            ob=ob,
            entry_ref=entry,
            stop_loss=stop,
            take_profit=tp,
            atr=atr,
            rr=rr,
            bias=bias,
            volatility_ratio=vol_ratio or 0.0,
            regime=regime or VolatilityRegime.NORMAL,
            tp_source=tp_source,
            signal_index=idx,
            signal_time=bar.time + M5_SECONDS,
            rejection_index=rejection_index,
            rejection_time=rejection_bar.time + M5_SECONDS,
            engulf_index=idx,
            engulf_time=bar.time + M5_SECONDS,
            rejection_bar=rejection_bar,
            engulf_bar=bar,
            h4_reference=tp,
            meta={
                "ob_high": ob.high,
                "ob_low": ob.low,
                "ob_time": ob.formed_time,
                "bos_time": ob.bos_index,
                "sl_buffer_mult": (
                    params.atr_sl_mult if params.atr_sl_buffer_enabled
                    else params.min_sl_atr),
                "penetration": ob.meta.get("penetration"),
                "tf": "M5->M15->H1",
            },
        )

    def _find_target(self, direction: Direction, entry: float, stop: float
                     ) -> tuple[float, str, float] | None:
        return select_swing_target(
            direction, entry, stop,
            self.h1_structure.highs, self.h1_structure.lows, self.params.min_rr)

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    def active_ob(self, direction: Direction | None = None) -> OrderBlock | None:
        active = [
            ob for ob in self.obs
            if not ob.consumed and ob.state not in (OBState.INVALIDATED, OBState.EXPIRED)
        ]
        if direction is not None:
            active = [ob for ob in active if ob.direction is direction]
        if not active:
            return None
        priority = {OBState.REJECTION: 3, OBState.TOUCHED: 2, OBState.FRESH: 1}
        active.sort(key=lambda ob: (priority.get(ob.state, 0), ob.formed_index))
        return active[-1]

    def state(self) -> dict:
        atr = self.m15_atr.value
        ratio = self.m15_atr.sma(self.params.vol_sma_period)
        vol_ratio = (atr / ratio) if (atr and ratio) else None
        regime = volatility_regime(vol_ratio, self.params)
        ob = self.active_ob()
        last = self.bars[-1] if self.bars else None
        return {
            "symbol": self.symbol,
            "price": last.close if last else None,
            "bar_time": last.time if last else None,
            "bias": self.h1_structure.bias.value,
            "atr": atr,
            "volatility_ratio": vol_ratio,
            "regime": regime.value if regime else None,
            "active_ob": ob.as_dict() if ob else None,
            "ob_state": ob.state.value if ob else None,
            "swings": [
                {"time": s.time, "price": s.price, "kind": s.kind}
                for s in (self.h1_structure.highs[-6:] + self.h1_structure.lows[-6:])
            ],
            "h1_bos": [
                {"time": e.time, "direction": e.direction.value, "price": e.price}
                for e in self.h1_structure.events[-10:]
            ],
            "m15_bos": [
                {"time": e.time, "direction": e.direction.value, "price": e.price}
                for e in self.m15_structure.events[-10:]
            ],
            "bars": len(self.bars),
            "m15_bars": len(self.m15_bars),
            "h1_bars": len(self.h1_bars),
        }

    def candles(self, timeframe: str = "M15", limit: int = 300) -> list[Bar]:
        tf = timeframe.upper()
        if tf == "M5":
            data = self.bars
        elif tf == "H1":
            data = self.h1_bars
        else:
            data = self.m15_bars
        return data[-limit:]

    def warm(self) -> bool:
        return self.m15_atr.ready() and len(self.h1_bars) >= 2 * self.params.swing_k_h1 + 2


def _bar_meta(bar: Bar) -> dict:
    return {
        "time": bar.time,
        "open": bar.open,
        "high": bar.high,
        "low": bar.low,
        "close": bar.close,
        "body": bar.body,
        "range": bar.range,
    }
