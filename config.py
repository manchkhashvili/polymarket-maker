"""Configuration for the bot. All knobs live here.

Change values, restart the bot. Logic stays in quotes.py and bot.py.
"""

# ---------------------------------------------------------------------------
# Market — the one we're quoting
# ---------------------------------------------------------------------------

MARKET = {
    "question": "Will the price of Bitcoin be above $80,000 on May 12?",
    "strike": 80000.0,
    "condition_id": "0x1de721694086a3b2593b8c3913dbd170ae1f4a61d38a8d51aa867cd926dd2303",
    "yes_token_id": "11634396538218107281135357163478170594081093602304382685782922310980383522085",
    "no_token_id": "44834907847934266838952239340644968889872269175657448803345123831641867940278",
    "tick_size": 0.01,
    "order_min_size": 5,
    "neg_risk": False,
    "expiry_iso": "2026-05-12T16:00:00Z",
}
# Which side we quote in v1. "YES" only.
QUOTE_TOKEN = "yes_token_id"

# ---------------------------------------------------------------------------
# Book filtering — ignore noise orders smaller than this in dollar notional.
# Best bid/ask used in mid calculation come from the *filtered* book.
# ---------------------------------------------------------------------------

MIN_BOOK_LEVEL_NOTIONAL_USD = 50.0

# ---------------------------------------------------------------------------
# Bands — three per side, mirrored buy/sell.
#
# Margins are PERCENTAGE OFFSETS from mid. So minMargin=0.01 = 1% from mid.
#   Buy bands sit BELOW mid by minMargin..maxMargin.
#   Sell bands sit ABOVE mid by minMargin..maxMargin.
# Amounts are DOLLAR NOTIONAL (not shares).
# ---------------------------------------------------------------------------
# ---------------------------------------------------------------------------
# Bands — applied to BOTH the YES book and NO book independently.
# Margins are PERCENTAGE OFFSETS from each book's local mid.
# Amounts are DOLLAR NOTIONAL.
# ---------------------------------------------------------------------------

BUY_BANDS = [
    {"min_margin": 0.015, "avg_margin": 0.02, "max_margin": 0.03,
     "cascade_step_ticks": None,  # band 0 uses % even in low regime
     "min_amount": 5.0, "avg_amount": 5.0, "max_amount": 10.0},
    {"min_margin": 0.03, "avg_margin": 0.04, "max_margin": 0.06,
     "cascade_step_ticks": 1,  # 1 tick below band 0
     "min_amount": 10.0, "avg_amount": 10.0, "max_amount": 20.0},
    {"min_margin": 0.06, "avg_margin": 0.08, "max_margin": 0.10,
     "cascade_step_ticks": 2,  # 2 ticks below band 1
     "min_amount": 15.0, "avg_amount": 15.0, "max_amount": 30.0},
]

# Both YES and NO use the same bands. We only quote BUY orders on each.
# (No SELL orders — selling requires owned inventory; v1 stays buy-only.)

POSITION_LIMIT_USD = 80.0  # max long per token

# ---------------------------------------------------------------------------
# Halt conditions
# ---------------------------------------------------------------------------

# Don't quote markets where mid is too close to 0 or 1 (bad economics)
MID_QUOTING_RANGE = (0.10, 0.90)

# Halt when fair value disagrees with book mid by this many ticks
FV_HALT_TICKS = 5

# Halt when one side of the filtered book has no liquidity at all
HALT_ON_EMPTY_FILTERED_BOOK = True

# ---------------------------------------------------------------------------
# Loop & lifecycle
# ---------------------------------------------------------------------------

POLL_INTERVAL_SEC = 3
HEARTBEAT_INTERVAL_SEC = 5

# Time-to-expiry shutdown
STOP_NEW_ORDERS_BEFORE_EXPIRY_HOURS = 5
CANCEL_ALL_BEFORE_EXPIRY_HOURS = 2

# Dry-run flag — when True, log decisions but don't place real orders
DRY_RUN = False