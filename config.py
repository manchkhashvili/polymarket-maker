"""Configuration for the bot. All tuning knobs live here.

To pick a new market: run scan_markets.py, paste the printed MARKET block
into this file, then restart the bot.

To tune band sizing or margins: edit BUY_BANDS, restart. No state cleanup
needed — the bot reconciles to whatever orders are on the book.
"""

# ---------------------------------------------------------------------------
# Market — the one we're quoting (paste from scan_markets.py)
# ---------------------------------------------------------------------------

MARKET = {
    "question": 'Will the price of Bitcoin be above $82,000 on May 12?',
    "strike": 82000.0,
    "condition_id": '0x2cd537e81b32d07ba507583845c4e7293a4a2fd31d84ede408bf3ccfaff5ef3b',
    "yes_token_id": '17770279716949306164872169507096729074013047200670657822469590749276437127099',
    "no_token_id": '37886956115397590527830728797017886430856021221904242366134485571645362357104',
    "tick_size": 0.01,
    "order_min_size": 5,
    "neg_risk": False,
    "expiry_iso": '2026-05-12T16:00:00Z',
}

# ---------------------------------------------------------------------------
# Mid computation
# ---------------------------------------------------------------------------

# Drop dust orders below this notional when computing best_bid/best_ask
# (and therefore mid). Higher = "where real money sits" is the mid.
MIN_BOOK_LEVEL_NOTIONAL_USD = 50.0

# Weighted mid: bid + ask + fair_value weights. Must sum to 1.
# Lower FV weight = more book-following. Higher = more model-driven.
MID_WEIGHT_BID = 0.4
MID_WEIGHT_ASK = 0.4
MID_WEIGHT_FV = 0.2

# Below this mid, switch from percentage bands to tick-cascade bands.
# Reason: at low prices, percentage margins collapse onto the same tick
# after rounding (see quotes.py docstring).
LOW_MID_THRESHOLD = 0.50

# ---------------------------------------------------------------------------
# Bands — applied to YES and NO books independently. BUY-only.
#
# avg_margin is the percentage offset below mid where the band places orders
# (e.g. 0.02 = 2% below mid). Amounts are dollar notional.
#
# cascade_step_ticks is used only when mid < LOW_MID_THRESHOLD. Band 0 always
# uses its avg_margin; bands 1+ step down by cascade_step_ticks from the
# previous band's place price.
# ---------------------------------------------------------------------------

BUY_BANDS = [
    {"avg_margin": 0.01, "cascade_step_ticks": None,
     "min_amount": 4.0, "avg_amount": 5.0, "max_amount": 10.0},
    {"avg_margin": 0.025, "cascade_step_ticks": 1,
     "min_amount": 8.0, "avg_amount": 10.0, "max_amount": 20.0},
    {"avg_margin": 0.05, "cascade_step_ticks": 1,
     "min_amount": 12.0, "avg_amount": 15.0, "max_amount": 30.0},
]

# Max long exposure per token (YES and NO each have their own limit).
POSITION_LIMIT_USD = 80.0

# ---------------------------------------------------------------------------
# Halt conditions
# ---------------------------------------------------------------------------

# Don't quote markets where mid is too close to 0 or 1 — at these extremes
# one tick is a large fraction of price and the economics break down.
MID_QUOTING_RANGE = (0.10, 0.90)

# Halt when fair value disagrees with book mid by this many ticks.
FV_HALT_TICKS = 5

# ---------------------------------------------------------------------------
# Loop & lifecycle
# ---------------------------------------------------------------------------

POLL_INTERVAL_SEC = 1.5
HEARTBEAT_INTERVAL_SEC = 5

# Hours before expiry: stop placing new orders (let existing ones fill).
STOP_NEW_ORDERS_BEFORE_EXPIRY_HOURS = 5

# Hours before expiry: cancel all orders and shut down.
CANCEL_ALL_BEFORE_EXPIRY_HOURS = 2

# Log decisions but don't actually place/cancel orders. Useful for testing.
DRY_RUN = False