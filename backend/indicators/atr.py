"""Incremental Average True Range (Wilder) and helpers.

One implementation is used by the live scanner and the backtester, so live
signals and historical simulation cannot drift apart.
"""
from __future__ import annotations

from collections.abc import Sequence

import numpy as np

from backend.core.models import Bar


class ATR:
    """Streaming ATR that only ever consumes closed bars."""

    def __init__(self, period: int = 14) -> None:
        if period < 2:
            raise ValueError("ATR period must be >= 2")
        self.period = period
        self._prev_close: float | None = None
        self._seed: list[float] = []
        self.value: float | None = None
        self.values: list[float] = []  # one entry per bar, NaN before warm-up

    def update(self, bar: Bar) -> float | None:
        if self._prev_close is None:
            tr = bar.high - bar.low
        else:
            tr = max(
                bar.high - bar.low,
                abs(bar.high - self._prev_close),
                abs(bar.low - self._prev_close),
            )
        self._prev_close = bar.close

        if self.value is None:
            self._seed.append(tr)
            if len(self._seed) >= self.period:
                self.value = sum(self._seed) / len(self._seed)
                self._seed.clear()
            self.values.append(self.value if self.value is not None else float("nan"))
        else:
            self.value = (self.value * (self.period - 1) + tr) / self.period
            self.values.append(self.value)
        return self.value

    def ready(self) -> bool:
        return self.value is not None

    def sma(self, period: int) -> float | None:
        if period <= 0 or len(self.values) < period:
            return None
        window = self.values[-period:]
        if any(np.isnan(v) for v in window):
            return None
        return sum(window) / period


def atr_series(bars: Sequence[Bar], period: int = 14) -> list[float]:
    """Batch helper (used by tests and reports)."""
    out = ATR(period)
    return [out.update(b) or float("nan") for b in bars]


def sma(values: Sequence[float], period: int) -> float | None:
    if len(values) < period or period <= 0:
        return None
    window = values[-period:]
    if any(v != v for v in window):  # NaN check without numpy
        return None
    return sum(window) / period
