"""Polymarket CLOB v2 client — using polymarket-apis package.

This wraps polymarket-apis (PyPI) which has full V2 deposit wallet support
including POLY_1271 (signature_type=3) with proper ERC-7739 signature wrapping.

Architecture:
- `private_key` is the owner EOA's key (signs orders)
- `address` is the deposit wallet (holds pUSD, validates via ERC-1271)
- `signature_type=POLY_1271` uses ERC-7739 wrapped signatures for V2

Earlier we used py-clob-client-v2 which only half-implemented V2 and
produced unwrapped 65-byte signatures with the EOA as signer. That was
rejected by the CLOB. polymarket-apis handles V2 correctly.
"""

import os

from dotenv import load_dotenv
from polymarket_apis import PolymarketClobClient
from polymarket_apis.types.clob_types import (
    OrderArgs,
    OrderType,
    PartialCreateOrderOptions,
    SignatureType,
)


CHAIN_ID = 137  # Polygon mainnet


# ---------------------------------------------------------------------------
# Token ID helpers
# ---------------------------------------------------------------------------

def to_decimal_token_id(token_id):
    """Polymarket APIs require ERC-1155 token IDs as decimal strings.
    Gamma API returns hex (0x...). This normalizes both forms.
    """
    if isinstance(token_id, int):
        return str(token_id)
    if isinstance(token_id, str):
        if token_id.startswith("0x") or token_id.startswith("0X"):
            return str(int(token_id, 16))
        return token_id
    raise ValueError(f"Unexpected token_id type: {type(token_id)}")


# ---------------------------------------------------------------------------
# Client setup
# ---------------------------------------------------------------------------

def make_client():
    """Initialize Polymarket V2 deposit wallet client.

    .env required:
        POLYMARKET_PRIVATE_KEY    — signer EOA private key
        POLYMARKET_FUNDER_ADDRESS — deposit wallet address (holds pUSD)
    """
    load_dotenv()

    private_key = os.getenv("POLYMARKET_PRIVATE_KEY")
    funder = os.getenv("POLYMARKET_FUNDER_ADDRESS")

    if not private_key:
        raise ValueError("POLYMARKET_PRIVATE_KEY not set in .env")
    if not funder:
        raise ValueError("POLYMARKET_FUNDER_ADDRESS not set in .env")

    # L1 — derive API creds for this signer
    client = PolymarketClobClient(
        private_key=private_key,
        address=funder,
        chain_id=CHAIN_ID,
        signature_type=SignatureType.POLY_1271,
    )
    creds = client.create_or_derive_api_creds()
    client.set_api_creds(creds)

    # Stash for any helpers
    client._funder = funder
    client._creds = creds

    return client


# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------

def get_orderbook(client, token_id):
    """Return order book as a dict (bids/asks lists of {price, size} dicts).

    Wraps OrderBookSummary pydantic model into the same dict shape that
    py-clob-client used to return, so downstream code (quotes.py) stays
    unchanged.
    """
    book = client.get_order_book(to_decimal_token_id(token_id))
    return {
        "asset_id": book.token_id,
        "market": book.condition_id,
        "bids": [{"price": str(b.price), "size": str(b.size)} for b in book.bids],
        "asks": [{"price": str(a.price), "size": str(a.size)} for a in book.asks],
    }


def get_midpoint(client, token_id):
    result = client.get_midpoint(to_decimal_token_id(token_id))
    # polymarket-apis returns a Midpoint pydantic model
    return float(result.mid)


# ---------------------------------------------------------------------------
# Order placement / management
# ---------------------------------------------------------------------------

def place_limit_order(client, token_id, side, price, size,
                      tick_size="0.01", neg_risk=False):
    """Place a GTC limit order.

    side: "BUY" or "SELL" (string)
    price: float between tick_size and 1-tick_size
    size: float, in shares (not USD)
    """
    return client.create_and_post_order(
        order_args=OrderArgs(
            token_id=to_decimal_token_id(token_id),
            price=price,
            side=side,
            size=size,
        ),
        options=PartialCreateOrderOptions(
            tick_size=tick_size,
            neg_risk=neg_risk,
        ),
        order_type=OrderType.GTC,
    )


def cancel_order(client, order_id):
    return client.cancel_order(order_id)


def cancel_all(client):
    return client.cancel_all()


def cancel_orders_for_token(client, token_id):
    """Cancel all open orders for one token (YES or NO leg)."""
    return client.cancel_orders_for_token_id(to_decimal_token_id(token_id))


def get_open_orders(client, token_id=None, condition_id=None):
    """Fetch open orders. Filter by token_id or condition_id if given."""
    kwargs = {}
    if token_id is not None:
        kwargs["token_id"] = to_decimal_token_id(token_id)
    if condition_id is not None:
        kwargs["condition_id"] = condition_id
    return client.get_orders(**kwargs)


# ---------------------------------------------------------------------------
# Inventory & balances
# ---------------------------------------------------------------------------

def get_pusd_balance(client):
    """Return COLLATERAL balance in pUSD as a float (already decimal-adjusted)."""
    return client.get_pusd_balance()


def get_token_balance(client, token_id):
    """Return YES or NO share balance as a float."""
    return client.get_token_balance(to_decimal_token_id(token_id))


def get_trades(client, condition_id=None, token_id=None,
               before=None, after=None):
    """Fetch our recent trades, filtered by market or token.

    before/after: datetime objects (pkg uses datetime, not unix ts).
    """
    kwargs = {}
    if condition_id is not None:
        kwargs["condition_id"] = condition_id
    if token_id is not None:
        kwargs["token_id"] = to_decimal_token_id(token_id)
    if before is not None:
        kwargs["before"] = before
    if after is not None:
        kwargs["after"] = after
    return client.get_trades(**kwargs)


# ---------------------------------------------------------------------------
# Heartbeat
# ---------------------------------------------------------------------------

def post_heartbeat(client):
    """Send heartbeat. Returns 'ok' string. Package handles ID lifecycle."""
    return client.send_heartbeat()


# ---------------------------------------------------------------------------
# Open-orders parsing
# ---------------------------------------------------------------------------

def parse_open_orders(raw_orders, outcome_filter=None):
    """Convert OpenOrder pydantic models to a uniform dict shape.

    Args:
        raw_orders: list[OpenOrder] from get_orders()
        outcome_filter: "Yes" or "No" (case-sensitive)

    Returns list of dicts: order_id, side, price, size_usd, outcome, asset_id.
    Filters out fully-matched orders (resting size = 0).
    """
    out = []
    for o in raw_orders:
        # OpenOrder is a pydantic model; access fields as attributes
        outcome = getattr(o, "outcome", None)
        if outcome_filter and outcome != outcome_filter:
            continue

        original = float(getattr(o, "original_size", 0) or 0)
        matched = float(getattr(o, "size_matched", 0) or 0)
        resting_size = original - matched
        if resting_size <= 0:
            continue

        price = float(o.price)
        out.append({
            "order_id": o.order_id,
            "side": o.side,
            "price": price,
            "size_usd": resting_size * price,
            "outcome": outcome,
            "asset_id": o.token_id,
        })
    return out


# ---------------------------------------------------------------------------
# Backwards-compat shim for bot.py code that still calls yes_position_usd
# ---------------------------------------------------------------------------

def yes_position_usd(client, token_id):
    """Read YES (or NO) shares balance.

    Returns shares (float). Caller multiplies by current price for USD notional.
    """
    return get_token_balance(client, token_id)