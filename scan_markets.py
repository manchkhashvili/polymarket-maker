import requests
import json
import os
from datetime import datetime, timezone
from collections import Counter

CACHE_FILE = "markets_cache.json"
PRICE_TRIGGER_KEYWORDS = ["above", "below", "hit", "reach", "dip", "between"]


def is_price_trigger_market(question):
    q = question.lower()
    return any(kw in q for kw in PRICE_TRIGGER_KEYWORDS)


# load or fetch markets
if os.path.exists(CACHE_FILE):
    with open(CACHE_FILE) as f:
        all_markets = json.load(f)
    print(f"Loaded {len(all_markets)} markets from cache")
else:
    url = "https://gamma-api.polymarket.com/markets"
    all_markets = []
    offset = 0
    limit = 500

    while True:
        params = {
            "active": "true",
            "closed": "false",
            "limit": limit,
            "offset": offset
        }
        response = requests.get(url, params=params)
        batch = response.json()
        
        if not batch:
            break
        
        all_markets.extend(batch)
        offset += limit
        print(f"Fetched {len(all_markets)} markets so far...")
    
    with open(CACHE_FILE, "w") as f:
        json.dump(all_markets, f)
    print(f"Saved {len(all_markets)} markets to cache")


# filter for BTC markets
btc_markets = [
    m for m in all_markets
    if "btc" in m["question"].lower() or "bitcoin" in m["question"].lower()
]
print(f"Found {len(btc_markets)} BTC markets")


# build candidate list with relevant fields
now = datetime.now(timezone.utc)
candidates = []

for m in btc_markets:
    if not m.get("endDate"):
        continue
    
    if m.get("negRisk"):
        continue
    
    if m.get("bestBid") is None or m.get("bestAsk") is None:
        continue
    
    end_date = datetime.fromisoformat(m["endDate"].replace("Z", "+00:00"))
    days_to_expiry = (end_date - now).days
    spread = m["bestAsk"] - m["bestBid"]
    
    candidates.append({
        "question": m["question"],
        "days_to_expiry": days_to_expiry,
        "volume_24h": m.get("volume24hr", 0),
        "volume_total": m.get("volumeNum", 0),
        "best_bid": m["bestBid"],
        "best_ask": m["bestAsk"],
        "spread": round(spread, 4),
        "tick_size": m.get("orderPriceMinTickSize"),
    })


# apply filters
filtered = [
    c for c in candidates
    if 0.5 <= c["days_to_expiry"] <= 35
    and c["volume_24h"] >= 1000
    and c["spread"] >= 0.005
    and is_price_trigger_market(c["question"])
]

filtered.sort(key=lambda c: c["volume_24h"], reverse=True)

print(f"\nCandidates after filtering: {len(filtered)}\n")
for c in filtered[:20]:
    print(c)


# diagnostic: market type breakdown
patterns = Counter()
for m in btc_markets:
    q = m["question"].lower()
    if "above" in q:
        patterns["above $X"] += 1
    elif "below" in q:
        patterns["below $X"] += 1
    elif "hit" in q or "reach" in q:
        patterns["hit/reach $X"] += 1
    elif "dip" in q:
        patterns["dip to $X"] += 1
    elif "between" in q:
        patterns["between"] += 1
    else:
        patterns["other"] += 1

print("\nBTC market types:")
for pattern, count in patterns.most_common():
    print(f"  {pattern}: {count}")