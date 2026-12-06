"""Telegram approval bot + risk commands."""
import asyncio
import logging
from telegram import InlineKeyboardButton, InlineKeyboardMarkup, Update
from telegram.ext import (
    ApplicationBuilder, CallbackQueryHandler, CommandHandler, ContextTypes,
)
import risk_state

log = logging.getLogger(__name__)
_pending = {}


async def _button_callback(update: Update, context: ContextTypes.DEFAULT_TYPE):
    q = update.callback_query
    await q.answer()
    data = q.data or ""
    if ":" not in data:
        return
    decision, sig_id = data.split(":", 1)
    if sig_id not in _pending:
        await q.edit_message_text("This signal has expired or been processed.")
        return
    fut = _pending.pop(sig_id)
    if not fut.done():
        fut.set_result(decision == "approve")
    await q.edit_message_text(
        f"Signal {sig_id}: {decision.upper()}\n"
        + ("Order will be executed." if decision == "approve" else "Signal rejected.")
    )


async def _cmd_help(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    await update.message.reply_text(
        "Commands:\n"
        "/status — current risk settings\n"
        "/risk <pct> — set risk %, e.g. /risk 1.5 (0.1–10)\n"
        "/concurrent on|off\n"
        "/dryrun on|off\n"
        "/pause — block new signals\n"
        "/resume — unblock\n"
        "/help — this message"
    )


async def _cmd_status(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    s = risk_state.get_all()
    await update.message.reply_text(
        f"risk_pct: {s['risk_pct']*100:.2f}%\n"
        f"allow_concurrent: {s['allow_concurrent']}\n"
        f"dry_run: {s['dry_run']}\n"
        f"paused: {s['paused']}"
    )


async def _cmd_setrisk(update: Update, ctx: ContextTypes.DEFAULT_TYPE):
    if not ctx.args:
        await update.message.reply_text("Usage: /risk 1.5  (0.1 to 10)")
        return
    try:
        pct = float(ctx.args[0])
    except ValueError:
        await update.message.reply_text("Risk must be a number (percent).")
        return
    ok, err = risk_state.set_value("risk_pct", pct / 100)
    if ok:
        await update.message.reply_text(f"✅ Risk set to {pct:.2f}%")
    else:
        await update.message.reply_text(f"❌ {err}")


async def _cmd_bool(update: Update, ctx: ContextTypes.DEFAULT_TYPE, key: str, label: str):
    if not ctx.args or ctx.args[0].lower() not in ("on", "off"):
        await update.message.reply_text(f"Usage: /{label} on|off")
        return
    val = ctx.args[0].lower() == "on"
    ok, err = risk_state.set_value(key, val)
    await update.message.reply_text(
        f"✅ {key} = {val}" if ok else f"❌ {err}"
    )


async def _cmd_concurrent(update, ctx):
    await _cmd_bool(update, ctx, "allow_concurrent", "concurrent")


async def _cmd_dryrun(update, ctx):
    await _cmd_bool(update, ctx, "dry_run", "dryrun")


async def _cmd_pause(update, ctx):
    risk_state.set_value("paused", True)
    await update.message.reply_text("⏸ Bot paused. New signals will be skipped.")


async def _cmd_resume(update, ctx):
    risk_state.set_value("paused", False)
    await update.message.reply_text("▶️ Bot resumed.")


class TelegramService:
    def __init__(self, token):
        self.app = ApplicationBuilder().token(token).build()
        self.app.add_handler(CallbackQueryHandler(_button_callback))
        self.app.add_handler(CommandHandler("start", _cmd_help))
        self.app.add_handler(CommandHandler("help", _cmd_help))
        self.app.add_handler(CommandHandler("status", _cmd_status))
        self.app.add_handler(CommandHandler("risk", _cmd_setrisk))
        self.app.add_handler(CommandHandler("setrisk", _cmd_setrisk))
        self.app.add_handler(CommandHandler("concurrent", _cmd_concurrent))
        self.app.add_handler(CommandHandler("dryrun", _cmd_dryrun))
        self.app.add_handler(CommandHandler("pause", _cmd_pause))
        self.app.add_handler(CommandHandler("resume", _cmd_resume))

    async def start(self):
        await self.app.initialize()
        await self.app.start()
        await self.app.updater.start_polling()

    async def stop(self):
        await self.app.updater.stop()
        await self.app.stop()
        await self.app.shutdown()

    async def request_approval(self, signal):
        sig_id = signal["id"]
        fut = asyncio.get_event_loop().create_future()
        _pending[sig_id] = fut
        kb = InlineKeyboardMarkup([[
            InlineKeyboardButton("✅ Approve", callback_data=f"approve:{sig_id}"),
            InlineKeyboardButton("❌ Reject", callback_data=f"reject:{sig_id}"),
        ]])
        text = (
            f"📊 Signal: {signal['symbol']}\n"
            f"Direction: {signal['side'].upper()}\n"
            f"Entry: {signal['entry']:.5f}\n"
            f"SL (1 ATR): {signal['sl']:.5f}\n"
            f"TP: {signal['tp']:.5f}\n"
            f"Lot: {signal['lot']}\n"
            f"Risk: {signal['risk_pct']*100:.2f}%"
        )
        await self.app.bot.send_message(
            chat_id=signal["chat_id"], text=text,
            reply_markup=kb, parse_mode=None
        )
        try:
            return await asyncio.wait_for(fut, timeout=signal["timeout"])
        except asyncio.TimeoutError:
            _pending.pop(sig_id, None)
            await self.app.bot.send_message(
                chat_id=signal["chat_id"],
                text=f"Signal {sig_id} timed out."
            )
            return False

    async def notify(self, chat_id, text):
        await self.app.bot.send_message(chat_id=chat_id, text=text)