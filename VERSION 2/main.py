"""Main loop with runtime-configurable risk from dashboard/Telegram."""
import asyncio
import logging
import threading
import uuid
from datetime import datetime

import config
import risk_state
import mt5_scanner as mt5s
from smc_engine import (
    get_htf_bias, find_order_block, check_entry,
    last_swing_low, last_swing_high,
)
from atr_manager import (
    calculate_atr, ob_is_significant, calculate_sl, calculate_position_size,
)
from telegram_bot import TelegramService
from dashboard import run_dashboard, push_status, push_signal

logging.basicConfig(level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s")
log = logging.getLogger("main")


async def scan_once(tg):
    if risk_state.get("paused"):
        log.info("Paused — skipping scan.")
        return

    balance = mt5s.get_balance()
    push_status(len(config.SYMBOLS), balance)
    log.info(f"Scanning {len(config.SYMBOLS)} symbols | balance={balance:.2f} | "
             f"{risk_state.log_summary()}")

    for sym in config.SYMBOLS:
        try:
            if not risk_state.get("allow_concurrent") and mt5s.has_position(sym, config.MAGIC):
                continue

            df_htf = mt5s.get_rates(sym, config.TIMEFRAME_HTF, config.HTF_BARS)
            df_ltf = mt5s.get_rates(sym, config.TIMEFRAME_LTF, config.LTF_BARS)

            bias = get_htf_bias(df_htf)
            if bias == "neutral":
                continue

            ob = find_order_block(df_ltf, bias, config.OB_LOOKBACK)
            if ob is None:
                continue
            atr = calculate_atr(df_ltf, config.ATR_PERIOD)
            if not ob_is_significant(ob, atr, config.MIN_OB_ATR_RATIO):
                continue
            if check_entry(df_ltf, ob, bias) != "valid":
                continue
            if mt5s.get_spread_points(sym) > config.MAX_SPREAD_POINTS:
                continue

            entry = float(df_ltf.iloc[-1]["close"])
            side = "sell" if bias == "bearish" else "buy"
            sl = calculate_sl(entry, side, atr, config.SL_ATR_MULTIPLIER)
            tp = last_swing_low(df_htf, config.SWING_LOOKBACK) if side == "sell" \
                else last_swing_high(df_htf, config.SWING_LOOKBACK)
            if tp is None:
                continue
            if (side == "sell" and tp >= entry) or (side == "buy" and tp <= entry):
                continue

            info = mt5s.get_symbol_info(sym)
            risk_pct = risk_state.get("risk_pct")  # <-- live configurable
            lot = calculate_position_size(
                balance, risk_pct, abs(entry - sl),
                info.trade_tick_size, info.trade_tick_value,
                info.volume_step, info.volume_min, info.volume_max,
            )
            if lot <= 0:
                log.warning(f"{sym}: lot=0 (check tick_value / min_lot)")
                continue

            sig = {
                "id": uuid.uuid4().hex[:8],
                "symbol": sym, "side": side, "entry": entry,
                "sl": sl, "tp": tp, "lot": lot,
                "risk_pct": risk_pct, "chat_id": config.TELEGRAM_CHAT_ID,
                "timeout": config.TELEGRAM_APPROVAL_TIMEOUT,
            }
            push_signal(sig, approval="pending")
            log.info(f"SIGNAL {sig['id']} {sym} {side} lot={lot} "
                     f"entry={entry:.5f} sl={sl:.5f} tp={tp:.5f} risk={risk_pct*100:.2f}%")

            approved = await tg.request_approval(sig)
            push_signal(sig, approval="approved" if approved else "rejected")
            if not approved:
                log.info(f"Signal {sig['id']} rejected/timeout.")
                continue

            dry = risk_state.get("dry_run")
            if dry:
                log.info(f"DRY_RUN: {sig['id']} not executed.")
                await tg.notify(config.TELEGRAM_CHAT_ID,
                                f"🧪 DRY_RUN: {sig['id']} {side.upper()} {sym} (no order)")
            else:
                mt5s.place_order(sym, side, lot, sl, tp, config.MAGIC, f"SMC_{sig['id']}")
                log.info(f"Executed {sig['id']}")
                await tg.notify(config.TELEGRAM_CHAT_ID,
                                f"✅ Executed {sig['id']}: {side.upper()} {sym} lot={lot}")
        except Exception as e:
            log.exception(f"Error on {sym}: {e}")


async def main_async():
    mt5s.connect()
    tg = TelegramService(config.TELEGRAM_BOT_TOKEN)
    await tg.start()

    threading.Thread(
        target=run_dashboard,
        args=(config.DASHBOARD_HOST, config.DASHBOARD_PORT),
        daemon=True,
    ).start()
    log.info(f"Dashboard: http://{config.DASHBOARD_HOST}:{config.DASHBOARD_PORT}")

    try:
        while True:
            await scan_once(tg)
            await asyncio.sleep(config.LOOP_SECONDS)
    except KeyboardInterrupt:
        log.info("Stopping.")
    finally:
        await tg.stop()
        mt5s.shutdown()


if __name__ == "__main__":
    asyncio.run(main_async())