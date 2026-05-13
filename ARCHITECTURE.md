# Architecture
 
This document explains how the bot works internally. The README covers
*what* it does; this covers *how* and *why*.
 
## Overview
 
The bot is a tight loop. Every ~1.5 seconds it reads the world, decides
what should change, and applies those changes. There is no state between
iterations beyond what lives on the exchange — each iteration recomputes
everything from scratch.
 
The code separates into three layers:
 
```
                  ┌──────────────────────────────┐
                  │  scan_markets.py             │  (one-off, find a market)
                  └──────────────────────────────┘
                                 │ paste into
                                 ▼
                  ┌──────────────────────────────┐
                  │  config.py                   │  (market + all knobs)
                  └──────────────────────────────┘
                                 │
   ┌─────────────────────────────┼─────────────────────────────┐
   │ data sources                │ trading interface           │
   │                             │                             │
   │  binance.py    ──┐          │       polymarket.py         │
   │                  │          │     (CLOB wrapper)          │
   │  deribit.py    ──┤          │              ▲              │
   │                  ▼          │              │              │
   │  pricing.py  ←─ fair_value  │              │              │
   │                  │          │              │              │
   │                  │          │              │              │
   └──────────────────┼──────────┴──────────────┼──────────────┘
                      │                         │
                      ▼                         │
                  ┌──────────────────────────────┐
                  │  quotes.py                   │
                  │  (pure decision logic)       │
                  │  inputs:  book, fv, pos, our orders
                  │  output:  list of cancels + places
                  └──────────────────────────────┘
                                 │
                                 ▼
                  ┌──────────────────────────────┐
                  │  bot.py                      │
                  │  (orchestration)             │
                  │  loop, heartbeat, expiry,    │
                  │  signal handling             │
                  └──────────────────────────────┘
```
 
`quotes.py` is deliberately pure — no I/O, no API calls, no side effects.
It takes a snapshot (book + fair value + position + open orders) and
returns a `Decision` (which orders to cancel, which to place). This lets
the strategy logic be reasoned about in isolation from the trading
plumbing.
 
`bot.py` gathers the inputs, calls `quotes.py` twice per iteration (once
for YES, once for NO), and applies the decisions through `polymarket.py`.
 
## Fair value pipeline
 
The bot needs a probability for each side: P(YES) = "the model's estimate
that BTC will settle above the strike at expiry," and P(NO) = 1 - P(YES).
This number feeds into the weighted mid (20% weight) and into halt checks
(divergence from book mid).
 
The pipeline has three steps: spot, IV, Black-Scholes.
 
**Spot — from Binance.**
 
Polymarket's BTC markets resolve against Binance BTC/USDT 1-minute close
at noon ET on the resolution date. So the bot uses Binance spot as the
reference price — not because it's the most accurate price, but because
it's the *settlement* price. Any other source (Coinbase, Deribit's BTC
index, a weighted basket) would introduce settlement risk: the model
would price against one number while the market resolves against another.
 
**Implied volatility — from Deribit.**
 
Black-Scholes needs a volatility input. The market's best estimate of
that volatility is the implied volatility (IV) of liquid options at the
same strike and expiry. Deribit is the deepest BTC options venue, so
that's the source.
 
Two complications. First, Polymarket's expiry (a specific date at noon
ET) almost never lines up with Deribit's options expiries (Friday 08:00
UTC for weeklies, plus monthlies and quarterlies). Second, Polymarket
strikes don't always match Deribit's listed strikes — Deribit lists in
$1000 increments around the money, $5000 increments further out.
 
The bot handles both:
 
- For the strike, it picks the Deribit call option whose strike is
  *closest* to the Polymarket strike, and uses its IV. This ignores the
  volatility smile (real IV varies by strike; we pretend it doesn't).
- For the expiry, it picks the two Deribit expiries that bracket the
  Polymarket date (one before, one after), reads IV at each, then
  interpolates.
Interpolation happens in **variance**, not IV. Total variance (IV² × T)
is approximately additive across non-overlapping time intervals under
Black-Scholes assumptions, which makes it the right quantity to
interpolate linearly. The math:
 
```
var_before = iv_before² × T_before
var_after  = iv_after²  × T_after
var_target = var_before + (var_after - var_before)
                          × (T_target - T_before)
                          / (T_after  - T_before)
iv_target  = √(var_target / T_target)
```
 
This is in `deribit.py`'s `interpolate_iv`. The result is "what IV
Deribit would have published for a hypothetical option expiring at our
Polymarket date" — given only the IVs at adjacent expiries.
 
**Black-Scholes — in `pricing.py`.**
 
Given spot, strike, time-to-expiry in years, and IV, the model computes
the probability of finishing above the strike at expiry:
 
```
d2 = [ln(spot/strike) + (-σ²/2) × T] / (σ × √T)
P(spot_T > strike) = Φ(d2)
```
 
where Φ is the standard normal CDF and σ is IV. Two simplifications
worth noting:
 
- **No risk-free rate term.** The standard formula has `(r - σ²/2)`;
  the bot uses `-σ²/2`. For very short-dated BTC options at low rates
  this is a small simplification. Deribit's IVs are already calibrated
  with `r = 0` so being consistent here avoids introducing a separate
  error.
- **`d2`, not `d1`.** `d2` is the right number for "probability of
  finishing in-the-money" under the risk-neutral measure. `d1` is for
  delta. People confuse these.
**Sanity checks (in `fair_value.py`).**
 
Before returning a probability, the pipeline checks:
 
- IV in `[0.05, 2.00]` — 5% to 200% annualized. Outside this, something
  is broken.
- Deribit ticker response age `< 60s` — if Deribit is returning stale
  ticks, halt rather than trade against bad data.
- Binance spot vs Deribit's BTC index agree within 1% — they should
  always agree closely; disagreement means one source is stale.
Any failure returns `{is_valid: False, reason: ...}` and the bot skips
the iteration. The reason gets logged.
 
The pipeline ignores volatility skew, the volatility smile (term
structure of skew), and rate adjustments — these are simplifications
that matter more for longer-dated options than for the 1-7 day binaries
this bot quotes.
 
## Quoting logic
 
This is the bot's main loop in concept: take a snapshot of the world,
decide what should change, apply the changes. All the strategy lives in
`quotes.py` as pure functions.
 
The function `compute_decision_for_book` is called twice per iteration —
once for the YES book and once for the NO book, independently. Each
call returns a `Decision` (orders to cancel, orders to place, or a halt
signal). The bot then applies that decision against the corresponding
token.
 
### Book filtering
 
Raw Polymarket order books contain a lot of small orders — $5 troll
bids, dust from other bots, partial fills. If you take the literal best
bid, the mid bounces around with the noise.
 
`filter_book` drops any price level whose notional (price × size) is
below `MIN_BOOK_LEVEL_NOTIONAL_USD` (default $50). The filtered
`best_bid` and `best_ask` reflect "the price where real money sits."
 
The raw book is kept around in the returned `FilteredBook` object but
isn't used downstream — the strategy operates entirely off the
filtered values.
 
### Weighted mid
 
```
mid = MID_WEIGHT_BID × best_bid
    + MID_WEIGHT_ASK × best_ask
    + MID_WEIGHT_FV  × fair_value
```
 
The defaults (40 / 40 / 20) put most of the weight on the book and let
fair value pull mid slightly toward the model price. The weights must
sum to 1; the module asserts this at import.
 
Why blend at all? Two pulls in opposite directions:
 
- **Book-only mid** is what the market is actually trading at right now.
  Most accurate if the market is liquid and informed.
- **FV-only mid** is what the model says the market *should* be at. Most
  accurate if the model is right and the market is wrong (rare).
A blend captures the market's view while letting the model contribute a
small tilt. The 20% FV weight is small enough that a temporarily
wrong-looking FV doesn't move quotes much, but large enough that a
persistent FV / book disagreement nudges the bot in the right direction.
 
If FV disagrees with mid by more than `FV_HALT_TICKS` (default 5 ticks),
the bot halts entirely — the disagreement is too large to be a useful
tilt and is more likely a signal that one source is stale or broken.
 
### Bands and zones
 
Each side gets three buy bands. A band is two things at once:
 
- A **place price** — where the bot wants to put new orders for this
  band.
- A **zone** — the price range that "belongs to" this band. An existing
  order inside the zone counts toward this band; outside any zone, it's
  an orphan and gets cancelled.
Place prices are the *targets*. Zones are the *acceptance windows*. The
reason both exist: mid moves slightly every iteration. Without zones,
every mid wobble would orphan all existing orders and force a full
cancel-and-replace cycle. Zones give each band an acceptance range, so
an order placed last iteration is usually still "in band" this
iteration even if mid moved by a tick.
 
Place prices and zones are derived from the same source — the place
prices — so each band's place price is guaranteed to fall in its own
zone. Concretely: band `i`'s zone runs from `(band i+1's place_price +
1 tick)` up to `band i's place_price`. The last band's zone extends one
tick below its place price.
 
### Two regimes for place prices
 
The bot has two ways to compute place prices, switched by `mid` relative
to `LOW_MID_THRESHOLD` (default 0.50):
 
**High-mid regime** (`mid >= 0.5`). Each band's place price is
`mid × (1 - avg_margin)`, rounded down to the tick grid, then clamped so
each successive band is at least one tick below the previous one (and
none is at or above `best_bid` — otherwise the order would be a taker).
 
**Low-mid regime / cascade** (`mid < 0.5`). Band 0 still uses
`mid × (1 - avg_margin)`. But bands 1 and 2 ignore their `avg_margin` and
just step down by `cascade_step_ticks * tick` from the previous band's
price.
 
Why the regime split? At low mids, percentage margins collapse. At
mid=0.30 and tick=0.01, a 2% margin is 0.006 = less than a tick. A 4%
margin is 0.012 = 1 tick. An 8% margin is 0.024 = 2 ticks. So three
nominally-different percentage bands all round to the same one or two
ticks below mid — they stack on top of each other.
 
The cascade regime forces strict tick separation between bands at low
mids, so band 0 / band 1 / band 2 always end up at distinct prices.
 
### Decision per band
 
Inside each band's zone, the bot sums up the dollar notional of existing
orders (`current`) and compares against the band's configured
`min_amount`, `avg_amount`, and `max_amount`:
 
- `current < min_amount` → place a new order at the band's place_price,
  sized to bring total back up to `avg_amount`.
- `min_amount <= current <= max_amount` → do nothing.
- `current > max_amount` → cancel orders to bring total back down to
  `avg_amount`.
The min/avg/max structure creates a deadband around the target size. If
min == avg, any tiny shortfall triggers a placement; if min < avg < max,
the band has slack and doesn't churn on small position changes.
 
For trimming, the bot picks which orders to cancel based on band
position:
 
- **Inner band (band 0)**: cancel orders *closest to mid* first. The
  inner band wants to keep cheap entries; the orders that are most
  aggressive (highest price = closest to mid) are the ones to drop if
  there's excess.
- **Outer band (band 2)**: cancel orders *furthest from mid* first. The
  outer band is the "wait for a big move" placement; orders very far
  out are most speculative.
- **Middle band(s)**: cancel smallest orders first. A neutral default —
  clean up dust, keep the larger commitments.
These are opinionated choices, not gospel. They can be revisited as the
strategy matures.
 
### Halt conditions
 
Before computing band prices, the bot checks three conditions. If any
fires, it returns a halt: cancel all open orders on this side, place
nothing, log the reason.
 
- **Mid is `None`** — the filtered book has no significant orders on at
  least one side. Can't compute a mid; can't quote.
- **Mid outside `MID_QUOTING_RANGE`** (default 0.10–0.90) — at these
  extremes, one tick is a large fraction of price (1¢ on 5¢ = 20%) and
  the economics break down.
- **Fair value disagrees with mid by more than `FV_HALT_TICKS`** —
  either the model is wrong or the market is wrong. Either way, don't
  trade.
The position limit is also enforced here, but as a softer gate: if
position >= `POSITION_LIMIT_USD`, the bot cancels its buys on that side
but doesn't halt entirely. It just stops adding to a one-sided position.
 
### Float precision
 
Order prices come back from the API as decimal strings. Parsing them
introduces tiny float errors: `0.4100000001` instead of `0.4100`. When
checking whether an order is "in zone," strict equality on tick
boundaries would spuriously orphan orders.
 
The bot uses `_in_zone` with a half-tick tolerance:
 
```python
(low - tick/2) <= price <= (high + tick/2)
```
 
This absorbs the float noise without making zones meaningfully wider —
zones are still 1+ ticks apart, so a half-tick tolerance never
classifies the same order into two zones.
 
This precision issue was a real bug at one point: every iteration would
churn one or two bands because float drift kept orphaning their own
orders. The tolerance fixed it.
 
## Lifecycle and orchestration
 
`bot.py` is the orchestrator. It has no strategy logic of its own — it
just collects inputs, calls `quotes.compute_decision_for_book` twice
per iteration (once per side), and applies the results.
 
### The loop
 
```
while not _shutdown:
    1. Check time-to-expiry. If < 2h, cancel all and exit.
       If < 5h, set stop_quoting flag.
    2. Fetch fair value. If invalid, sleep and skip iteration.
    3. Fetch YES book, NO book, all open orders.
    4. Compute mids, positions for both sides.
    5. Call compute_decision_for_book(YES) and compute_decision_for_book(NO).
    6. Log the iteration status line.
    7. For each side: apply halt or execute decision (cancels then places).
    8. Heartbeat if 5s elapsed since last.
    9. Sleep until POLL_INTERVAL_SEC.
```
 
`POLL_INTERVAL_SEC` defaults to 1.5s. Each iteration takes roughly
1-2 seconds (the API calls dominate), so in practice the bot runs
nearly continuously. The sleep is a floor, not a wait.
 
### Heartbeat
 
The Polymarket CLOB has a heartbeat endpoint that signals "this API
key is alive." Stopping heartbeats may cause the CLOB to mark the key
inactive in their internal reputation tracking. The bot pings it every
`HEARTBEAT_INTERVAL_SEC` (default 5s), independent of the main loop —
even if poll interval changes, heartbeat cadence stays constant.
 
### Expiry handling
 
Two thresholds, both relative to the market's resolution time:
 
- `STOP_NEW_ORDERS_BEFORE_EXPIRY_HOURS` (default 5) — within 5 hours of
  expiry, the bot stops placing new orders. Existing orders stay live
  and can still fill, but no fresh ladder is added.
- `CANCEL_ALL_BEFORE_EXPIRY_HOURS` (default 2) — within 2 hours, the
  bot cancels everything and exits the main loop.
The reason for two thresholds rather than one: in the last few hours
before expiry, fair value gets unreliable (Black-Scholes degenerates
near T=0), and getting filled at a price that turns out to be wrong
becomes hard to recover from. The 5-hour floor lets existing positions
ride out without taking new risk; the 2-hour cutoff bows out entirely.
 
### Graceful shutdown
 
SIGINT (Ctrl-C) or SIGTERM set a `_shutdown` flag. The loop checks the
flag at the top of each iteration and breaks. On break, the bot
explicitly cancels all open orders before exiting — leaving orders on
the book during an unintentional shutdown is the kind of operational
landmine that loses money quietly.
 
### Error handling
 
The main loop body is wrapped in a top-level `try/except`. Any
exception is logged with traceback and the loop continues. This means:
 
- Transient API failures (network blip, timeout) don't crash the bot —
  it logs, sleeps, retries next iteration.
- Bugs in the strategy code don't crash either — they get logged but
  the bot keeps running. This is a tradeoff: more uptime, less
  fail-fast. For a hands-on project with a human watching the logs,
  this is the right call. For an unattended production bot, you'd
  probably want loud failures and circuit breakers instead.
## Design choices
 
Things that aren't bugs or limitations, just choices worth defending.
 
### BUY-only on both sides
 
The bot never places SELL orders. Polymarket allows selling owned
shares, so the capability exists — it's a deliberate omission.
 
Reasoning: selling complicates inventory tracking and exit logic. A
SELL-side requires knowing how much you currently own per token (you do)
and deciding when to exit (you don't have a clean rule). Without that,
SELLs would be guessing.
 
The current design captures spread implicitly: when both YES and NO
fill at prices summing to less than $1, you can redeem the complete set
for $1 at expiry. This is "spread capture by holding," not "spread
capture by scalping." Slower but simpler.
 
### Independent YES and NO quoting
 
In principle YES and NO are mirror images: P(YES) + P(NO) = 1, and the
book prices should sum to ~$1. You could compute one shared mid and
derive YES / NO from it, halving the work.
 
The bot doesn't. Each side runs its own pipeline independently: its own
filtered book, its own mid, its own bands. This is wasteful
computationally (everything is computed twice) but the books *can*
disagree — Polymarket's YES and NO order books are separate venues with
their own liquidity, and the no-arb relationship doesn't always hold
tightly in the short run. Independent quoting handles this without
extra logic.
 
### Static config
 
Band margins, sizes, and halt thresholds don't adapt. They're loaded
from `config.py` at startup and stay constant.
 
Adaptive bands (widening in volatile markets, tightening in calm ones)
would be a natural extension. The reason they're absent is that the
adaptive rule itself would need tuning, and tuning a meta-rule requires
data the bot doesn't yet collect (fill rates, realized PnL). Static
config is the honest place to stop until that data exists.
 
### Pure functions in quotes.py
 
`quotes.py` has no I/O — no API calls, no logging, no time queries. It
takes a snapshot and returns a decision.
 
This separation is the main thing that makes the strategy testable in
isolation. Given a synthetic book and synthetic open orders, you can
ask "what would the bot decide?" without standing up the whole stack.
Bugs in the strategy logic are reproducible with a few lines of
synthetic input.
 
### Wrapping the SDK
 
`polymarket.py` is a thin wrapper around `polymarket-apis`. Every CLOB
call goes through this module — `bot.py` never imports
`polymarket_apis` directly.
 
The reason: SDK churn. Earlier versions of the bot used
`py-clob-client-v2`, which half-implemented Polymarket's V2 deposit-
wallet auth. Migrating to `polymarket-apis` touched exactly one file
(`polymarket.py`) because the rest of the code didn't know which SDK
was underneath. If the SDK changes again — or you want to swap in your
own implementation for testing — only `polymarket.py` changes.
 
The wrapper also converts pydantic models to plain dicts where it makes
sense (e.g. `get_orderbook` returns `{bids: [...], asks: [...]}` rather
than the SDK's pydantic objects). This keeps `quotes.py` agnostic of
the SDK's types.
 