"""MT5 multi-symbol scanner. Windows only for live; backtest is cross-platform."""
import pandas as pd

try:
    import MetaTrader5 as mt5
    MT5_OK = True
except ImportError:
    mt5 = None
    MT5_OK = False

TF_MAP = {"1H": "TIMEFRAME_H1", "4H": "TIMEFRAME_H4"}


def connect():
    if not MT5_OK:
        raise RuntimeError("MetaTrader5 not available (Windows only).")
    if not mt5.initialize():
        raise RuntimeError(f"MT5 init failed: {mt5.last_error()}")


def shutdown():
    if MT5_OK:
        mt5.shutdown()


def get_rates(symbol, tf_name, bars):
    rates = mt5.copy_rates_from_pos(symbol, getattr(mt5, TF_MAP[tf_name]), 0, bars)
    if rates is None or len(rates) == 0:
        raise RuntimeError(f"No data: {symbol} {tf_name}")
    df = pd.DataFrame(rates)
    df["time"] = pd.to_datetime(df["time"], unit="s")
    return df[["time", "open", "high", "low", "close", "tick_volume"]]


def get_symbol_info(symbol):
    info = mt5.symbol_info(symbol)
    if info is None:
        raise RuntimeError(f"Symbol not found: {symbol}")
    if not info.visible:
        mt5.symbol_select(symbol, True)
        info = mt5.symbol_info(symbol)
    return info


def get_balance():
    acc = mt5.account_info()
    return float(acc.balance) if acc else 0.0


def get_spread_points(symbol):
    tick = mt5.symbol_info_tick(symbol)
    info = mt5.symbol_info(symbol)
    if not tick or not info or info.point == 0:
        return 9999
    return int(round((tick.ask - tick.bid) / info.point))


def place_order(symbol, side, lot, sl, tp, magic, comment):
    tick = mt5.symbol_info_tick(symbol)
    price = tick.ask if side == "buy" else tick.bid
    req = {
        "action": mt5.TRADE_ACTION_DEAL, "symbol": symbol,
        "volume": float(lot),
        "type": mt5.ORDER_TYPE_BUY if side == "buy" else mt5.ORDER_TYPE_SELL,
        "price": price, "sl": float(sl), "tp": float(tp),
        "deviation": 30, "magic": magic, "comment": comment[:31],
        "type_time": mt5.ORDER_TIME_GTC, "type_filling": mt5.ORDER_FILLING_IOC,
    }
    result = mt5.order_send(req)
    if result is None or result.retcode != mt5.TRADE_RETCODE_DONE:
        raise RuntimeError(f"Order failed: {result.retcode if result else 'None'}")
    return result


def has_position(symbol, magic):
    positions = mt5.positions_get(symbol=symbol)
    return any(p.magic == magic for p in positions) if positions else False