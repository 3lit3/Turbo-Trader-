"""Offline backtester. Run before live execution."""
import argparse
import pandas as pd
from smc_engine import (
    get_htf_bias, find_order_block, check_entry,
    last_swing_low, last_swing_high,
)
from atr_manager import calculate_atr, ob_is_significant, calculate_sl


def load_csv(path):
    df = pd.read_csv(path)
    df["time"] = pd.to_datetime(df["time"])
    return df


def run_backtest(df_htf, df_ltf, warmup=200):
    merged = pd.merge_asof(
        df_ltf.sort_values("time"), df_htf.sort_values("time"),
        on="time", direction="backward", suffixes=("", "_htf")
    ).reset_index(drop=True)

    trades = []
    for i in range(warmup, len(merged)):
        window = merged.iloc[:i + 1]
        htf = df_htf[df_htf["time"] <= window.iloc[-1]["time"]]
        if len(htf) < 100:
            continue
        bias = get_htf_bias(htf)
        if bias == "neutral":
            continue
        ob = find_order_block(window, bias)
        if ob is None:
            continue
        atr = calculate_atr(window)
        if not ob_is_significant(ob, atr):
            continue
        if check_entry(window, ob, bias) != "valid":
            continue

        entry = float(window.iloc[-1]["close"])
        side = "sell" if bias == "bearish" else "buy"
        sl = calculate_sl(entry, side, atr, multiplier=1.0)  # 1 ATR
        tp = (last_swing_low(htf) if side == "sell" else last_swing_high(htf))
        if tp is None:
            continue
        if (side == "sell" and tp >= entry) or (side == "buy" and tp <= entry):
            continue

        outcome, exit_p = "open", None
        for j in range(i + 1, len(merged)):
            bar = merged.iloc[j]
            if side == "sell":
                if bar["high"] >= sl: outcome, exit_p = "loss", sl; break
                if bar["low"] <= tp: outcome, exit_p = "win", tp; break
            else:
                if bar["low"] <= sl: outcome, exit_p = "loss", sl; break
                if bar["high"] >= tp: outcome, exit_p = "win", tp; break
        trades.append({"time": window.iloc[-1]["time"], "side": side,
                       "entry": entry, "sl": sl, "tp": tp,
                       "outcome": outcome, "exit": exit_p})
    return pd.DataFrame(trades)


def summarize(df):
    if df.empty:
        print("No trades.")
        return
    closed = df[df["outcome"].isin(["win", "loss"])]
    if len(closed):
        wins = (closed["outcome"] == "win").sum()
        print(f"Trades: {len(df)} (closed {len(closed)}) | Win rate: {wins/len(closed):.1%}")
    print(df.tail(20).to_string())


if __name__ == "__main__":
    ap = argparse.ArgumentParser()
    ap.add_argument("--htf", required=True)
    ap.add_argument("--ltf", required=True)
    args = ap.parse_args()
    df_htf, df_ltf = load_csv(args.htf), load_csv(args.ltf)
    result = run_backtest(df_htf, df_ltf)
    summarize(result)
    result.to_csv("backtest_trades.csv", index=False)
    print("Saved -> backtest_trades.csv")