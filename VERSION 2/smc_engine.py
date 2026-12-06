"""SMC signal engine: HTF bias -> LTF Order Block -> engulfing trigger."""
import pandas as pd
import numpy as np


def get_htf_bias(df_htf: pd.DataFrame) -> str:
    df = df_htf.copy()
    df["ema20"] = df["close"].ewm(span=20, adjust=False).mean()
    df["ema50"] = df["close"].ewm(span=50, adjust=False).mean()
    last = df.iloc[-1]
    if last["close"] > last["ema20"] > last["ema50"]:
        return "bullish"
    if last["close"] < last["ema20"] < last["ema50"]:
        return "bearish"
    return "neutral"


def last_swing_low(df_htf: pd.DataFrame, lookback: int = 20):
    lows = df_htf["low"].values
    for i in range(len(lows) - 2, lookback, -1):
        left = lows[i - lookback:i]
        right = lows[i + 1:min(i + 1 + lookback, len(lows))]
        if len(left) and len(right) and lows[i] == min(left) and lows[i] <= min(right):
            return float(lows[i])
    return None


def last_swing_high(df_htf: pd.DataFrame, lookback: int = 20):
    highs = df_htf["high"].values
    for i in range(len(highs) - 2, lookback, -1):
        left = highs[i - lookback:i]
        right = highs[i + 1:min(i + 1 + lookback, len(highs))]
        if len(left) and len(right) and highs[i] == max(left) and highs[i] >= max(right):
            return float(highs[i])
    return None


def find_order_block(df_ltf: pd.DataFrame, bias: str, lookback: int = 60):
    n = len(df_ltf)
    for i in range(n - 2, max(0, n - lookback), -1):
        c = df_ltf.iloc[i]
        future = df_ltf.iloc[i + 1:]
        if bias == "bearish" and c["close"] > c["open"]:
            if len(future) and future["low"].min() < c["low"] and future["close"].max() < c["high"]:
                return {"type": "bearish_ob", "high": float(c["high"]),
                        "low": float(c["low"]), "index": i}
        if bias == "bullish" and c["close"] < c["open"]:
            if len(future) and future["high"].max() > c["high"] and future["close"].min() > c["low"]:
                return {"type": "bullish_ob", "high": float(c["high"]),
                        "low": float(c["low"]), "index": i}
    return None


def is_bearish_engulfing(prev, curr):
    return (prev["close"] > prev["open"] and curr["close"] < curr["open"]
            and curr["open"] >= prev["close"] and curr["close"] <= prev["open"])


def is_bullish_engulfing(prev, curr):
    return (prev["close"] < prev["open"] and curr["close"] > curr["open"]
            and curr["open"] <= prev["close"] and curr["close"] >= prev["open"])


def check_entry(df_ltf: pd.DataFrame, ob: dict, bias: str) -> str:
    if ob is None or len(df_ltf) < 2:
        return "wait"
    curr, prev = df_ltf.iloc[-1], df_ltf.iloc[-2]
    if bias == "bearish":
        if curr["high"] < ob["low"]:
            return "wait"
        if curr["close"] > ob["high"]:
            return "invalid"
        if is_bearish_engulfing(prev, curr) and curr["close"] <= ob["low"]:
            return "valid"
    if bias == "bullish":
        if curr["low"] > ob["high"]:
            return "wait"
        if curr["close"] < ob["low"]:
            return "invalid"
        if is_bullish_engulfing(prev, curr) and curr["close"] >= ob["high"]:
            return "valid"
    return "wait"