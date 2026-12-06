"""Helpers that build exact multi-timeframe M5 fixtures for engine tests.

A higher-timeframe candle is expanded into N M5 candles whose aggregate OHLC
equals the original candle exactly, so the engine's resampler sees precisely
the M15/H1 series the test describes.
"""
from __future__ import annotations

from backend.core.models import Bar

M5 = 300


def candle(o: float, h: float, l: float, c: float) -> Bar:
    return Bar(time=0, open=o, high=h, low=l, close=c)


def expand(bars_htf: list[Bar], parts: int, start_time: int = 0) -> list[Bar]:
    out: list[Bar] = []
    for bar in bars_htf:
        base = len(out)
        prices = [bar.open + (bar.close - bar.open) * i / parts for i in range(parts + 1)]
        for i in range(parts):
            o, c = prices[i], prices[i + 1]
            out.append(Bar(time=start_time + (base + i) * M5, open=o,
                           high=max(o, c), low=min(o, c), close=c))
        mid = base + parts // 2
        out[base].high = max(out[base].high, bar.high)
        out[mid].low = min(out[mid].low, bar.low)
    return out


def h1_history() -> list[Bar]:
    """H1 bars with a confirmed swing high at 110 and swing low at 90."""
    closes = [100, 102, 104, 106, 108, 110, 108, 106, 104, 102, 100, 98,
              96, 94, 92, 90, 92, 96, 100, 104, 108, 112]
    bars: list[Bar] = []
    prev = closes[0]
    for close in closes:
        bars.append(candle(prev, max(prev, close) + 0.5, min(prev, close) - 0.5, close))
        prev = close
    return bars


def m5_history() -> list[Bar]:
    return expand(h1_history(), 12)


def bullish_m15_setup() -> list[Bar]:
    """M15 bars creating a bullish order block at [99, 102.5] via displacement BOS."""
    return [
        candle(100.0, 101.0, 99.0, 100.5),
        candle(100.5, 103.0, 100.0, 102.5),
        candle(102.5, 105.0, 102.0, 104.5),   # swing high 105
        candle(104.5, 104.8, 102.5, 103.0),
        candle(103.0, 103.5, 101.0, 101.5),
        candle(101.5, 102.5, 99.0, 99.5),     # order block candle
        candle(99.5, 106.5, 99.0, 106.0),     # displacement / BOS above 105
        candle(106.0, 106.0, 101.8, 102.2),   # retracement into the zone
    ]


def bearish_m15_setup() -> list[Bar]:
    """M15 mirror: bearish order block at [97.5, 101]."""
    return [
        candle(100.0, 101.0, 99.0, 99.5),
        candle(99.5, 100.0, 97.0, 97.5),
        candle(97.5, 98.0, 95.0, 95.5),       # swing low 95
        candle(95.5, 97.5, 95.2, 97.0),
        candle(97.0, 99.0, 96.5, 98.5),
        candle(98.5, 101.0, 97.5, 100.5),     # order block candle
        candle(100.5, 101.0, 94.0, 94.5),     # displacement / BOS below 95
        candle(94.5, 98.2, 94.5, 97.8),       # retracement into the zone
    ]


def m5(bars_htf: list[Bar], parts: int, start_time: int = 0) -> list[Bar]:
    return expand(bars_htf, parts, start_time)


def feed(engine, bars: list[Bar]):
    signals = []
    for bar in bars:
        signals.extend(engine.on_bar(bar))
    return signals


def next_time(bars: list[Bar]) -> int:
    return (bars[-1].time + M5) if bars else 0
