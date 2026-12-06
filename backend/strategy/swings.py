"""Objective, non-repainting swing detection.

A swing at index ``i`` only exists once ``i + k`` bars have closed. That single
rule is what prevents look-ahead bias in both live scanning and backtesting.
"""
from __future__ import annotations

from collections.abc import Sequence

from backend.core.models import Bar, Swing


def is_swing_high(bars: Sequence[Bar], i: int, k: int) -> bool:
    if i - k < 0 or i + k >= len(bars):
        return False
    high = bars[i].high
    for j in range(1, k + 1):
        if not high > bars[i - j].high:
            return False
        if not high >= bars[i + j].high:
            return False
    return True


def is_swing_low(bars: Sequence[Bar], i: int, k: int) -> bool:
    if i - k < 0 or i + k >= len(bars):
        return False
    low = bars[i].low
    for j in range(1, k + 1):
        if not low < bars[i - j].low:
            return False
        if not low <= bars[i + j].low:
            return False
    return True


class SwingTracker:
    """Emits each swing exactly once, at its confirmation bar."""

    def __init__(self, k: int = 2) -> None:
        self.k = k
        self.highs: list[Swing] = []
        self.lows: list[Swing] = []
        self._next_index = k

    def feed(self, bars: Sequence[Bar]) -> list[Swing]:
        """Call after appending a bar. Returns swings confirmed on this bar."""
        confirmed: list[Swing] = []
        i = len(bars) - 1 - self.k
        if i < self.k or i < self._next_index:
            return confirmed
        self._next_index = i + 1

        if is_swing_high(bars, i, self.k):
            sw = Swing(index=i, time=bars[i].time, price=bars[i].high, kind="high",
                       confirmed_index=len(bars) - 1)
            self.highs.append(sw)
            confirmed.append(sw)
        if is_swing_low(bars, i, self.k):
            sw = Swing(index=i, time=bars[i].time, price=bars[i].low, kind="low",
                       confirmed_index=len(bars) - 1)
            self.lows.append(sw)
            confirmed.append(sw)
        return confirmed

    def last_high(self) -> Swing | None:
        return self.highs[-1] if self.highs else None

    def last_low(self) -> Swing | None:
        return self.lows[-1] if self.lows else None
