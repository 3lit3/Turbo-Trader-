"""All configurable parameters. Modify here to change risk and behavior."""

# ---- MT5 ----
# Deriv Volatility Indices common symbols (actual names may vary by account type)
SYMBOLS = [
    "Volatility 10 Index",
    "Volatility 25 Index",
    "Volatility 50 Index",
    "Volatility 75 Index",
    "Volatility 100 Index",
]
TIMEFRAME_HTF = "4H"
TIMEFRAME_LTF = "1H"
MAGIC = 20241206
HTF_BARS = 300
LTF_BARS = 600

# ---- Strategy ----
OB_LOOKBACK = 60
SWING_LOOKBACK = 20
ATR_PERIOD = 14
MIN_OB_ATR_RATIO = 0.5
SL_ATR_MULTIPLIER = 1.0      # SL = 1 ATR from entry (your requirement)
MAX_SPREAD_POINTS = 50

# ---- Risk (user configurable) ----
# DEFAULT_RISK_PCT = 0.01      # 1%
# ALLOW_CONCURRENT = True      # Allow concurrent trades

# ---- Telegram ----
TELEGRAM_BOT_TOKEN = ""       # set your token locally; never commit it
TELEGRAM_CHAT_ID = "291424412"           # Your user ID or group ID
TELEGRAM_APPROVAL_TIMEOUT = 300             # Approval timeout (seconds)

# ---- Web Dashboard ----
DASHBOARD_HOST = "0.0.0.0"
DASHBOARD_PORT = 5000

# ---- Execution ----
# DRY_RUN = True               # True = no real orders sent
LOOP_SECONDS = 60