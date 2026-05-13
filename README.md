# polymarket-btc-mm
 
A market-making bot for Polymarket BTC binary prediction markets
("Will Bitcoin be above $X on DATE?"). The bot quotes a ladder of buy
orders on both YES and NO sides, with prices anchored to a weighted
mid that combines the order book and an option-implied fair value
derived from Deribit BTC options.
 
Built as a hands-on learning project to understand market making and
options pricing in practice. It works on real markets but is not a
production strategy — see [Known limitations](#known-limitations)
below for what it doesn't do yet.
 
## What it does
 
The bot picks one Polymarket BTC binary market (chosen via `scan_markets.py`)
and runs a loop every ~1.5 seconds. Each iteration:
 
1. Reads the order book for both YES and NO tokens.
2. Computes a fair value for the YES side, then derives the NO side as
   `1 − YES`.
3. For each side independently, computes a weighted mid, evaluates halt
   conditions (mid out of range, fair value disagrees too much, no
   liquidity), and decides what to cancel and what to place.
4. Applies those decisions through the Polymarket CLOB.
The bot only places buy orders — a ladder on each side at progressively
deeper discounts to mid. When the ladder is short of its target size it
tops up; when it's over, it trims; when an order drifts outside the price
range it belongs to (because mid moved), it gets cancelled and replaced.
As expiry approaches, the bot stops placing new orders, then cancels
everything and exits.
 
## Strategy at a glance
 
**Bands.** Each side (YES and NO) gets three buy bands. Each band has a
target price (a percentage offset below mid), a target dollar size, and a
price range it "owns." If an existing order is inside a band's range, it
counts toward that band. If it drifts outside, it's cancelled. If a band
is under its target size, the bot tops it up; if it's over, the bot trims
the excess.
 
**Mid.** A weighted average of the filtered best bid, filtered best ask,
and fair value (default 40 / 40 / 20). The book filter drops orders
smaller than $50 notional so dust doesn't move the mid. Fair value
contributes a small pull toward the model price.
 
**Fair value.** A Black-Scholes probability that BTC settles above (or
below) the strike at expiry. Spot comes from Binance (the resolution
source), implied volatility from Deribit's BTC options at the two
expiries bracketing the Polymarket date.
 
**Halts.** The bot stops quoting (and cancels existing orders) if mid
falls outside a quoting range (default 0.10–0.90), if fair value
disagrees with mid by more than a few ticks, or if the filtered book has
no liquidity on one side.
 
The numbers above (band margins and sizes, mid weights, halt thresholds,
filter cutoff, quoting range) all live in `config.py` and are meant to be
tuned to the market and strategy. The defaults are starting points, not
optimized.
 
## Setup
 
Requires Python 3.10+ and a Polymarket account with a funded V2 deposit
wallet (the bot will not work with V1 EOA-only accounts).
 
```bash
git clone https://github.com/manchkhashvili/polymarket-btc-mm.git
cd polymarket-btc-mm
python -m venv .venv
source .venv/bin/activate          # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```
 
Edit `.env` and fill in:
 
- `POLYMARKET_PRIVATE_KEY` — the private key of the signer EOA (the
  Ethereum key that signs orders).
- `POLYMARKET_FUNDER_ADDRESS` — the address of the deposit wallet that
  holds your pUSD balance. The signer EOA must be authorized on this
  wallet via Polymarket's web UI.
Pick a market:
 
```bash
python scan_markets.py
```
 
This lists BTC binary markets matching the filters (above/below question
form, 1–7 days to expiry, mid in [0.15, 0.85]) ranked by closest to 0.50.
Each candidate prints a paste-ready `MARKET = {...}` block. Copy the one
you want into `config.py`.
 
Run the bot:
 
```bash
python bot.py
```
 
By default the bot trades live. Set `DRY_RUN = True` in `config.py` to
log decisions without placing real orders.
 
## Sample log
 
A captured run from a live session is included as `sample-run.log` for
reference (~5,000 iterations over 3 hours). Your own runs write to `logs/`
(gitignored).
 
A representative slice — startup, initial ladder, steady state, and one
band rotation when mid drifts:
 
```
2026-05-12 20:48:14 INFO    starting bot. DRY_RUN=False
2026-05-12 20:48:14 INFO    market: Will the price of Bitcoin be above $80,000 on May 13?
2026-05-12 20:48:14 INFO    auth OK
2026-05-12 20:48:16 INFO    iter 1  hte=23.2h  YES[mid=0.4906 fv=0.4728 pos=$0.00 open=0]  NO[mid=0.5094 fv=0.5272 pos=$0.00 open=0]
2026-05-12 20:48:17 INFO    place YES BUY 0.4800 size 10.42 shares (band 0)
2026-05-12 20:48:17 INFO    place YES BUY 0.4700 size 21.28 shares (band 1)
2026-05-12 20:48:17 INFO    place YES BUY 0.4600 size 32.61 shares (band 2)
2026-05-12 20:48:17 INFO    place NO BUY 0.5000 size 10.00 shares (band 0)
2026-05-12 20:48:17 INFO    place NO BUY 0.4900 size 20.41 shares (band 1)
2026-05-12 20:48:17 INFO    place NO BUY 0.4800 size 31.25 shares (band 2)
2026-05-12 20:48:19 INFO    iter 2  hte=23.2h  YES[mid=0.4920 fv=0.4799 pos=$0.00 open=3]  NO[mid=0.5080 fv=0.5201 pos=$0.00 open=3]
2026-05-12 20:48:21 INFO    iter 3  hte=23.2h  YES[mid=0.4919 fv=0.4795 pos=$0.00 open=3]  NO[mid=0.5081 fv=0.5205 pos=$0.00 open=3]
...
2026-05-12 20:49:56 INFO    iter 56  hte=23.2h  YES[mid=0.4948 fv=0.4939 pos=$0.00 open=3]  NO[mid=0.5052 fv=0.5061 pos=$0.00 open=3]
2026-05-12 20:49:56 INFO    cancel 0x1af7397b... [NO]
2026-05-12 20:49:56 INFO    cancel 0x37234271... [NO]
2026-05-12 20:49:56 INFO    place NO BUY 0.4700 size 31.91 shares (band 2)
2026-05-12 20:49:58 INFO    iter 57  hte=23.2h  YES[mid=0.4951 fv=0.4955 pos=$0.00 open=3]  NO[mid=0.5049 fv=0.5045 pos=$0.00 open=2]
2026-05-12 20:49:58 INFO    place YES BUY 0.4900 size 10.20 shares (band 0)
2026-05-12 20:49:58 INFO    place YES BUY 0.4800 size 10.41 shares (band 1)
```
 
Reading: each `iter N` line shows time-to-expiry, then for each side the
weighted mid, fair value, position notional, and number of open orders.
Placements and cancels are logged inline. Many iterations had nothing to
do — that's the steady state, and it's the bulk of a normal run.
 
## Architecture
 
The code splits cleanly into three layers — data sources, strategy, and
orchestration:
 
| File              | Role                                                  |
|-------------------|-------------------------------------------------------|
| `scan_markets.py` | Market discovery (run once, paste result into config) |
| `config.py`       | Market selection and all tuning parameters            |
| `binance.py`      | BTC spot price (settlement source)                    |
| `deribit.py`      | BTC options instruments and implied volatility        |
| `pricing.py`      | Black-Scholes probability                             |
| `fair_value.py`   | Glue: spot + IV + pricing → P(YES)                    |
| `polymarket.py`   | CLOB client wrapper (orders, books, balances)         |
| `quotes.py`       | Band logic, halt checks, cancel/place decisions       |
| `bot.py`          | Main loop, lifecycle, signal handling                 |
 
See [ARCHITECTURE.md](ARCHITECTURE.md) for a deeper walkthrough — how
fair value is computed, how the band/zone system works, and the design
choices behind it.
 
## Known limitations
 
**No inventory skew.** When one side fills disproportionately (which
happens often, since YES and NO move in opposite directions), the bot
keeps quoting the same bands on both sides instead of pulling bids back
on the filled side and getting more aggressive on the offsetting side.
 
**No PnL tracking.** Trades are logged but not reconciled into a running
PnL. There's no measurement of whether the strategy is actually
profitable, and therefore no feedback loop for tuning bands empirically.
 
**Fair value is naive.** The Black-Scholes pipeline ignores volatility
skew (uses the IV of the strike closest to target, not the IV that
corresponds to the target strike) and assumes a zero risk-free rate.
For 7-day binary options these are usually small errors, but they're
errors.
 
**REST polling, not websockets.** The bot polls the Polymarket CLOB
every ~1.5s rather than subscribing to push updates. Fine for slow-
moving binary markets, slow for anything that competes on latency.
 
**Bands are static.** Margins, sizes, and halt thresholds don't adapt to
volatility or fill rate. They're configured constants and stay constants.
 
**Single market.** The bot quotes one market at a time. Multi-market
support would need refactoring around the global config and shared
client.
 
## License
 
MIT — see [LICENSE](LICENSE).
 