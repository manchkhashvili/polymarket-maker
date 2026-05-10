"""Main bot loop. BUY YES + BUY NO on Polymarket BTC binary markets.

Dry-run by default — toggle config.DRY_RUN to go live.
"""

import time
import logging
import signal
from datetime import datetime, timezone
import dateutil.parser

import config
import polymarket
import fair_value
import quotes


# ---------------------------------------------------------------------------
# Logging
# ---------------------------------------------------------------------------

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(message)s",
    datefmt="%Y-%m-%d %H:%M:%S",
)
log = logging.getLogger("bot")


# ---------------------------------------------------------------------------
# Graceful shutdown
# ---------------------------------------------------------------------------

_shutdown = False

def _handle_sigterm(signum, frame):
    global _shutdown
    log.warning("received signal %d, shutting down after this loop", signum)
    _shutdown = True

signal.signal(signal.SIGINT, _handle_sigterm)
signal.signal(signal.SIGTERM, _handle_sigterm)


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def hours_until_expiry():
    """Hours until market expiry. Negative if expired."""
    expiry = dateutil.parser.isoparse(config.MARKET["expiry_iso"])
    now = datetime.now(timezone.utc)
    return (expiry - now).total_seconds() / 3600


def fetch_fair_value():
    """Returns YES fair value (probability), or None on failure."""
    try:
        market_for_fv = {
            "question": config.MARKET["question"],
            "endDate": config.MARKET["expiry_iso"],
        }
        result = fair_value.compute_fair_value(market_for_fv)
        if not result["is_valid"]:
            log.warning("fair_value invalid: %s", result["reason"])
            return None
        return float(result["probability"])
    except Exception as e:
        log.error("fair_value fetch failed: %s", e)
        return None


def fetch_position_usd_for_token(client, token_id, mid):
    """Read on-chain conditional balance, convert to USD notional at mid."""
    try:
        shares = polymarket.yes_position_usd(client, token_id)
        return shares * mid
    except Exception as e:
        log.error("position read failed: %s", e)
        return 0.0


def open_orders_to_dataclasses(parsed_orders):
    """parsed_orders is the output of polymarket.parse_open_orders()."""
    return [
        quotes.OpenOrder(
            order_id=p["order_id"],
            side=p["side"],
            price=p["price"],
            size_usd=p["size_usd"],
        )
        for p in parsed_orders
    ]


# ---------------------------------------------------------------------------
# Acting on a Decision
# ---------------------------------------------------------------------------

def execute_decision_for_token(client, decision, token_id, label):
    """Cancel and place per the decision, against `token_id`."""
    if config.DRY_RUN:
        for oid in decision.cancel_order_ids:
            log.info("DRY  cancel %s [%s]", oid, label)
        for p in decision.place:
            log.info("DRY  place %s %s %.4f $%.2f (band %d)",
                     label, p.side, p.price, p.size_usd, p.band_index)
        return

    for oid in decision.cancel_order_ids:
        try:
            polymarket.cancel_order(client, oid)
            log.info("cancel %s [%s]", oid, label)
        except Exception as e:
            log.error("cancel %s [%s] failed: %s", oid, label, e)

    tick = config.MARKET["tick_size"]
    neg_risk = config.MARKET["neg_risk"]

    for p in decision.place:
        try:
            size_shares = round(p.size_usd / p.price, 2)
            side = p.side  # "BUY" or "SELL"
            polymarket.place_limit_order(
                client=client, token_id=token_id, side=side,
                price=p.price, size=size_shares,
                tick_size=str(tick), neg_risk=neg_risk,
            )
            log.info("place %s %s %.4f size %.2f shares (band %d)",
                     label, p.side, p.price, size_shares, p.band_index)
        except Exception as e:
            log.error("place %s %s %.4f failed: %s", label, p.side, p.price, e)


# ---------------------------------------------------------------------------
# Main loop
# ---------------------------------------------------------------------------

def main():
    log.info("starting bot. DRY_RUN=%s", config.DRY_RUN)
    log.info("market: %s", config.MARKET["question"])

    client = polymarket.make_client()
    log.info("auth OK")

    last_heartbeat = 0
    iteration = 0

    while not _shutdown:
        iteration += 1
        loop_start = time.time()

        try:
            # Time-to-expiry checks
            hte = hours_until_expiry()
            if hte < config.CANCEL_ALL_BEFORE_EXPIRY_HOURS:
                log.warning("expiry in %.1fh, cancelling all and exiting", hte)
                if not config.DRY_RUN:
                    polymarket.cancel_all(client)
                break

            stop_quoting = hte < config.STOP_NEW_ORDERS_BEFORE_EXPIRY_HOURS

            # Fair value (YES side); NO fv = 1 - YES fv
            fv_yes = fetch_fair_value()
            if fv_yes is None:
                time.sleep(config.POLL_INTERVAL_SEC)
                continue
            fv_no = 1.0 - fv_yes

            # Read books
            yes_token = config.MARKET["yes_token_id"]
            no_token = config.MARKET["no_token_id"]
            yes_book = polymarket.get_orderbook(client, yes_token)
            no_book = polymarket.get_orderbook(client, no_token)

            # Read all open orders, partition by outcome
            all_raw_orders = polymarket.get_open_orders(client)
            if not isinstance(all_raw_orders, list):
                all_raw_orders = []
            yes_parsed = polymarket.parse_open_orders(all_raw_orders, outcome_filter="Yes")
            no_parsed = polymarket.parse_open_orders(all_raw_orders, outcome_filter="No")
            yes_orders = open_orders_to_dataclasses(yes_parsed)
            no_orders = open_orders_to_dataclasses(no_parsed)

            # Compute mids for position calcs
            yes_filtered = quotes.filter_book(yes_book)
            no_filtered = quotes.filter_book(no_book)
            yes_mid = quotes.compute_mid(yes_filtered, fv_yes) or 0.5
            no_mid = quotes.compute_mid(no_filtered, fv_no) or 0.5

            # Read positions
            yes_pos = fetch_position_usd_for_token(client, yes_token, yes_mid)
            no_pos = fetch_position_usd_for_token(client, no_token, no_mid)

            # Decisions per book
            yes_decision = quotes.compute_decision_for_book(
                raw_orderbook=yes_book,
                fair_value_for_book=fv_yes,
                position_usd=yes_pos,
                open_orders=yes_orders,
                token_label="YES",
            )
            no_decision = quotes.compute_decision_for_book(
                raw_orderbook=no_book,
                fair_value_for_book=fv_no,
                position_usd=no_pos,
                open_orders=no_orders,
                token_label="NO",
            )

            log.info("iter %d  hte=%.1fh  YES[mid=%.4f fv=%.4f pos=$%.2f open=%d]  "
                     "NO[mid=%.4f fv=%.4f pos=$%.2f open=%d]",
                     iteration, hte,
                     yes_mid, fv_yes, yes_pos, len(yes_orders),
                     no_mid, fv_no, no_pos, len(no_orders))

            # Apply
            for decision, token_id, label in [
                (yes_decision, yes_token, "YES"),
                (no_decision, no_token, "NO"),
            ]:
                if decision.halt:
                    log.warning("HALT [%s]: %s", label, decision.halt_reason)
                    for oid in decision.cancel_order_ids:
                        if config.DRY_RUN:
                            log.info("DRY  cancel %s [%s]", oid, label)
                        else:
                            try:
                                polymarket.cancel_order(client, oid)
                            except Exception as e:
                                log.error("cancel failed: %s", e)
                else:
                    if stop_quoting and decision.place:
                        log.info("expiry shutdown: skipping %d new placements [%s]",
                                 len(decision.place), label)
                        decision.place = []
                    execute_decision_for_token(client, decision, token_id, label)

            # Heartbeat
            now = time.time()
            if now - last_heartbeat >= config.HEARTBEAT_INTERVAL_SEC:
                if not config.DRY_RUN:
                    try:
                        polymarket.post_heartbeat(client)
                    except Exception as e:
                        log.error("heartbeat failed: %s", e)
                last_heartbeat = now

        except Exception as e:
            log.exception("loop error: %s", e)

        # Sleep to next poll
        elapsed = time.time() - loop_start
        sleep_for = max(0.1, config.POLL_INTERVAL_SEC - elapsed)
        time.sleep(sleep_for)

    log.info("shutdown complete")


if __name__ == "__main__":
    main()