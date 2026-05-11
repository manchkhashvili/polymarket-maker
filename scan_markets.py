"""Find Polymarket BTC binary markets the bot can quote.

Filters:
- Question matches "Bitcoin [above|below] $X on DATE"
- negRisk == False
- 1.0 <= days to expiry <= 7.0
- 0.15 <= bestBid AND bestAsk <= 0.85

Prints a ranked table, then a paste-ready config.MARKET block for each.
Pick one and paste into config.py.
"""

import json
import re
import requests
from datetime import datetime, timezone


GAMMA_URL = "https://gamma-api.polymarket.com/markets"
REQUEST_TIMEOUT = 10

QUESTION_RE = re.compile(
    r"^will (the price of )?bitcoin be (above|below) \$[\d,]+ on .+\?$",
    re.IGNORECASE,
)

MIN_DAYS_TO_EXPIRY = 0.5
MAX_DAYS_TO_EXPIRY = 7.0
MIN_PRICE = 0.15
MAX_PRICE = 0.85


def fetch_btc_markets():
    all_markets = []
    offset = 0
    limit = 500

    while True:
        response = requests.get(
            GAMMA_URL,
            params={
                "active": "true",
                "closed": "false",
                "limit": limit,
                "offset": offset,
            },
            timeout=REQUEST_TIMEOUT,
        )
        response.raise_for_status()
        batch = response.json()
        if not batch:
            break
        all_markets.extend(batch)
        offset += limit

    return [m for m in all_markets if QUESTION_RE.match(m.get("question", ""))]


def parse_strike(question):
    match = re.search(r"\$([\d,]+)", question)
    return float(match.group(1).replace(",", "")) if match else None


def parse_clob_token_ids(raw):
    """Gamma returns clobTokenIds as a JSON-encoded string: '["yes","no"]'."""
    if isinstance(raw, list):
        return raw
    if isinstance(raw, str):
        try:
            return json.loads(raw)
        except json.JSONDecodeError:
            return None
    return None


def to_candidate(market):
    if market.get("negRisk"):
        return None

    end_date_str = market.get("endDate")
    if not end_date_str:
        return None
    end_date = datetime.fromisoformat(end_date_str.replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    days_to_expiry = (end_date - now).total_seconds() / 86400
    if not (MIN_DAYS_TO_EXPIRY <= days_to_expiry <= MAX_DAYS_TO_EXPIRY):
        return None

    bid = market.get("bestBid")
    ask = market.get("bestAsk")
    if bid is None or ask is None:
        return None
    if not (MIN_PRICE <= bid <= MAX_PRICE and MIN_PRICE <= ask <= MAX_PRICE):
        return None

    token_ids = parse_clob_token_ids(market.get("clobTokenIds"))
    if not token_ids or len(token_ids) != 2:
        return None

    strike = parse_strike(market["question"])
    if strike is None:
        return None

    return {
        "question": market["question"],
        "strike": strike,
        "condition_id": market.get("conditionId"),
        "yes_token_id": token_ids[0],
        "no_token_id": token_ids[1],
        "tick_size": float(market.get("orderPriceMinTickSize", 0.01)),
        "order_min_size": int(market.get("orderMinSize", 5)),
        "neg_risk": False,
        "expiry_iso": end_date_str,
        "best_bid": bid,
        "best_ask": ask,
        "mid": (bid + ask) / 2,
        "spread": round(ask - bid, 4),
        "volume_24h": market.get("volume24hr", 0),
        "days_to_expiry": days_to_expiry,
    }


def find_candidates():
    markets = fetch_btc_markets()
    candidates = [c for c in (to_candidate(m) for m in markets) if c]
    candidates.sort(key=lambda c: (abs(c["mid"] - 0.5), -c["volume_24h"]))
    return candidates


def print_table(candidates):
    print(f"\n{len(candidates)} candidates (best for MM first):\n")
    print(f"{'#':>3}  {'mid':>6}  {'spread':>7}  {'days':>5}  {'vol24h':>10}  question")
    print("-" * 100)
    for i, c in enumerate(candidates):
        print(f"{i:>3}  {c['mid']:>6.3f}  {c['spread']:>7.3f}  "
              f"{c['days_to_expiry']:>5.2f}  "
              f"${c['volume_24h']:>9,.0f}  {c['question']}")


def print_config_block(i, c):
    print("\n" + "=" * 70)
    print(f"[{i}] {c['question']}")
    print("=" * 70)
    print("MARKET = {")
    print(f'    "question": {c["question"]!r},')
    print(f'    "strike": {c["strike"]},')
    print(f'    "condition_id": {c["condition_id"]!r},')
    print(f'    "yes_token_id": {c["yes_token_id"]!r},')
    print(f'    "no_token_id": {c["no_token_id"]!r},')
    print(f'    "tick_size": {c["tick_size"]},')
    print(f'    "order_min_size": {c["order_min_size"]},')
    print(f'    "neg_risk": {c["neg_risk"]},')
    print(f'    "expiry_iso": {c["expiry_iso"]!r},')
    print("}")


if __name__ == "__main__":
    candidates = find_candidates()
    if not candidates:
        print("No candidates matched the filters.")
    else:
        print_table(candidates)
        for i, c in enumerate(candidates):
            print_config_block(i, c)