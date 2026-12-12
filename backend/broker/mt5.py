"""MetaTrader 5 adapter.

Only the bridge process should own this connection. Imports are lazy so the
application still runs (in simulator mode) when MT5 is not installed.
"""
from __future__ import annotations

import logging
from datetime import datetime, timedelta

from backend.broker.base import OrderResult
from backend.config import Settings
from backend.core.models import (
    AccountSnapshot,
    Bar,
    ClosedTrade,
    Direction,
    Position,
    Quote,
    SymbolSpec,
)

log = logging.getLogger(__name__)

TF = {
    "M1": "TIMEFRAME_M1",
    "M5": "TIMEFRAME_M5",
    "M15": "TIMEFRAME_M15",
    "H1": "TIMEFRAME_H1",
    "H4": "TIMEFRAME_H4",
}


def _mt5():
    import MetaTrader5 as mt5  # noqa: PLC0415
    return mt5


class MT5Broker:
    name = "mt5"

    def __init__(self, settings: Settings) -> None:
        self.settings = settings
        self.connected = False
        self._specs: dict[str, SymbolSpec] = {}
        self._selected: set[str] = set()

    # ------------------------------------------------------------------
    def connect(self) -> bool:
        mt5 = _mt5()
        kwargs = {}
        if self.settings.mt5_terminal_path:
            kwargs["path"] = self.settings.mt5_terminal_path
        if self.settings.mt5_login:
            kwargs.update(
                login=int(self.settings.mt5_login),
                password=self.settings.mt5_password,
                server=self.settings.mt5_server,
            )
        ok = mt5.initialize(**kwargs) if kwargs else mt5.initialize()
        if not ok:
            log.error("MT5 initialize failed: %s", mt5.last_error())
            self.connected = False
            return False
        info = mt5.terminal_info()
        self.connected = bool(info and info.connected)
        if not self.connected:
            log.error("MT5 terminal not connected: %s", mt5.last_error())
        elif info is not None and not info.trade_allowed:
            log.warning(
                "MT5 connected but AutoTrading is disabled in the terminal; "
                "orders will be refused with retcode 10027"
            )
        return self.connected

    def trade_allowed(self) -> bool | None:
        """Terminal AutoTrading state (None when MT5 is unavailable)."""
        try:
            info = _mt5().terminal_info()
        except Exception:  # noqa: BLE001
            return None
        return None if info is None else bool(info.trade_allowed)

    def shutdown(self) -> None:
        try:
            _mt5().shutdown()
        except Exception:  # noqa: BLE001
            pass
        self.connected = False

    def _ensure(self) -> bool:
        mt5 = _mt5()
        if not self.connected:
            return False
        info = mt5.terminal_info()
        self.connected = bool(info and info.connected)
        if self.connected and info is not None and not info.trade_allowed:
            log.warning(
                "MT5 Algo Trading is disabled in the terminal "
                "(AutoTrading button off or Tools > Options > Expert Advisors); "
                "orders will be refused with retcode 10027"
            )
        return self.connected

    @staticmethod
    def _trade_blocked_reason(mt5) -> str | None:
        info = mt5.terminal_info()
        if info is not None and not info.trade_allowed:
            return (
                "AutoTrading is disabled in the MT5 terminal: click the "
                "AutoTrading button (or Tools > Options > Expert Advisors > "
                "Allow algorithmic trading), then retry"
            )
        account = mt5.account_info()
        if account is not None and not account.trade_allowed:
            return "trading is not allowed on this account/session; check the Deriv terminal"
        return None

    def account(self) -> AccountSnapshot:
        mt5 = _mt5()
        info = mt5.account_info()
        if info is None:
            raise RuntimeError(f"account_info failed: {mt5.last_error()}")
        return AccountSnapshot(
            balance=float(info.balance), equity=float(info.equity),
            margin=float(info.margin), free_margin=float(info.margin_free),
            currency=info.currency, leverage=int(info.leverage),
        )

    # ------------------------------------------------------------------
    def symbols(self) -> list[SymbolSpec]:
        mt5 = _mt5()
        out: list[SymbolSpec] = []
        for info in mt5.symbols_get() or []:
            spec = self._to_spec(info)
            if spec is not None:
                out.append(spec)
        out.sort(key=lambda s: s.symbol)
        return out

    def _to_spec(self, info) -> SymbolSpec | None:
        try:
            tick_value = float(getattr(info, "trade_tick_value_loss", 0) or 0)
            if tick_value <= 0:
                tick_value = float(getattr(info, "trade_tick_value", 0) or 0)
            if tick_value <= 0 or info.trade_tick_size <= 0:
                log.warning("Skipping %s: invalid tick metadata", info.name)
                return None
            spec = SymbolSpec(
                symbol=info.name,
                name=info.name,
                path=info.path,
                digits=int(info.digits),
                point=float(info.point),
                tick_size=float(info.trade_tick_size),
                tick_value_loss=tick_value,
                contract_size=float(getattr(info, "trade_contract_size", 1.0) or 1.0),
                volume_min=float(info.volume_min),
                volume_step=float(info.volume_step),
                volume_max=float(info.volume_max),
                stops_level=int(info.trade_stops_level),
                freeze_level=int(info.trade_freeze_level),
                filling_mode=int(info.filling_mode),
                spread_points=float(max(1, info.spread)),
                currency=getattr(info, "currency_profit", "USD"),
                margin_rate=float(getattr(info, "margin_initial", 0.0) or 0.0),
            )
            self._specs[spec.symbol] = spec
            return spec
        except Exception as exc:  # noqa: BLE001
            log.warning("Skipping %s: %s", getattr(info, "name", "?"), exc)
            return None

    def _ensure_symbol(self, symbol: str) -> bool:
        """Deriv returns no ticks until a symbol is subscribed in Market Watch."""
        if symbol in self._selected:
            return True
        mt5 = _mt5()
        info = mt5.symbol_info(symbol)
        if info is None:
            return False
        if not info.visible:
            if not mt5.symbol_select(symbol, True):
                log.warning("Could not select %s in Market Watch", symbol)
                return False
            info = mt5.symbol_info(symbol)
        self._selected.add(symbol)
        return info is not None

    def spec(self, symbol: str) -> SymbolSpec | None:
        if symbol in self._specs:
            return self._specs[symbol]
        mt5 = _mt5()
        info = mt5.symbol_info(symbol)
        return self._to_spec(info) if info else None

    def rates(self, symbol: str, timeframe: str, count: int) -> list[Bar]:
        mt5 = _mt5()
        self._ensure_symbol(symbol)
        tf = getattr(mt5, TF.get(timeframe.upper(), "TIMEFRAME_H1"))
        # position 0 is the still-forming bar; start at 1, the last closed bar.
        rows = mt5.copy_rates_from_pos(symbol, tf, 1, count)
        if rows is None:
            log.warning("copy_rates_from_pos(%s) failed: %s", symbol, mt5.last_error())
            return []
        return [
            Bar(time=int(r["time"]), open=float(r["open"]), high=float(r["high"]),
                low=float(r["low"]), close=float(r["close"]),
                tick_volume=int(r["tick_volume"]), spread=int(r["spread"]))
            for r in rows
        ]

    def tick(self, symbol: str) -> Quote | None:
        mt5 = _mt5()
        self._ensure_symbol(symbol)
        tick = mt5.symbol_info_tick(symbol)
        if tick is None:
            return None
        info = mt5.symbol_info(symbol)
        spread_points = 0.0
        if info and info.point > 0:
            spread_points = max(0.0, (tick.ask - tick.bid) / info.point)
        if tick.bid <= 0 or tick.ask <= 0:
            return None
        return Quote(symbol=symbol, bid=float(tick.bid), ask=float(tick.ask),
                     time=int(tick.time), spread_points=spread_points)

    # ------------------------------------------------------------------
    def place_market(self, *, signal_id: str, symbol: str, direction: Direction,
                     volume: float, stop_loss: float, take_profit: float,
                     comment: str = "") -> OrderResult:
        mt5 = _mt5()
        if not self._ensure():
            return OrderResult(False, message="MT5 not connected")
        blocked = self._trade_blocked_reason(mt5)
        if blocked:
            return OrderResult(False, message=blocked, retcode=10027)
        self._ensure_symbol(symbol)
        tick = mt5.symbol_info_tick(symbol)
        info = mt5.symbol_info(symbol)
        if tick is None or info is None:
            return OrderResult(False, message="symbol unavailable")
        price = float(tick.ask if direction is Direction.BULL else tick.bid)

        flags = int(info.filling_mode)
        if flags & 2:
            filling = mt5.ORDER_FILLING_IOC
        elif flags & 1:
            filling = mt5.ORDER_FILLING_FOK
        else:
            filling = mt5.ORDER_FILLING_RETURN

        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "symbol": symbol,
            "volume": float(volume),
            "type": mt5.ORDER_TYPE_BUY if direction is Direction.BULL else mt5.ORDER_TYPE_SELL,
            "price": price,
            "sl": float(stop_loss),
            "tp": float(take_profit),
            "deviation": 20,
            "magic": 20261206,
            "comment": f"SMC-{signal_id[:8]}" if comment == "" else comment[:31],
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": filling,
        }
        result = mt5.order_send(request)
        if result is None:
            return OrderResult(False, message=f"order_send failed: {mt5.last_error()}")
        ok = result.retcode in (mt5.TRADE_RETCODE_DONE, mt5.TRADE_RETCODE_DONE_PARTIAL,
                                mt5.TRADE_RETCODE_PLACED)
        return OrderResult(
            ok=ok,
            ticket=int(result.order) if result.order else None,
            price=float(getattr(result, "price", price) or price),
            message=f"{result.retcode}: {result.comment}",
            retcode=int(result.retcode),
            volume=float(getattr(result, "volume", 0.0) or 0.0),
        )

    def positions(self) -> list[Position]:
        mt5 = _mt5()
        out: list[Position] = []
        for p in mt5.positions_get() or []:
            out.append(Position(
                ticket=int(p.ticket),
                symbol=p.symbol,
                direction=Direction.BULL if p.type == mt5.POSITION_TYPE_BUY else Direction.BEAR,
                volume=float(p.volume),
                entry=float(p.price_open),
                sl=float(p.sl),
                tp=float(p.tp),
                open_time=int(p.time),
                comment=p.comment,
                magic=int(p.magic),
                profit=float(p.profit),
                current_price=float(p.price_current),
            ))
        return out

    def close_position(self, ticket: int) -> OrderResult:
        mt5 = _mt5()
        blocked = self._trade_blocked_reason(mt5)
        if blocked:
            return OrderResult(False, message=blocked, retcode=10027)
        found = mt5.positions_get(ticket=int(ticket))
        if not found:
            return OrderResult(False, message="position not found")
        p = found[0]
        tick = mt5.symbol_info_tick(p.symbol)
        if tick is None:
            return OrderResult(False, message="no tick")
        buy = p.type == mt5.POSITION_TYPE_BUY
        request = {
            "action": mt5.TRADE_ACTION_DEAL,
            "position": int(ticket),
            "symbol": p.symbol,
            "volume": float(p.volume),
            "type": mt5.ORDER_TYPE_SELL if buy else mt5.ORDER_TYPE_BUY,
            "price": float(tick.bid if buy else tick.ask),
            "deviation": 20,
            "magic": 20261206,
            "comment": "SMC manual close",
            "type_time": mt5.ORDER_TIME_GTC,
            "type_filling": mt5.ORDER_FILLING_IOC,
        }
        result = mt5.order_send(request)
        if result is None:
            return OrderResult(False, message=str(mt5.last_error()))
        return OrderResult(
            ok=result.retcode == mt5.TRADE_RETCODE_DONE,
            ticket=int(ticket), price=float(getattr(result, "price", 0.0) or 0.0),
            message=f"{result.retcode}: {result.comment}", retcode=int(result.retcode),
        )

    def closed_trade(self, ticket: int) -> ClosedTrade | None:
        mt5 = _mt5()
        try:
            deals = mt5.history_deals_get(position=int(ticket))
        except TypeError:
            deals = None
        if not deals:
            date_from = datetime.now() - timedelta(days=30)
            deals = mt5.history_deals_get(date_from, datetime.now() + timedelta(days=1))
            deals = [d for d in (deals or []) if int(getattr(d, "position_id", 0)) == int(ticket)]
        if not deals:
            return None
        pnl = sum(float(d.profit) + float(d.swap) + float(d.commission) for d in deals)
        last = deals[-1]
        comment = (last.comment or "").lower()
        reason = "SL" if "sl" in comment else "TP" if "tp" in comment else "closed"
        return ClosedTrade(
            ticket=int(ticket), symbol=last.symbol,
            direction=Direction.BULL if last.type == mt5.DEAL_TYPE_BUY else Direction.BEAR,
            volume=float(last.volume), entry=0.0, exit_price=float(last.price),
            pnl=round(pnl, 2), reason=reason, close_time=int(last.time),
        )

    def advance(self) -> list[str]:
        return []
