"""Application settings and strategy parameter snapshots.

Every trading-behaviour value lives here with an explicit default. Dashboard
updates are validated through :class:`Settings` and persisted by the
:class:`~backend.services.config_store.ConfigStore`.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

from backend.strategy.timeframes import TimeframeConfig, resolve

BASE_DIR = Path(__file__).resolve().parent.parent

#: Selectable trade-direction filters (stored code -> dashboard label).
TRADE_DIRECTIONS: dict[str, str] = {
    "BOTH": "Both (BUY & SELL)",
    "BULL": "Bullish Only (BUY)",
    "BEAR": "Bearish Only (SELL)",
}


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        env_file=BASE_DIR / ".env",
        env_file_encoding="utf-8",
        # Treat `KEY=` in .env as unset instead of trying to parse "" as an int.
        env_ignore_empty=True,
        extra="ignore",
        case_sensitive=False,
    )

    # -- infrastructure -----------------------------------------------------
    app_name: str = "Chris Turbo SMC Assistant"
    host: str = "127.0.0.1"
    port: int = 8000
    log_level: str = "INFO"
    database_path: Path = BASE_DIR / "data" / "trading.db"

    broker: Literal["sim", "mt5"] = "sim"
    trading_mode: Literal["demo", "live"] = "demo"
    live_trading_enabled: bool = False
    kill_switch: bool = False

    # -- MT5 ----------------------------------------------------------------
    mt5_login: int | None = None
    mt5_password: str = ""
    mt5_server: str = ""
    mt5_terminal_path: str = ""

    # -- symbol discovery ---------------------------------------------------
    symbol_regex: str = r"^Volatility .* Index$"
    include_1s: bool = True
    max_symbols: int = 30

    # -- strategy -----------------------------------------------------------
    # Complete, mutually exclusive timeframe mapping. The entry timeframe is
    # part of the selection and is never mixed between configurations:
    #   A = H1 trend  · M15 order blocks · M5 entry   (default)
    #   B = H4 trend  · H1  order blocks · M15 entry
    timeframe_config: Literal["A", "B"] = "A"
    # Which trade directions may produce proposals. Analysis still tracks both
    # sides; the filter is applied before a proposal is generated.
    #   BULL = BUY only, BEAR = SELL only, BOTH = BUY & SELL (default)
    trade_direction: Literal["BULL", "BEAR", "BOTH"] = "BOTH"
    swing_k_h4: int = 2  # trend swing confirmation when the trend TF is H4
    swing_k_h1: int = 2  # trend TF H1 (config A) / order-block TF H1 (config B)
    swing_k_m15: int = 2  # order-block TF M15 (config A)
    break_buffer_atr: float = 0.10
    # Counted in trend-timeframe bars; 0 = disabled.
    bias_max_age_h4_bars: int = 0
    disp_body_atr: float = 0.80
    disp_leg_atr: float = 1.50
    ob_lookback_bars: int = 5
    ob_zone_mode: Literal["range", "body"] = "range"
    # Optional breaker-block reversal: a failed OB (completed OB-timeframe
    # close beyond its boundary) forms an opposite-direction breaker OB from
    # the same zone, traded with the normal entry logic.
    breaker_blocks_enabled: bool = False
    reject_wick_ratio: float = 0.50
    reject_close_location: float = 0.50
    reject_max_body_ratio: float = 0.50
    # Minimum penetration into the order block, relative to its full height.
    reject_min_penetration: float = 0.50
    require_rejection_body: bool = True
    require_with_trend: bool = True
    engulf_close_beyond_high: bool = False
    atr_period: int = 14
    atr_sl_mult: float = 0.25
    # Independent ATR toggles. Neither affects trend, order-block or candle
    # detection; they only gate signal acceptance and stop placement.
    atr_vol_filter_enabled: bool = True
    atr_sl_buffer_enabled: bool = True
    min_sl_atr: float = 0.25
    max_sl_atr: float = 3.0
    min_rr: float = 1.5
    tp_lookback_h4: int = 20
    tp_recent_lookback_bars: int = 30
    signal_ttl_minutes: int = 15
    max_price_drift_atr: float = 1.0

    # -- risk ---------------------------------------------------------------
    risk_per_trade_pct: float = 1.0
    max_aggregate_risk_pct: float = 3.0
    max_concurrent_trades: int = 5
    max_trades_per_symbol: int = 1
    # Spread guard. Points are broker/instrument specific (Deriv Volatility
    # indices range from tens to thousands of points), so the primary check is
    # a percentage of price. Set max_spread_points > 0 for an optional absolute
    # backstop; 0 disables it.
    max_spread_pct: float = 0.10
    max_spread_points: float = 0.0
    min_free_margin_pct: float = 30.0
    vol_sma_period: int = 50
    vol_low_threshold: float = 0.7
    vol_high_threshold: float = 1.5
    allowed_volatility: list[str] = Field(default_factory=lambda: ["normal", "elevated"])
    # Minimum completed-trade sample before a recommendation is more than
    # "insufficient data".
    min_sample_trades: int = 20
    # Backtest assumptions only; live execution uses the broker's real costs.
    commission_per_lot: float = 0.0
    slippage_points: float = 0.0
    session_enabled: bool = False
    session_start_utc: int = 0   # hour
    session_end_utc: int = 24    # hour

    # -- scanner ------------------------------------------------------------
    scan_interval_seconds: int = 20
    price_interval_seconds: int = 3
    # Base timeframe is M5: 6000 M5 bars = 500 H1 bars of warm-up.
    history_bars: int = 6000
    warmup_bars: int = 300
    sim_bar_seconds: float = 3.0
    sim_history_bars: int = 4000
    sim_seed: int = 7
    # Freeze simulated time while a proposal is awaiting approval. Without this
    # an accelerated simulator moves price past the drift tolerance before a
    # human can click Approve, making the demo flow impossible.
    sim_pause_on_pending: bool = True
    monitored_symbols: list[str] = Field(default_factory=list)  # see symbols_configured
    # False = nothing configured yet, monitor every discovered instrument.
    # True  = honour monitored_symbols exactly (an empty list means none).
    symbols_configured: bool = False

    # -- dashboard ----------------------------------------------------------
    dashboard_username: str = "trader"
    dashboard_password: str = ""

    # -- telegram -----------------------------------------------------------
    telegram_enabled: bool = True
    telegram_bot_token: str = ""  # set TELEGRAM_BOT_TOKEN in .env, never commit it
    telegram_allowed_user_ids: str = "291424412, 5025030819, 212295642"  # comma separated

    # ----------------------------------------------------------------------
    @field_validator("mt5_login", mode="before")
    @classmethod
    def _blank_login(cls, v: object) -> object:
        if isinstance(v, str) and not v.strip():
            return None
        return v

    @field_validator("symbol_regex")
    @classmethod
    def _valid_regex(cls, v: str) -> str:
        re.compile(v)
        return v

    @field_validator("timeframe_config", mode="before")
    @classmethod
    def _upper_timeframe_config(cls, v: object) -> object:
        return v.strip().upper() if isinstance(v, str) else v

    @field_validator("trade_direction", mode="before")
    @classmethod
    def _upper_trade_direction(cls, v: object) -> object:
        if not isinstance(v, str):
            return v
        value = v.strip().upper()
        # Accept the dashboard's natural wording as well as the stored codes.
        aliases = {"BUY": "BULL", "BULLISH": "BULL", "SELL": "BEAR",
                   "BEARISH": "BEAR", "BUY & SELL": "BOTH", "BUY AND SELL": "BOTH"}
        return aliases.get(value, value)

    @field_validator("allowed_volatility")
    @classmethod
    def _valid_vol_buckets(cls, v: list[str]) -> list[str]:
        valid = {"low", "normal", "elevated"}
        cleaned = [x.lower() for x in v]
        if not set(cleaned) <= valid:
            raise ValueError(f"allowed_volatility must be a subset of {sorted(valid)}")
        return cleaned

    @model_validator(mode="after")
    def _check_bounds(self) -> "Settings":
        if self.risk_per_trade_pct <= 0 or self.risk_per_trade_pct > 10:
            raise ValueError("risk_per_trade_pct must be in (0, 10]")
        if self.max_aggregate_risk_pct < self.risk_per_trade_pct:
            raise ValueError("max_aggregate_risk_pct must be >= risk_per_trade_pct")
        if self.atr_sl_mult <= 0:
            raise ValueError("atr_sl_mult must be > 0")
        if self.atr_period < 2:
            raise ValueError("atr_period must be >= 2")
        if self.vol_low_threshold >= self.vol_high_threshold:
            raise ValueError("vol_low_threshold must be < vol_high_threshold")
        if self.min_rr <= 0:
            raise ValueError("min_rr must be > 0")
        if self.session_end_utc <= self.session_start_utc:
            raise ValueError("session_end_utc must be > session_start_utc")
        if self.sim_bar_seconds < 0.25:
            raise ValueError("sim_bar_seconds must be >= 0.25")
        if self.max_spread_pct < 0 or self.max_spread_points < 0:
            raise ValueError("spread limits must be >= 0")
        if not 0 <= self.reject_min_penetration <= 1:
            raise ValueError("reject_min_penetration must be in [0, 1]")
        if self.swing_k_m15 < 1:
            raise ValueError("swing_k_m15 must be >= 1")
        if self.swing_k_h1 < 1:
            raise ValueError("swing_k_h1 must be >= 1")
        if self.swing_k_h4 < 1:
            raise ValueError("swing_k_h4 must be >= 1")
        return self

    # -- derived ------------------------------------------------------------
    @property
    def allowed_user_ids(self) -> set[int]:
        out: set[int] = set()
        for chunk in self.telegram_allowed_user_ids.split(","):
            chunk = chunk.strip()
            if chunk:
                out.add(int(chunk))
        return out

    @property
    def is_live(self) -> bool:
        return self.trading_mode == "live" and self.live_trading_enabled

    def timeframes(self) -> TimeframeConfig:
        """Resolved trend / order-block / entry timeframe mapping."""
        return resolve(self.timeframe_config)

    def strategy_params(self) -> "StrategyParams":
        return StrategyParams(
            timeframe_config=self.timeframe_config,
            trade_direction=self.trade_direction,
            swing_k_h4=self.swing_k_h4,
            swing_k_h1=self.swing_k_h1,
            swing_k_m15=self.swing_k_m15,
            break_buffer_atr=self.break_buffer_atr,
            bias_max_age_h4_bars=self.bias_max_age_h4_bars,
            disp_body_atr=self.disp_body_atr,
            disp_leg_atr=self.disp_leg_atr,
            ob_lookback_bars=self.ob_lookback_bars,
            ob_zone_mode=self.ob_zone_mode,
            breaker_blocks_enabled=self.breaker_blocks_enabled,
            reject_wick_ratio=self.reject_wick_ratio,
            reject_close_location=self.reject_close_location,
            reject_max_body_ratio=self.reject_max_body_ratio,
            reject_min_penetration=self.reject_min_penetration,
            require_rejection_body=self.require_rejection_body,
            engulf_close_beyond_high=self.engulf_close_beyond_high,
            atr_period=self.atr_period,
            atr_sl_mult=self.atr_sl_mult,
            atr_vol_filter_enabled=self.atr_vol_filter_enabled,
            atr_sl_buffer_enabled=self.atr_sl_buffer_enabled,
            min_sl_atr=self.min_sl_atr,
            max_sl_atr=self.max_sl_atr,
            min_rr=self.min_rr,
            tp_lookback_h4=self.tp_lookback_h4,
            tp_recent_lookback_bars=self.tp_recent_lookback_bars,
            vol_sma_period=self.vol_sma_period,
            vol_low_threshold=self.vol_low_threshold,
            vol_high_threshold=self.vol_high_threshold,
            allowed_volatility=tuple(self.allowed_volatility),
            require_with_trend=self.require_with_trend,
        )

    def risk_params(self) -> "RiskParams":
        return RiskParams(
            risk_per_trade_pct=self.risk_per_trade_pct,
            max_aggregate_risk_pct=self.max_aggregate_risk_pct,
            max_concurrent_trades=self.max_concurrent_trades,
            max_trades_per_symbol=self.max_trades_per_symbol,
            max_spread_pct=self.max_spread_pct,
            max_spread_points=self.max_spread_points,
            min_free_margin_pct=self.min_free_margin_pct,
            max_price_drift_atr=self.max_price_drift_atr,
            signal_ttl_minutes=self.signal_ttl_minutes,
        )

    def config_hash(self) -> str:
        payload = self.strategy_params().__dict__ | {"risk": self.risk_params().__dict__}
        return hashlib.sha256(json.dumps(payload, sort_keys=True, default=str).encode()).hexdigest()[:16]


@dataclass(frozen=True)
class StrategyParams:
    swing_k_h4: int
    swing_k_h1: int
    swing_k_m15: int
    break_buffer_atr: float
    bias_max_age_h4_bars: int
    disp_body_atr: float
    disp_leg_atr: float
    ob_lookback_bars: int
    ob_zone_mode: str
    reject_wick_ratio: float
    reject_close_location: float
    reject_max_body_ratio: float
    reject_min_penetration: float
    require_rejection_body: bool
    engulf_close_beyond_high: bool
    atr_period: int
    atr_sl_mult: float
    atr_vol_filter_enabled: bool
    atr_sl_buffer_enabled: bool
    min_sl_atr: float
    max_sl_atr: float
    min_rr: float
    tp_lookback_h4: int
    tp_recent_lookback_bars: int
    vol_sma_period: int
    vol_low_threshold: float
    vol_high_threshold: float
    allowed_volatility: tuple[str, ...]
    require_with_trend: bool
    # Default keeps direct StrategyParams(...) construction in tests working.
    timeframe_config: str = "A"
    trade_direction: str = "BOTH"
    breaker_blocks_enabled: bool = False


@dataclass(frozen=True)
class RiskParams:
    risk_per_trade_pct: float
    max_aggregate_risk_pct: float
    max_concurrent_trades: int
    max_trades_per_symbol: int
    max_spread_pct: float
    max_spread_points: float
    min_free_margin_pct: float
    max_price_drift_atr: float
    signal_ttl_minutes: int


#: Fields a dashboard user may change at runtime.
TUNABLE_FIELDS: tuple[str, ...] = (
    "kill_switch",
    "timeframe_config",
    "trade_direction",
    "breaker_blocks_enabled",
    "risk_per_trade_pct",
    "max_aggregate_risk_pct",
    "max_concurrent_trades",
    "max_trades_per_symbol",
    "atr_period",
    "atr_sl_mult",
    "atr_vol_filter_enabled",
    "atr_sl_buffer_enabled",
    "reject_min_penetration",
    "swing_k_m15",
    "swing_k_h1",
    "swing_k_h4",
    "min_rr",
    "max_spread_pct",
    "max_spread_points",
    "vol_low_threshold",
    "vol_high_threshold",
    "allowed_volatility",
    "max_sl_atr",
    "min_sl_atr",
    "signal_ttl_minutes",
    "monitored_symbols",
    "symbols_configured",
    "min_sample_trades",
    "session_enabled",
    "session_start_utc",
    "session_end_utc",
    "max_price_drift_atr",
    "disp_body_atr",
    "disp_leg_atr",
    "require_with_trend",
    "sim_bar_seconds",
    "sim_pause_on_pending",
)
