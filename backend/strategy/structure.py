"""Market structure: confirmed swings, break-of-structure and trend bias."""
from __future__ import annotations

from collections.abc import Sequence

from backend.core.models import Bar, Bias, Direction, StructureEvent, Swing
from backend.strategy.swings import SwingTracker


class MarketStructure:
    """Tracks BOS/CHoCH from confirmed swings only.

    Bias rules (4H):
      * structural bias from the last two confirmed highs/lows (HH+HL / LH+LL)
      * a close through the last unbroken swing updates bias (BOS)
      * a close through the opposite swing flips bias to NEUTRAL (CHoCH)
    """

    def __init__(self, k: int = 2, buffer_atr_mult: float = 0.1) -> None:
        self.k = k
        self.buffer_atr_mult = buffer_atr_mult
        self.tracker = SwingTracker(k)
        self.bias = Bias.NEUTRAL
        self.bias_since_index = 0
        self.events: list[StructureEvent] = []
        self._broken_highs: set[int] = set()
        self._broken_lows: set[int] = set()
        self._events_this_bar: list[StructureEvent] = []

    # -- accessors ----------------------------------------------------------
    @property
    def highs(self) -> list[Swing]:
        return self.tracker.highs

    @property
    def lows(self) -> list[Swing]:
        return self.tracker.lows

    def reference_high(self) -> Swing | None:
        for sw in reversed(self.highs):
            if sw.index not in self._broken_highs:
                return sw
        return None

    def reference_low(self) -> Swing | None:
        for sw in reversed(self.lows):
            if sw.index not in self._broken_lows:
                return sw
        return None

    # -- ingestion ----------------------------------------------------------
    def on_bar(self, bars: Sequence[Bar], atr: float | None, index: int) -> list[StructureEvent]:
        """Process one newly closed bar. Returns structure events for this bar."""
        self._events_this_bar = []
        confirmed = self.tracker.feed(bars)
        if confirmed:
            self._update_structural_bias()

        if atr is None or atr <= 0:
            return self._events_this_bar

        bar = bars[index]
        buffer = self.buffer_atr_mult * atr
        self._check_breaks(bar, index, buffer)
        return self._events_this_bar

    def _update_structural_bias(self) -> None:
        if len(self.highs) < 2 or len(self.lows) < 2:
            return
        h1, h2 = self.highs[-2], self.highs[-1]
        l1, l2 = self.lows[-2], self.lows[-1]
        if h2.price > h1.price and l2.price > l1.price:
            structural = Bias.BULL
        elif h2.price < h1.price and l2.price < l1.price:
            structural = Bias.BEAR
        else:
            structural = Bias.NEUTRAL
        # Structural bias only seeds / refreshes a neutral state; BOS has priority.
        if self.bias is Bias.NEUTRAL and structural is not Bias.NEUTRAL:
            self.bias = structural
            self.bias_since_index = self.highs[-1].index

    def _check_breaks(self, bar: Bar, index: int, buffer: float) -> None:
        ref_high = self.reference_high()
        ref_low = self.reference_low()

        if ref_high is not None and bar.close > ref_high.price + buffer:
            self._broken_highs.add(ref_high.index)
            # Older highs below this close are consumed too.
            for sw in self.highs:
                if sw.index not in self._broken_highs and sw.price < bar.close:
                    self._broken_highs.add(sw.index)
            event = StructureEvent(index=index, time=bar.time, kind="BOS",
                                   direction=Direction.BULL, price=bar.close,
                                   reference_price=ref_high.price)
            self.events.append(event)
            self._events_this_bar.append(event)
            if self.bias is not Bias.BULL:
                self.bias = Bias.BULL
                self.bias_since_index = index

        elif ref_low is not None and bar.close < ref_low.price - buffer:
            self._broken_lows.add(ref_low.index)
            for sw in self.lows:
                if sw.index not in self._broken_lows and sw.price > bar.close:
                    self._broken_lows.add(sw.index)
            event = StructureEvent(index=index, time=bar.time, kind="BOS",
                                   direction=Direction.BEAR, price=bar.close,
                                   reference_price=ref_low.price)
            self.events.append(event)
            self._events_this_bar.append(event)
            if self.bias is not Bias.BEAR:
                self.bias = Bias.BEAR
                self.bias_since_index = index

        # Change of character: close through the protective swing.
        if self.bias is Bias.BULL:
            ref_low = self.reference_low()
            if ref_low is not None and bar.close < ref_low.price - buffer:
                self._broken_lows.add(ref_low.index)
                event = StructureEvent(index=index, time=bar.time, kind="CHoCH",
                                       direction=Direction.BEAR, price=bar.close,
                                       reference_price=ref_low.price)
                self.events.append(event)
                self._events_this_bar.append(event)
                self.bias = Bias.NEUTRAL
                self.bias_since_index = index
        elif self.bias is Bias.BEAR:
            ref_high = self.reference_high()
            if ref_high is not None and bar.close > ref_high.price + buffer:
                self._broken_highs.add(ref_high.index)
                event = StructureEvent(index=index, time=bar.time, kind="CHoCH",
                                       direction=Direction.BULL, price=bar.close,
                                       reference_price=ref_high.price)
                self.events.append(event)
                self._events_this_bar.append(event)
                self.bias = Bias.NEUTRAL
                self.bias_since_index = index

    def stale(self, index: int, max_age: int) -> bool:
        return max_age > 0 and (index - self.bias_since_index) > max_age
