"""Bands-based quote logic. Pure functions, no I/O.

Inputs (per call):
    raw_orderbook: from polymarket.get_orderbook()
    fair_value:    P(YES) from fair_value.py (or 1-P(YES) for NO side)
    position_usd:  current position in dollar notional
    open_orders:   list of our resting orders

Output: a Decision describing what to cancel and what to place.

Bands sit at percentage offsets from a weighted mid, then are CLAMPED to
ensure buy quotes never sit at or above best_bid (which would make them
takers). Cascading clamp guarantees ladder structure (each band ≤ 1 tick
below the previous).

Two regimes for buy-side band prices:
- mid >= 0.50: percentage-based bands (band's avg_margin from mid)
- mid <  0.50: band 0 still %, band N = band N-1 minus N*cascade_step_ticks

The low-mid regime exists because at low prices, percentage bands collapse
onto each other after rounding (e.g. at mid=0.30, 2% margin = 0.6 ticks,
which rounds to 1 tick — same as a 4% margin gives 1.2 ticks → 1 tick).
The cascade regime forces strict 1+ tick separation between bands.
"""

import math
from dataclasses import dataclass, field
from typing import Optional

import config


# ---------------------------------------------------------------------------
# Mid weights: 40% bid + 40% ask + 20% fair_value
# ---------------------------------------------------------------------------

MID_WEIGHT_BID = 0.4
MID_WEIGHT_ASK = 0.4
MID_WEIGHT_FV = 0.2

# Threshold below which we use cascade-by-ticks instead of percentage bands.
LOW_MID_THRESHOLD = 0.50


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
    """Apply MIN_BOOK_LEVEL_NOTIONAL_USD filter."""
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
# Mid (weighted)
# ---------------------------------------------------------------------------

def compute_mid(book: FilteredBook, fair_value: float) -> Optional[float]:
    if book.best_bid is None or book.best_ask is None:
        return None
    return (MID_WEIGHT_BID * book.best_bid
            + MID_WEIGHT_ASK * book.best_ask
            + MID_WEIGHT_FV * fair_value)


# ---------------------------------------------------------------------------
# Tick math
# ---------------------------------------------------------------------------

def _round_down_to_tick(price: float) -> float:
    """Round DOWN to nearest tick. For BUY orders — lower price = safer."""
    tick = config.MARKET["tick_size"]
    return math.floor((price + 1e-9) / tick) * tick


def _round_up_to_tick(price: float) -> float:
    """Round UP to nearest tick. For SELL orders. Currently unused."""
    tick = config.MARKET["tick_size"]
    return math.ceil((price - 1e-9) / tick) * tick


def _snap_to_tick(price: float) -> float:
    """Snap to nearest tick grid value, eliminating float artifacts."""
    tick = config.MARKET["tick_size"]
    return round(price / tick) * tick


# ---------------------------------------------------------------------------
# Band placement: regime-dependent
# ---------------------------------------------------------------------------

def compute_band_prices(
    side: str, bands: list[dict], mid: float,
    best_bid: float, best_ask: float,
) -> list[float]:
    """Return place_price for each band.

    BUY-only. Two regimes:
    - High mid (>= 0.50): percentage-based, cascading by 1 tick min
    - Low mid (< 0.50): band 0 = %, others = previous - cascade_step_ticks
    """
    if side != "BUY":
        raise NotImplementedError("only BUY supported")

    tick = config.MARKET["tick_size"]
    prices = []

    if mid >= LOW_MID_THRESHOLD:
        # Percentage regime
        ceiling = best_bid
        for band in bands:
            raw = mid * (1 - band["avg_margin"])
            clamped = min(raw, ceiling)
            clamped = _round_down_to_tick(clamped)
            prices.append(clamped)
            ceiling = _snap_to_tick(clamped - tick)
    else:
        # Cascade regime: band 0 by %, others by tick step from previous
        raw = mid * (1 - bands[0]["avg_margin"])
        prev = _round_down_to_tick(min(raw, best_bid))
        prices.append(prev)

        for band in bands[1:]:
            step = band.get("cascade_step_ticks", 1)
            prev = _snap_to_tick(prev - step * tick)
            prices.append(prev)

    return prices


def compute_band_zones(
    side: str, bands: list[dict], mid: float,
    best_bid: float, best_ask: float,
) -> list[tuple[float, float]]:
    """Return (low, high) zone for each band. Zones never overlap.

    Order in zone == "belongs to" that band.
    """
    if side != "BUY":
        raise NotImplementedError("only BUY supported")

    tick = config.MARKET["tick_size"]

    if mid >= LOW_MID_THRESHOLD:
        # Percentage regime
        zones = []
        ceiling = best_bid
        for band in bands:
            raw_high = mid * (1 - band["min_margin"])
            raw_low = mid * (1 - band["max_margin"])
            high = min(raw_high, ceiling)
            high = _round_down_to_tick(high)
            low = _round_down_to_tick(raw_low)
            if low > high:
                low = high
            zones.append((low, high))
            ceiling = _snap_to_tick(low - tick)
        return zones

    # Cascade regime: each zone wraps its place_price.
    # Band i's zone extends from (band i+1's price + 1 tick) to (band i's price).
    place_prices = compute_band_prices(side, bands, mid, best_bid, best_ask)
    zones = []
    for i, p in enumerate(place_prices):
        if i + 1 < len(place_prices):
            next_p = place_prices[i + 1]
            low = _snap_to_tick(next_p + tick)
        else:
            low = _snap_to_tick(p - tick)
        high = p
        if low > high:
            low = high
        zones.append((low, high))
    return zones


def orders_in_zone(orders: list[OpenOrder], zone: tuple[float, float],
                   side: str) -> list[OpenOrder]:
    low, high = zone
    return [o for o in orders
            if o.side == side and low <= o.price <= high]


# ---------------------------------------------------------------------------
# Per-band decisions
# ---------------------------------------------------------------------------

def decide_band(
    side: str, band: dict, band_index: int, n_bands: int,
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
        # Skip tiny deficits (float-rounding). Server rejects size=0.
        # Floor: need to be able to place at least order_min_size shares.
        min_placement_usd = config.MARKET["order_min_size"] * place_price
        if deficit >= min_placement_usd:
            places.append(PlacementAction(
                side=side, price=place_price, size_usd=deficit,
                band_index=band_index,
            ))

    elif current > band["max_amount"]:
        excess = current - band["avg_amount"]
        cancels.extend(_select_orders_to_cancel(
            in_band, excess, side, band_index, n_bands))

    return cancels, places


def _select_orders_to_cancel(in_band: list[OpenOrder], excess_usd: float,
                             side: str, band_index: int, n_bands: int
                             ) -> list[str]:
    """Inner band: cancel closest to mid. Outer: furthest. Middle: smallest first."""
    is_inner = band_index == 0
    is_outer = band_index == n_bands - 1

    if is_inner:
        sorted_orders = sorted(in_band,
                               key=lambda o: -o.price if side == "BUY" else o.price)
    elif is_outer:
        sorted_orders = sorted(in_band,
                               key=lambda o: o.price if side == "BUY" else -o.price)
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

def position_allows_side(side: str, position_usd: float) -> bool:
    if side == "BUY" and position_usd >= config.POSITION_LIMIT_USD:
        return False
    return True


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
    side = "BUY"
    bands = config.BUY_BANDS
    n_bands = len(bands)

    if not position_allows_side(side, position_usd):
        cancels.extend(o.order_id for o in open_orders if o.side == side)
        return Decision(
            halt=False, halt_reason=None,
            cancel_order_ids=cancels, place=[],
            mid=mid,
            book_summary=f"{token_label} bb={book.best_bid} ba={book.best_ask} (at limit)",
        )

    side_orders = [o for o in open_orders if o.side == side]

    place_prices = compute_band_prices(side, bands, mid,
                                       book.best_bid, book.best_ask)
    zones = compute_band_zones(side, bands, mid,
                               book.best_bid, book.best_ask)

    # Cancel any orders not in any band's zone
    for o in side_orders:
        in_some_band = any(low <= o.price <= high for (low, high) in zones)
        if not in_some_band:
            cancels.append(o.order_id)

    # Per-band: top up if under, trim if over
    for i, band in enumerate(bands):
        in_band = [o for o in orders_in_zone(side_orders, zones[i], side)
                   if o.order_id not in cancels]
        band_cancels, band_places = decide_band(
            side=side, band=band, band_index=i, n_bands=n_bands,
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