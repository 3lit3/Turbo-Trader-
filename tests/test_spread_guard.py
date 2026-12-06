"""Spread validation must scale with instrument price, not raw points."""
from __future__ import annotations

from backend.config import Settings
from backend.core.models import Direction, Quote, SymbolSpec
from backend.risk.levels import validate_levels


def _check(*, settings: Settings, quote: Quote):
    strategy = settings.strategy_params()
    risk = settings.risk_params()
    spec = SymbolSpec(symbol=quote.symbol, point=0.001, stops_level=0)
    return validate_levels(
        direction=Direction.BULL,
        entry=100_000.0,
        stop=99_990.0,
        target=100_030.0,
        atr=20.0,
        spec=spec,
        quote=quote,
        strategy=strategy,
        risk=risk,
    )


def test_wide_points_but_small_percentage_passes():
    # Volatility 15 Index style: 10,000 points at point=0.001 around 100,000
    # is 0.01% of price, well inside the default guard.
    settings = Settings(max_spread_pct=0.05, max_spread_points=0.0)
    quote = Quote(symbol="Volatility 15 Index", bid=99_995.0, ask=100_005.0,
                  time=0, spread_points=10_000.0)
    assert _check(settings=settings, quote=quote) is None


def test_large_percentage_is_rejected():
    settings = Settings(max_spread_pct=0.05, max_spread_points=0.0)
    quote = Quote(symbol="Volatility 100 Index", bid=99_970.0, ask=100_030.0,
                  time=0, spread_points=60_000.0)
    reason = _check(settings=settings, quote=quote)
    assert reason is not None and "spread" in reason and "%" in reason


def test_points_backstop_is_optional():
    tight = Settings(max_spread_pct=0.0, max_spread_points=50.0)
    wide = Quote(symbol="X", bid=99_999.95, ask=100_000.05, time=0, spread_points=100.0)
    assert "pts" in (_check(settings=tight, quote=wide) or "")

    lax = Settings(max_spread_pct=0.0, max_spread_points=500.0)
    assert _check(settings=lax, quote=wide) is None
