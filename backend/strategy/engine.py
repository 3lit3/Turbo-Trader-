"""Deterministic per-symbol strategy engine.

Exactly one complete multi-timeframe configuration is active per engine:

* **Option A** (default) - H1 trend, M15 order blocks, M5 entry confirmation.
* **Option B**            - H4 trend, H1 order blocks, M15 entry confirmation.

All three timeframes are derived from a single closed M5 base stream, so the
broker feed never changes. The engine is the single source of truth for both
the live scanner and the historical backtester. It never looks at future bars:
swings are only usable after ``k`` confirming closes, targets only use
confirmed trend-timeframe swings, and every signal is emitted on the close of
the configured entry timeframe's confirmation candle.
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
    penetration_ratio,
    volatility_allowed,
    volatility_regime,
)
from backend.strategy.structure import MarketStructure
from backend.strategy.timeframes import TF_SECONDS, TimeframeConfig, resolve

M5_SECONDS = TF_SECONDS["M5"]
M15_SECONDS = TF_SECONDS["M15"]
H1_SECONDS = TF_SECONDS["H1"]
H4_SECONDS = TF_SECONDS["H4"]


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
            # A bucket boundary always means the previous bucket is finished.
            # The only incomplete bucket that can occur is the very first one
            # of a historical warm-up slice that does not start on a boundary;
            # it is emitted once, exactly like the pre-Version-2 engine, so
            # Option A stays byte-identical. The live stream only ever starts
            # at a fresh M5 bar, and every following bucket is complete.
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
    source_prefix: str = "h1",
) -> tuple[float, str, float] | None:
    """Most recent confirmed swing on the correct side of entry, if RR allows.

    Only swings already confirmed by the tracker are passed in, so no future
    candle can influence the target. ``source_prefix`` names the trend
    timeframe (``h1`` for Option A, ``h4`` for Option B).
    """
    if direction is Direction.BULL:
        risk = entry - stop
        swing = next((s for s in reversed(highs) if s.price > entry), None)
        source = f"{source_prefix}_swing_high"
    else:
        risk = stop - entry
        swing = next((s for s in reversed(lows) if s.price < entry), None)
        source = f"{source_prefix}_swing_low"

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
        self.timeframes: TimeframeConfig = resolve(getattr(params, "timeframe_config", "A"))

        # Base M5 stream - always present, always the broker feed.
        self.bars: list[Bar] = []
        self.m5_atr = ATR(params.atr_period)
        self._series: dict[str, list[Bar]] = {"M5": self.bars}
        self._aggregators: dict[str, _TimeframeAggregator] = {}

        # Entry timeframe: M5 (Option A) or a derived M15 stream (Option B).
        if self.timeframes.entry == "M5":
            self.entry_bars = self.bars
            self.entry_atr = self.m5_atr
        else:
            self.entry_bars = []
            self.entry_atr = ATR(params.atr_period)
            self._register_series(self.timeframes.entry, self.entry_bars)

        # Order-block timeframe: M15 (A) or H1 (B).
        self.ob_bars: list[Bar] = []
        self.ob_atr = ATR(params.atr_period)
        self.ob_structure = MarketStructure(
            self._k_for(self.timeframes.order_block), params.break_buffer_atr)
        self._register_series(self.timeframes.order_block, self.ob_bars)

        # Trend timeframe: H1 (A) or H4 (B). Also supplies TP swings.
        self.trend_bars: list[Bar] = []
        self.trend_atr = ATR(params.atr_period)
        self.trend_structure = MarketStructure(
            self._k_for(self.timeframes.trend), params.break_buffer_atr)
        self._register_series(self.timeframes.trend, self.trend_bars)

        self.obs: list[OrderBlock] = []
        self.signals: list[RawSignal] = []
        self.stats: dict[str, int] = defaultdict(int)

    # ------------------------------------------------------------------
    # Configuration helpers
    # ------------------------------------------------------------------
    def _k_for(self, timeframe: str) -> int:
        """Swing confirmation ``k`` for a role timeframe."""
        if timeframe == "M15":
            return self.params.swing_k_m15
        if timeframe == "H1":
            return self.params.swing_k_h1
        if timeframe == "H4":
            return self.params.swing_k_h4
        return self.params.swing_k_h1

    def _register_series(self, timeframe: str, series: list[Bar]) -> None:
        if timeframe not in self._aggregators:
            aggregate_seconds = TF_SECONDS[timeframe]
            self._aggregators[timeframe] = _TimeframeAggregator(
                aggregate_seconds, aggregate_seconds // M5_SECONDS)
        self._series[timeframe] = series

    def _feed(self, role_bars: list[Bar], timeframe: str, bar: Bar) -> Bar | None:
        aggregator = self._aggregators.get(timeframe)
        if aggregator is None:
            return None
        merged = aggregator.feed(bar)
        if merged is not None:
            role_bars.append(merged)
        return merged

    # ------------------------------------------------------------------
    # Backwards-compatible aliases (Option A role names)
    # ------------------------------------------------------------------
    @property
    def h1_bars(self) -> list[Bar]:
        return self.trend_bars

    @property
    def h1_atr(self) -> ATR:
        return self.trend_atr

    @property
    def h1_structure(self) -> MarketStructure:
        return self.trend_structure

    @property
    def m15_bars(self) -> list[Bar]:
        return self.ob_bars

    @property
    def m15_atr(self) -> ATR:
        return self.ob_atr

    @property
    def m15_structure(self) -> MarketStructure:
        return self.ob_structure

    # ------------------------------------------------------------------
    # Ingestion
    # ------------------------------------------------------------------
    def on_bar(self, bar: Bar) -> list[RawSignal]:
        if self.bars and bar.time <= self.bars[-1].time:
            return []
        self.bars.append(bar)
        base_index = len(self.bars) - 1
        self.m5_atr.update(bar)

        # Higher timeframes are processed before entry interaction on the same
        # close, so a zone invalidated by a completed order-block candle can
        # never produce a signal from that same close.
        trend_bar = self._feed(self.trend_bars, self.timeframes.trend, bar)
        ob_bar = self._feed(self.ob_bars, self.timeframes.order_block, bar)
        entry_bar = None
        if self.timeframes.entry != "M5":
            entry_bar = self._feed(self.entry_bars, self.timeframes.entry, bar)
            if entry_bar is not None:
                self.entry_atr.update(entry_bar)

        if trend_bar is not None:
            self._on_trend(trend_bar)
        if ob_bar is not None:
            self._on_order_block(ob_bar, len(self.entry_bars) - 1)

        if self.timeframes.entry == "M5":
            emitted = self._on_entry(self.bars[base_index], base_index)
        elif entry_bar is not None:
            emitted = self._on_entry(self.entry_bars[-1], len(self.entry_bars) - 1)
        else:
            emitted = []
        if emitted:
            self.signals.extend(emitted)
        return emitted

    def _on_trend(self, bar: Bar) -> None:
        atr = self.trend_atr.update(bar)
        self.trend_structure.on_bar(self.trend_bars, atr, len(self.trend_bars) - 1)

    def _on_order_block(self, bar: Bar, entry_index: int) -> None:
        idx = len(self.ob_bars) - 1
        atr = self.ob_atr.update(bar)
        events = self.ob_structure.on_bar(self.ob_bars, atr, idx)
        self._manage_obs_htf(idx, bar)
        if atr is None or atr <= 0:
            return
        for event in events:
            if event.kind == "BOS":
                self._maybe_create_ob(event.index, event.direction, atr, event.time,
                                      entry_index)

    # ------------------------------------------------------------------
    # Order blocks
    # ------------------------------------------------------------------
    def _maybe_create_ob(self, bos_index: int, direction: Direction, atr: float,
                         bos_time: int, entry_index: int) -> None:
        params = self.params
        if params.require_with_trend and self.trend_structure.bias.value != direction.value:
            return
        ob_index = OBDetection.find_ob_bar(
            self.ob_bars, bos_index, direction, params, atr)
        if ob_index is None:
            return
        ob = OBDetection.build(
            self.symbol, self.ob_bars, ob_index, bos_index, direction, params, bos_time)
        if any(existing.id == ob.id for existing in self.obs):
            return
        ob.meta["born_entry_index"] = entry_index
        ob.meta["tf"] = self.timeframes.order_block
        ob.meta["identified_time"] = bos_time + TF_SECONDS[self.timeframes.order_block]
        self.obs.append(ob)
        self.stats["ob_created"] += 1

    def _record_mitigation(self, ob: OrderBlock, *, when: int, index: int | None,
                           price: float | None, reason: str) -> bool:
        if ob.mitigated:
            return False
        ob.mitigated = True
        ob.mitigation_time = when
        ob.mitigation_index = index
        ob.mitigation_price = price
        ob.mitigation_reason = reason
        self.stats["ob_mitigated"] += 1
        return True

    def _record_invalidation(self, ob: OrderBlock, *, when: int, reason: str) -> bool:
        if ob.structurally_invalidated:
            return False
        ob.structurally_invalidated = True
        ob.invalidated_time = when
        ob.invalidated_reason = reason
        # Mitigation and invalidation are separate events. Whichever happened
        # first determines the final status; the other event is still recorded.
        if ob.mitigated:
            ob.state = OBState.MITIGATED
        elif ob.state is not OBState.CONFIRMED:
            ob.state = OBState.INVALIDATED
        return True

    def _finalize_mitigation(self, ob: OrderBlock) -> None:
        if ob.mitigated and ob.state not in (
                OBState.CONFIRMED, OBState.INVALIDATED, OBState.MITIGATED):
            ob.state = OBState.MITIGATED

    def _manage_obs_htf(self, idx: int, bar: Bar) -> None:
        """Close-based structural invalidation on completed OB candles.

        There is no bar-count expiry: an untouched order block remains valid
        indefinitely. A completed OB-timeframe close beyond the zone (or a
        trend-bias mismatch where that rule is enabled) is recorded as a
        separate invalidation event.
        """
        bias = self.trend_structure.bias
        ob_seconds = TF_SECONDS[self.timeframes.order_block]
        when = bar.time + ob_seconds
        breakers: list[OrderBlock] = []
        for ob in self.obs:
            if ob.consumed or ob.state in (OBState.CONFIRMED, OBState.INVALIDATED):
                continue
            if ob.bos_index >= idx:
                continue
            if ob.structurally_invalidated:
                continue
            if self.params.require_with_trend and bias.value != ob.direction.value:
                if self._record_invalidation(ob, when=when, reason="trend_bias_mismatch"):
                    self.stats["ob_invalidated_bias"] += 1
                continue
            # Only a completed OB-timeframe *close* beyond the boundary
            # invalidates; a temporary wick through the zone does not.
            if ob.direction is Direction.BULL:
                if bar.close < ob.low and self._record_invalidation(
                        ob, when=when, reason="close_below_order_block"):
                    self.stats["ob_invalidated_close"] += 1
                    breakers.append(ob)
            elif bar.close > ob.high and self._record_invalidation(
                    ob, when=when, reason="close_above_order_block"):
                self.stats["ob_invalidated_close"] += 1
                breakers.append(ob)
        # Created after the loop: the breaker is a new opposite-direction OB
        # from the failed zone and must not be evaluated as a fresh entry zone
        # on the very candle that formed it (born_entry_index handles that).
        if self.params.breaker_blocks_enabled:
            for origin in breakers:
                self._create_breaker(origin, idx, bar)

    def _create_breaker(self, origin: OrderBlock, idx: int, bar: Bar) -> OrderBlock | None:
        """Opposite-direction breaker OB for a close-invalidated order block.

        Only called when ``breaker_blocks_enabled`` is on. The breaker reuses
        the failed zone, is born on the invalidating completed candle, and is
        then handled by the unchanged mitigation and rejection/engulfing logic.
        """
        direction = origin.direction.opposite
        breaker_id = f"{origin.id}-BRK"
        if origin.meta.get("breaker"):
            # A breaker is a reversal zone for a failed OB. It does not spawn
            # another breaker of itself, which would chain indefinitely.
            return None
        if any(existing.id == breaker_id for existing in self.obs):
            return None
        ob = OrderBlock(
            id=breaker_id,
            symbol=self.symbol,
            direction=direction,
            high=origin.high,
            low=origin.low,
            open=bar.open,
            close=bar.close,
            formed_index=idx,
            formed_time=bar.time,
            bos_index=idx,
            bos_price=bar.close,
            meta={
                "breaker": True,
                "breaker_of": origin.id,
                "breaker_reason": origin.invalidated_reason,
                "tf": self.timeframes.order_block,
                "born_entry_index": len(self.entry_bars) - 1,
                "identified_time": bar.time + TF_SECONDS[self.timeframes.order_block],
                "bos_time": bar.time,
            },
        )
        self.obs.append(ob)
        self.stats["breaker_created"] += 1
        return ob

    def _on_entry(self, bar: Bar, idx: int) -> list[RawSignal]:
        """Entry confirmation on the configured entry timeframe.

        Two independent entry paths on a valid, untouched order block:

        * **Rejection** - a qualifying rejection candle closes; the proposal is
          generated immediately. No engulfing candle is required or awaited.
        * **Engulfing** - no qualifying rejection is needed at all: a complete
          engulfing pattern (body-engulfing the previous entry candle, on the
          correct side of the zone) closes and generates the proposal.

        A qualifying rejection takes priority on its bar. Touch-based
        mitigation still applies: once the first interaction with the zone
        ends without a proposal, the block is terminally MITIGATED.
        """
        out: list[RawSignal] = []
        params = self.params
        atr = self.ob_atr.value
        if atr is None or atr <= 0:
            return out

        entry_seconds = self.timeframes.entry_seconds
        previous = self.entry_bars[idx - 1] if idx > 0 else None
        for ob in self.obs:
            if ob.consumed or ob.state in (OBState.CONFIRMED, OBState.INVALIDATED,
                                           OBState.MITIGATED):
                continue
            if idx <= int(ob.meta.get("born_entry_index", -1)):
                continue

            overlap_low = max(bar.low, ob.low)
            overlap_high = min(bar.high, ob.high)
            touched = overlap_low <= overlap_high
            tick_pending = ob.mitigated and ob.touched_index is None

            if touched or tick_pending:
                if ob.touched_index is None:
                    ob.touched_index = idx
                    ob.meta["touched_time"] = bar.time
                    self.stats["ob_touched"] += 1
                if not ob.mitigated and touched:
                    complete = overlap_low <= ob.low and overlap_high >= ob.high
                    self._record_mitigation(
                        ob,
                        when=bar.time + entry_seconds,
                        index=idx,
                        price=(overlap_low + overlap_high) / 2.0,
                        reason=("complete_price_touch" if complete
                                else "partial_price_touch"),
                    )
                if ob.state is OBState.FRESH:
                    ob.state = OBState.TOUCHED

            # Direction filter: applied before any proposal can be generated.
            # Both sides are still analysed (order blocks keep forming, being
            # touched/mitigated and invalidating); only the disallowed side
            # never confirms.
            if not self._direction_allowed(ob.direction):
                if ob.state is OBState.TOUCHED and not touched:
                    self._finalize_mitigation(ob)
                continue

            if ob.state is not OBState.TOUCHED:
                continue
            if not touched:
                # The interaction ended without a proposal.
                self._finalize_mitigation(ob)
                continue

            # PATH 1 - qualifying rejection: propose immediately on close.
            if is_rejection(bar, ob, params):
                self._mark_rejection(ob, idx, bar)
                signal = self._build_signal(ob, idx, atr, entry_path="rejection",
                                            rejection_index=idx)
                if signal is not None:
                    self._confirm(ob, signal, out)
                continue

            # PATH 2 - independent engulfing pattern (no rejection required).
            if previous is not None and is_engulfing(bar, previous, ob, params):
                self.stats["engulf"] += 1
                signal = self._build_signal(ob, idx, atr, entry_path="engulfing")
                if signal is not None:
                    self._confirm(ob, signal, out)
        return out

    def _confirm(self, ob: OrderBlock, signal: RawSignal,
                 out: list[RawSignal]) -> None:
        """One proposal per order block interaction; the block is done."""
        ob.state = OBState.CONFIRMED
        ob.consumed = True
        self.stats["signal"] += 1
        out.append(signal)

    def observe_price(self, price: float, timestamp: int) -> list[OrderBlock]:
        """Record a first-touch mitigation from a live tick, before bar close.

        Only the mitigation event is recorded here; entry confirmation still
        waits for the completed entry candle. Ticks at or before the last
        completed entry bar's close, and ticks from before the order block
        was identified, are ignored so live and backtest handling agree.
        """
        touched: list[OrderBlock] = []
        if price <= 0 or timestamp <= 0:
            return touched
        ob_seconds = TF_SECONDS[self.timeframes.order_block]
        entry_seconds = self.timeframes.entry_seconds
        last_close = self.entry_bars[-1].time + entry_seconds if self.entry_bars else 0
        for ob in self.obs:
            if ob.consumed or ob.mitigated or ob.state in (
                    OBState.CONFIRMED, OBState.INVALIDATED, OBState.MITIGATED):
                continue
            identified = int(ob.meta.get(
                "identified_time",
                int(ob.meta.get("bos_time", 0)) + ob_seconds))
            if timestamp <= last_close or timestamp < identified:
                continue
            if not ob.contains(price):
                continue
            if self._record_mitigation(
                    ob, when=timestamp, index=len(self.entry_bars),
                    price=price, reason="tick_price_touch"):
                touched.append(ob)
        return touched

    def _direction_allowed(self, direction: Direction) -> bool:
        """True when the configured trade-direction filter permits ``direction``."""
        wanted = getattr(self.params, "trade_direction", "BOTH")
        return wanted == "BOTH" or wanted == direction.value

    def _mark_rejection(self, ob: OrderBlock, idx: int, bar: Bar) -> None:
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

    def _build_signal(self, ob: OrderBlock, idx: int, atr: float,
                      entry_path: str = "rejection",
                      rejection_index: int | None = None) -> RawSignal | None:
        params = self.params
        bar = self.entry_bars[idx]
        direction = ob.direction
        bias = self.trend_structure.bias

        if params.require_with_trend and bias.value != direction.value:
            return None
        if params.bias_max_age_h4_bars and self.trend_structure.stale(
                len(self.trend_bars) - 1, params.bias_max_age_h4_bars):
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
        # The min/max SL checks are relative to the same order-block ATR used
        # for the buffer; they bound risk regardless of which buffer mode is
        # active.
        if risk < params.min_sl_atr * atr or risk > params.max_sl_atr * atr:
            self.stats["reject_sl"] += 1
            return None

        target = self._find_target(direction, entry, stop)
        if target is None:
            self.stats["reject_target"] += 1
            return None
        tp, tp_source, rr = target

        ratio = self.ob_atr.sma(params.vol_sma_period)
        vol_ratio = atr / ratio if ratio else None
        regime = volatility_regime(vol_ratio, params)
        if not volatility_allowed(regime, params):
            self.stats["reject_vol"] += 1
            return None

        entry_seconds = self.timeframes.entry_seconds
        if entry_path == "rejection" and rejection_index is not None:
            rejection_bar = self.entry_bars[rejection_index]
            penetration = ob.meta.get("penetration")
            if penetration is None:
                penetration = round(penetration_ratio(rejection_bar, ob), 4)
            rejection_time = rejection_bar.time + entry_seconds
        else:
            rejection_bar = None
            rejection_index = None
            rejection_time = None
            # Depth the triggering candle reached into the zone.
            penetration = round(penetration_ratio(bar, ob), 4)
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
            signal_time=bar.time + entry_seconds,
            rejection_index=rejection_index,
            rejection_time=rejection_time,
            engulf_index=idx,
            engulf_time=bar.time + entry_seconds,
            rejection_bar=rejection_bar,
            engulf_bar=bar,
            h4_reference=tp,
            entry_path=entry_path,
            meta={
                "ob_high": ob.high,
                "ob_low": ob.low,
                "ob_time": ob.formed_time,
                "bos_time": ob.bos_index,
                "sl_buffer_mult": (
                    params.atr_sl_mult if params.atr_sl_buffer_enabled
                    else params.min_sl_atr),
                "penetration": penetration,
                "ob_age_bars": max(0, len(self.ob_bars) - 1 - ob.formed_index),
                "ob_mitigated": ob.mitigated,
                "mitigation_time": ob.mitigation_time,
                "mitigation_reason": ob.mitigation_reason,
                "ob_structurally_invalidated": ob.structurally_invalidated,
                "invalidated_time": ob.invalidated_time,
                "invalidated_reason": ob.invalidated_reason,
                "engulf_body": round(bar.body, 6),
                "engulf_range": round(bar.range, 6),
                "rejection_body": round(rejection_bar.body, 6) if rejection_bar else None,
                "entry_path": entry_path,
                "tf": (f"{self.timeframes.entry}->{self.timeframes.order_block}"
                       f"->{self.timeframes.trend}"),
            },
            timeframes=self.timeframes.as_dict(),
            trade_direction=getattr(params, "trade_direction", "BOTH"),
            breaker_blocks_enabled=getattr(params, "breaker_blocks_enabled", False),
        )

    def _find_target(self, direction: Direction, entry: float, stop: float
                     ) -> tuple[float, str, float] | None:
        return select_swing_target(
            direction, entry, stop,
            self.trend_structure.highs, self.trend_structure.lows, self.params.min_rr,
            source_prefix=self.timeframes.trend.lower())

    # ------------------------------------------------------------------
    # Introspection
    # ------------------------------------------------------------------
    def active_ob(self, direction: Direction | None = None) -> OrderBlock | None:
        active = [
            ob for ob in self.obs
            if not ob.consumed and ob.state not in (
                OBState.CONFIRMED, OBState.INVALIDATED, OBState.MITIGATED)
        ]
        if direction is not None:
            active = [ob for ob in active if ob.direction is direction]
        if not active:
            return None
        priority = {OBState.TOUCHED: 2, OBState.FRESH: 1}
        active.sort(key=lambda ob: (priority.get(ob.state, 0), ob.formed_index))
        return active[-1]

    def state(self) -> dict:
        atr = self.ob_atr.value
        ratio = self.ob_atr.sma(self.params.vol_sma_period)
        vol_ratio = (atr / ratio) if (atr and ratio) else None
        regime = volatility_regime(vol_ratio, self.params)
        ob = self.active_ob()
        last = self.bars[-1] if self.bars else None
        trend_bos = [
            {"time": e.time, "direction": e.direction.value, "price": e.price}
            for e in self.trend_structure.events[-10:]
        ]
        ob_bos = [
            {"time": e.time, "direction": e.direction.value, "price": e.price}
            for e in self.ob_structure.events[-10:]
        ]
        return {
            "symbol": self.symbol,
            "price": last.close if last else None,
            "bar_time": last.time if last else None,
            "timeframes": self.timeframes.as_dict(),
            "trade_direction": getattr(self.params, "trade_direction", "BOTH"),
            "breaker_blocks_enabled": getattr(
                self.params, "breaker_blocks_enabled", False),
            "bias": self.trend_structure.bias.value,
            "atr": atr,
            "volatility_ratio": vol_ratio,
            "regime": regime.value if regime else None,
            "active_ob": ob.as_dict() if ob else None,
            "ob_state": ob.state.value if ob else None,
            "swings": [
                {"time": s.time, "price": s.price, "kind": s.kind}
                for s in (self.trend_structure.highs[-6:] + self.trend_structure.lows[-6:])
            ],
            "trend_bos": trend_bos,
            "ob_bos": ob_bos,
            # Legacy keys kept for older clients; they mirror the role series.
            "h1_bos": trend_bos,
            "m15_bos": ob_bos,
            "bars": len(self.bars),
            "entry_bars": len(self.entry_bars),
            "ob_bars": len(self.ob_bars),
            "trend_bars": len(self.trend_bars),
            "m15_bars": len(self._series.get("M15") or []),
            "h1_bars": len(self._series.get("H1") or []),
        }

    def candles(self, timeframe: str | None = None, limit: int = 300) -> list[Bar]:
        tf = (timeframe or self.timeframes.order_block).upper()
        data = self._series.get(tf)
        return data[-limit:] if data else []

    def warm(self) -> bool:
        trend_k = self._k_for(self.timeframes.trend)
        return self.ob_atr.ready() and len(self.trend_bars) >= 2 * trend_k + 2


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
