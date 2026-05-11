"""Bands-based quote logic. Pure functions, no I/O.

Inputs (per call):
    raw_orderbook: from polymarket.get_orderbook()
    fair_value:    P(YES) from fair_value.py (or 1 - P(YES) for NO side)
    position_usd:  current position in dollar notional
    open_orders:   list of our resting orders

Output: a Decision describing what to cancel and what to place.

Bands sit at percentage offsets from a weighted mid, then are CLAMPED so buy
quotes never sit at or above best_bid (which would make them takers).
Cascading clamp guarantees ladder structure (each band ≤ 1 tick below prev).

Two regimes for band place prices:
- mid >= LOW_MID_THRESHOLD: percentage-based bands (band's avg_margin from mid)
- mid <  LOW_MID_THRESHOLD: band 0 still %, band N = band N-1 minus
  cascade_step_ticks * tick

The low-mid regime exists because at low prices, percentage bands collapse
onto each other after rounding (e.g. at mid=0.30, 2% margin = 0.6 ticks =
1 tick after rounding — same as a 4% or 6% margin). The cascade regime
forces strict 1+ tick separation between bands.

Zones (the price ranges where existing orders "belong" to each band) are
always derived from place prices: band i's zone runs from band i+1's price
+ 1 tick up to band i's price. This guarantees a placed order lands in its
own band's zone and no other.
"""

import math
from dataclasses import dataclass, field
from typing import Optional

import config

# ---------------------------------------------------------------------------
# Sanity: mid weights must sum to 1
# ---------------------------------------------------------------------------

_weight_sum = (config.MID_WEIGHT_BID + config.MID_WEIGHT_ASK
               + config.MID_WEIGHT_FV)
assert abs(_weight_sum - 1.0) < 1e-9, (
    f"MID_WEIGHT_* must sum to 1.0, got {_weight_sum}"
)


# ---------------------------------------------------------------------------
# Data structures
# ---------------------------------------------------------------------------

@dataclass
class BookLevel:
    price: float
    size: float

    @property
    def notional(self) -> float:
        return self.price * self.size


@dataclass
class FilteredBook:
    best_bid: Optional[float]
    best_ask: Optional[float]
    raw_bids: list[BookLevel]
    raw_asks: list[BookLevel]


@dataclass
class OpenOrder:
    order_id: str
    side: str
    price: float
    size_usd: float


@dataclass
class PlacementAction:
    side: str
    price: float
    size_usd: float
    band_index: int


@dataclass
class Decision:
    halt: bool
    halt_reason: Optional[str]
    cancel_order_ids: list[str] = field(default_factory=list)
    place: list[PlacementAction] = field(default_factory=list)
    mid: Optional[float] = None
    book_summary: Optional[str] = None


# ---------------------------------------------------------------------------
# Book filtering
# ---------------------------------------------------------------------------

def filter_book(raw: dict) -> FilteredBook:
    """Apply MIN_BOOK_LEVEL_NOTIONAL_USD filter to drop dust orders."""
    bids = [BookLevel(float(b["price"]), float(b["size"]))
            for b in raw.get("bids", [])]
    asks = [BookLevel(float(a["price"]), float(a["size"]))
            for a in raw.get("asks", [])]

    bids.sort(key=lambda b: b.price, reverse=True)
    asks.sort(key=lambda a: a.price)

    threshold = config.MIN_BOOK_LEVEL_NOTIONAL_USD
    sig_bids = [b for b in bids if b.notional >= threshold]
    sig_asks = [a for a in asks if a.notional >= threshold]

    return FilteredBook(
        best_bid=sig_bids[0].price if sig_bids else None,
        best_ask=sig_asks[0].price if sig_asks else None,
        raw_bids=bids,
        raw_asks=asks,
    )


# ---------------------------------------------------------------------------
# Weighted mid
# ---------------------------------------------------------------------------

def compute_mid(book: FilteredBook, fair_value: float) -> Optional[float]:
    """Weighted mid: configurable bid/ask/fair_value weights summing to 1."""
    if book.best_bid is None or book.best_ask is None:
        return None
    return (config.MID_WEIGHT_BID * book.best_bid
            + config.MID_WEIGHT_ASK * book.best_ask
            + config.MID_WEIGHT_FV * fair_value)


# ---------------------------------------------------------------------------
# Tick math
# ---------------------------------------------------------------------------

def _round_down_to_tick(price: float) -> float:
    tick = config.MARKET["tick_size"]
    return math.floor((price + 1e-9) / tick) * tick


def _snap_to_tick(price: float) -> float:
    tick = config.MARKET["tick_size"]
    return round(price / tick) * tick


def _in_zone(price: float, zone: tuple[float, float]) -> bool:
    """Half-tick tolerance to absorb float-precision drift.

    Order prices read back from the API may differ from the placed price
    by a tiny float epsilon. Strict equality against tick-snapped zone
    edges would orphan them and trigger needless cancel/replace churn.
    """
    low, high = zone
    tol = config.MARKET["tick_size"] * 0.5
    return (low - tol) <= price <= (high + tol)


# ---------------------------------------------------------------------------
# Band place-prices
# ---------------------------------------------------------------------------

def compute_band_prices(
    bands: list[dict], mid: float, best_bid: float,
) -> list[float]:
    """Return one place-price per band (BUY-only).

    Worked example, high-mid regime (mid=0.67, best_bid=0.66):
      band 0: avg_margin=0.02   → raw=0.67*0.98=0.6566 → snap=0.65 (≤ 0.66)
      band 1: avg_margin=0.04   → raw=0.67*0.96=0.6432 → snap=0.64 (≤ 0.65-tick)
      band 2: avg_margin=0.08   → raw=0.67*0.92=0.6164 → snap=0.61 (≤ 0.64-tick)
      → place prices: [0.65, 0.64, 0.61]

    Worked example, low-mid regime (mid=0.30, best_bid=0.30):
      band 0: avg_margin=0.02 → raw=0.30*0.98=0.294 → snap=0.29 (≤ 0.30)
      band 1: cascade=1 tick  → 0.29 - 0.01 = 0.28
      band 2: cascade=2 ticks → 0.28 - 0.02 = 0.26
      → place prices: [0.29, 0.28, 0.26]
    """
    tick = config.MARKET["tick_size"]
    prices = []

    if mid >= config.LOW_MID_THRESHOLD:
        ceiling = best_bid
        for band in bands:
            raw = mid * (1 - band["avg_margin"])
            clamped = min(raw, ceiling)
            clamped = _round_down_to_tick(clamped)
            prices.append(clamped)
            ceiling = _snap_to_tick(clamped - tick)
        return prices

    # Cascade regime
    raw = mid * (1 - bands[0]["avg_margin"])
    prev = _round_down_to_tick(min(raw, best_bid))
    prices.append(prev)
    for band in bands[1:]:
        step = band.get("cascade_step_ticks", 1)
        prev = _snap_to_tick(prev - step * tick)
        prices.append(prev)
    return prices


def compute_band_zones(
    bands: list[dict], mid: float, best_bid: float,
) -> list[tuple[float, float]]:
    """Return (low, high) zone per band. Zones never overlap.

    Always derived from place_prices: band i's zone is the price range from
    (band i+1's price + 1 tick) up to band i's price. The last band's zone
    extends one tick below its place price.

    This guarantees each band's place_price falls inside its own zone, so a
    freshly placed order is always classified as belonging to the band that
    placed it.
    """
    tick = config.MARKET["tick_size"]
    place_prices = compute_band_prices(bands, mid, best_bid)
    zones = []
    for i, p in enumerate(place_prices):
        if i + 1 < len(place_prices):
            low = _snap_to_tick(place_prices[i + 1] + tick)
        else:
            low = _snap_to_tick(p - tick)
        high = p
        if low > high:
            low = high
        zones.append((low, high))
    return zones


def orders_in_zone(orders: list[OpenOrder], zone: tuple[float, float]
                   ) -> list[OpenOrder]:
    return [o for o in orders if _in_zone(o.price, zone)]


# ---------------------------------------------------------------------------
# Per-band decisions
# ---------------------------------------------------------------------------

def decide_band(
    band: dict, band_index: int, n_bands: int,
    place_price: float, in_band: list[OpenOrder],
) -> tuple[list[str], list[PlacementAction]]:
    """For one band: return (cancels, places).

    current < min_amount  → place new (if deficit large enough)
    min ≤ current ≤ max   → no action
    current > max_amount  → trim
    """
    current = sum(o.size_usd for o in in_band)
    cancels = []
    places = []

    if current < band["min_amount"]:
        deficit = band["avg_amount"] - current
        min_placement_usd = config.MARKET["order_min_size"] * place_price
        if deficit >= min_placement_usd:
            places.append(PlacementAction(
                side="BUY", price=place_price, size_usd=deficit,
                band_index=band_index,
            ))

    elif current > band["max_amount"]:
        excess = current - band["avg_amount"]
        cancels.extend(_select_orders_to_cancel(
            in_band, excess, band_index, n_bands))

    return cancels, places


def _select_orders_to_cancel(in_band: list[OpenOrder], excess_usd: float,
                             band_index: int, n_bands: int) -> list[str]:
    """Inner band: cancel closest to mid first. Outer: furthest. Middle: smallest."""
    is_inner = band_index == 0
    is_outer = band_index == n_bands - 1

    if is_inner:
        sorted_orders = sorted(in_band, key=lambda o: -o.price)
    elif is_outer:
        sorted_orders = sorted(in_band, key=lambda o: o.price)
    else:
        sorted_orders = sorted(in_band, key=lambda o: o.size_usd)

    cancels = []
    cancelled_size = 0.0
    for o in sorted_orders:
        if cancelled_size >= excess_usd:
            break
        cancels.append(o.order_id)
        cancelled_size += o.size_usd
    return cancels


# ---------------------------------------------------------------------------
# Halt checks
# ---------------------------------------------------------------------------

def check_halts(book: FilteredBook, fair_value: float, mid: Optional[float]
                ) -> Optional[str]:
    if mid is None:
        return "no significant best bid or ask in filtered book"

    lo, hi = config.MID_QUOTING_RANGE
    if not (lo <= mid <= hi):
        return f"mid {mid:.4f} outside quoting range [{lo}, {hi}]"

    tick = config.MARKET["tick_size"]
    diff_ticks = abs(fair_value - mid) / tick
    if diff_ticks >= config.FV_HALT_TICKS:
        return (f"fair_value {fair_value:.4f} vs mid {mid:.4f}: "
                f"{diff_ticks:.1f} ticks divergent")
    return None


# ---------------------------------------------------------------------------
# Position-limit gate
# ---------------------------------------------------------------------------

def position_allows_buy(position_usd: float) -> bool:
    return position_usd < config.POSITION_LIMIT_USD


# ---------------------------------------------------------------------------
# Main entry
# ---------------------------------------------------------------------------

def compute_decision_for_book(
    raw_orderbook: dict,
    fair_value_for_book: float,
    position_usd: float,
    open_orders: list[OpenOrder],
    token_label: str,
) -> Decision:
    book = filter_book(raw_orderbook)
    mid = compute_mid(book, fair_value_for_book)

    halt_reason = check_halts(book, fair_value_for_book, mid)
    if halt_reason is not None:
        return Decision(
            halt=True,
            halt_reason=f"[{token_label}] {halt_reason}",
            cancel_order_ids=[o.order_id for o in open_orders],
            place=[],
            mid=mid,
            book_summary=f"{token_label} bb={book.best_bid} ba={book.best_ask}",
        )

    cancels = []
    places = []
    bands = config.BUY_BANDS
    n_bands = len(bands)

    if not position_allows_buy(position_usd):
        cancels.extend(o.order_id for o in open_orders if o.side == "BUY")
        return Decision(
            halt=False, halt_reason=None,
            cancel_order_ids=cancels, place=[],
            mid=mid,
            book_summary=f"{token_label} bb={book.best_bid} ba={book.best_ask} (at limit)",
        )

    buy_orders = [o for o in open_orders if o.side == "BUY"]
    place_prices = compute_band_prices(bands, mid, book.best_bid)
    zones = compute_band_zones(bands, mid, book.best_bid)


    # Cancel orders not in any band's zone
    for o in buy_orders:
        if not any(_in_zone(o.price, z) for z in zones):
            cancels.append(o.order_id)

    # Per-band: top up if under, trim if over
    for i, band in enumerate(bands):
        in_band = [o for o in orders_in_zone(buy_orders, zones[i])
                   if o.order_id not in cancels]
        band_cancels, band_places = decide_band(
            band=band, band_index=i, n_bands=n_bands,
            place_price=place_prices[i], in_band=in_band,
        )
        cancels.extend(band_cancels)
        places.extend(band_places)

    return Decision(
        halt=False,
        halt_reason=None,
        cancel_order_ids=cancels,
        place=places,
        mid=mid,
        book_summary=f"{token_label} bb={book.best_bid} ba={book.best_ask}",
    )