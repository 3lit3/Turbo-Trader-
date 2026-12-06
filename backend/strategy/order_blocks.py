"""Order-block detection: displacement + confirmed BOS, never a bare candle."""
from __future__ import annotations

from collections.abc import Sequence

from backend.config import StrategyParams
from backend.core.models import Bar, Direction, OrderBlock


class OBDetection:
    """Pure helpers, shared by live scanning and backtesting."""

    @staticmethod
    def find_ob_bar(
        bars: Sequence[Bar],
        bos_index: int,
        direction: Direction,
        params: StrategyParams,
        atr: float,
    ) -> int | None:
        if atr <= 0 or bos_index <= 0 or bos_index >= len(bars):
            return None
        bos_bar = bars[bos_index]

        if direction is Direction.BULL:
            if bos_bar.body < params.disp_body_atr * atr:
                return None
            s = bos_index
            while s - 1 >= 0 and bars[s - 1].bullish:
                s -= 1
            leg_low = min(b.low for b in bars[s: bos_index + 1])
            if (bos_bar.close - leg_low) < params.disp_leg_atr * atr:
                return None
            start = max(-1, s - 1 - params.ob_lookback_bars)
            for j in range(s - 1, start, -1):
                if bars[j].bearish:
                    return j
            return None

        if bos_bar.body < params.disp_body_atr * atr:
            return None
        s = bos_index
        while s - 1 >= 0 and bars[s - 1].bearish:
            s -= 1
        leg_high = max(b.high for b in bars[s: bos_index + 1])
        if (leg_high - bos_bar.close) < params.disp_leg_atr * atr:
            return None
        start = max(-1, s - 1 - params.ob_lookback_bars)
        for j in range(s - 1, start, -1):
            if bars[j].bullish:
                return j
        return None

    @staticmethod
    def build(
        symbol: str,
        bars: Sequence[Bar],
        ob_index: int,
        bos_index: int,
        direction: Direction,
        params: StrategyParams,
        bos_time: int,
    ) -> OrderBlock:
        bar = bars[ob_index]
        if params.ob_zone_mode == "body":
            high = max(bar.open, bar.close)
            low = min(bar.open, bar.close)
        else:
            high, low = bar.high, bar.low
        ob_id = f"{symbol}-{direction.value[0]}-{bar.time}"
        return OrderBlock(
            id=ob_id,
            symbol=symbol,
            direction=direction,
            high=high,
            low=low,
            open=bar.open,
            close=bar.close,
            formed_index=ob_index,
            formed_time=bar.time,
            bos_index=bos_index,
            bos_price=bars[bos_index].close,
            expiry_index=bos_index + params.ob_max_age_bars,
            meta={"bos_time": bos_time},
        )
