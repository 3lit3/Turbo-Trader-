import pandas as pd


def calculate_atr(df: pd.DataFrame, period: int = 14) -> float:
    h, l, c = df["high"], df["low"], df["close"]
    tr = pd.concat([h - l, (h - c.shift()).abs(), (l - c.shift()).abs()], axis=1).max(axis=1)
    return float(tr.ewm(alpha=1 / period, adjust=False).mean().iloc[-1])


def ob_is_significant(ob: dict, atr: float, min_ratio: float = 0.5) -> bool:
    if ob is None or atr <= 0:
        return False
    return (ob["high"] - ob["low"]) >= min_ratio * atr


def calculate_sl(entry: float, side: str, atr: float, multiplier: float = 1.0) -> float:
    """SL = entry ± 1 ATR"""
    return entry + multiplier * atr if side == "sell" else entry - multiplier * atr


def calculate_position_size(account_balance, risk_pct, sl_distance,
                            tick_size, tick_value, volume_step=0.01,
                            min_lot=0.01, max_lot=100.0):
    """Risk-based position sizing (adapted for Deriv synthetic indices with no standard pip)."""
    if sl_distance <= 0 or tick_size <= 0 or tick_value <= 0:
        return 0.0
    risk_money = account_balance * risk_pct
    loss_per_lot = (sl_distance / tick_size) * tick_value
    if loss_per_lot <= 0:
        return 0.0
    raw = risk_money / loss_per_lot
    lot = (raw // volume_step) * volume_step
    return float(max(min_lot, min(lot, max_lot)))