"""Hand-crafted scenarios for quotes.py.

Each scenario has hand-set inputs and a printed output we eyeball
to confirm the bot is doing what we expect.
"""

from quotes import OpenOrder, compute_decision


def make_book(bids, asks):
    return {
        "bids": [{"price": str(p), "size": str(s)} for p, s in bids],
        "asks": [{"price": str(p), "size": str(s)} for p, s in asks],
    }


def section(title):
    print("\n" + "=" * 70)
    print(title)
    print("=" * 70)


def show(decision):
    if decision.halt:
        print(f"  HALT: {decision.halt_reason}")
        print(f"  cancel: {decision.cancel_order_ids}")
        return
    print(f"  mid = {decision.mid:.4f} ({decision.book_summary})")
    print(f"  cancel: {decision.cancel_order_ids}")
    for p in decision.place:
        print(f"  PLACE {p.side} {p.price:.4f} ${p.size_usd:.2f} (band {p.band_index})")


# Real May 10 book (filtered: best_bid=0.66, best_ask=0.71)
REAL_BOOK = make_book(
    bids=[(0.69, 28.98), (0.68, 20), (0.67, 55), (0.66, 5000),
          (0.64, 10), (0.6, 5.01)],
    asks=[(0.7, 70), (0.71, 5078.87), (0.72, 5.05), (0.78, 100), (0.82, 100)],
)


# ---------------------------------------------------------------------------

section("1. Empty position, no open orders, FV near mid → place full ladder")
# mid = (0.66 + 0.71 + 0.685) / 3 = 0.685
decision = compute_decision(
    raw_orderbook=REAL_BOOK, fair_value=0.685, position_usd=0, open_orders=[],
)
show(decision)
print("  expected: 6 PLACE actions (3 bids, 3 asks), no cancels")


section("2. Already have full ladder in place → no action")
# Pre-place orders that would be placed in scenario 1
existing = [
    OpenOrder("b1", "BUY", 0.675, 5),
    OpenOrder("b2", "BUY", 0.668, 10),
    OpenOrder("b3", "BUY", 0.658, 15),
    OpenOrder("a1", "SELL", 0.695, 5),
    OpenOrder("a2", "SELL", 0.702, 10),
    OpenOrder("a3", "SELL", 0.713, 15),
]
decision = compute_decision(REAL_BOOK, 0.685, 0, existing)
show(decision)
print("  expected: no cancels, no places")


section("3. Position $35 long YES → still under $50 limit, but skew kicks in")
# We have skew threshold at $30, position limit at $50
# Note: v1 has no skew logic in quotes.py yet — this just confirms quoting continues
decision = compute_decision(REAL_BOOK, 0.685, 35, existing)
show(decision)
print("  expected: still quoting, no major changes (skew not yet implemented)")


section("4. Position $50 long YES → buy side dropped entirely")
decision = compute_decision(REAL_BOOK, 0.685, 50, existing)
show(decision)
print("  expected: 3 BUY orders cancelled, no new buy places, sell side unchanged")


section("5. FV diverges 6 ticks from mid → HALT, cancel all")
decision = compute_decision(REAL_BOOK, 0.75, 0, existing)
# mid = (0.66 + 0.71 + 0.75) / 3 = 0.7067
# diff = abs(0.75 - 0.7067) = 0.0433 = 4.3 ticks. Not enough...
# Let's force it:
decision = compute_decision(REAL_BOOK, 0.78, 0, existing)
# mid = (0.66 + 0.71 + 0.78) / 3 = 0.7167
# diff = abs(0.78 - 0.7167) = 0.0633 = 6.3 ticks. HALT.
show(decision)
print("  expected: HALT, all 6 orders cancelled")


section("6. Mid > 0.90 → HALT (extreme range)")
extreme_book = make_book(
    bids=[(0.94, 5000)],  # significant
    asks=[(0.96, 5000)],
)
decision = compute_decision(extreme_book, 0.95, 0, [])
# mid = (0.94 + 0.96 + 0.95) / 3 = 0.95
show(decision)
print("  expected: HALT (mid outside 0.10–0.90)")


section("7. Order drifts outside all bands due to mid moving → cancel it")
# Mid = 0.685. Buy bands cover prices [0.6712, 0.6644], [0.6644, 0.6577], [0.6577, 0.6443]
# (i.e. 1-2%, 2-3%, 3-5% below mid)
# An order at 0.55 is way below band 3's outer edge (0.6443).
stray = [OpenOrder("stray", "BUY", 0.55, 10)]
decision = compute_decision(REAL_BOOK, 0.685, 0, stray)
show(decision)
print("  expected: cancel 'stray', then place fresh ladder")