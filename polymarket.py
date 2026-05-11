"""Polymarket CLOB v2 client wrapper.

Wraps polymarket-apis (PyPI). All Polymarket-specific knowledge lives here;
the rest of the code uses these functions and is SDK-agnostic.

V2 deposit wallet auth (two keys):
- POLYMARKET_PRIVATE_KEY = signer EOA's private key (signs orders)
- POLYMARKET_FUNDER_ADDRESS = deposit wallet address (holds pUSD balance)
- The signer must be authorized on the funder via Polymarket's web UI first.
- POLY_1271 = ERC-1271 wallet validation with ERC-7739 wrapped signatures.

Why polymarket-apis instead of py-clob-client-v2: the latter half-implemented
V2 and produced 65-byte unwrapped signatures the CLOB rejects. polymarket-apis
handles V2 correctly.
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
    Gamma returns hex (0x...); the CLOB returns decimal. Normalize both."""
    if isinstance(token_id, str):
        if token_id.startswith(("0x", "0X")):
            return str(int(token_id, 16))
        return token_id
    if isinstance(token_id, int):
        return str(token_id)
    raise ValueError(f"Unexpected token_id type: {type(token_id)}")


# ---------------------------------------------------------------------------
# Client setup
# ---------------------------------------------------------------------------

def make_client():
    """Initialize a V2-authenticated CLOB client from .env."""
    load_dotenv()

    private_key = os.getenv("POLYMARKET_PRIVATE_KEY")
    funder = os.getenv("POLYMARKET_FUNDER_ADDRESS")
    if not private_key:
        raise ValueError("POLYMARKET_PRIVATE_KEY not set in .env")
    if not funder:
        raise ValueError("POLYMARKET_FUNDER_ADDRESS not set in .env")

    client = PolymarketClobClient(
        private_key=private_key,
        address=funder,
        chain_id=CHAIN_ID,
        signature_type=SignatureType.POLY_1271,
    )
    creds = client.create_or_derive_api_creds()
    client.set_api_creds(creds)
    return client


# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------

def get_orderbook(client, token_id):
    """Return order book as a plain dict (bids/asks of {price, size}).
    Output matches the old py-clob-client shape so quotes.py stays unchanged."""
    book = client.get_order_book(to_decimal_token_id(token_id))
    return {
        "asset_id": book.token_id,
        "market": book.condition_id,
        "bids": [{"price": str(b.price), "size": str(b.size)} for b in book.bids],
        "asks": [{"price": str(a.price), "size": str(a.size)} for a in book.asks],
    }


# ---------------------------------------------------------------------------
# Order placement / management
# ---------------------------------------------------------------------------

def place_limit_order(client, token_id, side, price, size, tick_size, neg_risk):
    """Place a GTC limit order.

    side: "BUY" or "SELL"
    price: float, between tick_size and 1 - tick_size
    size: float, shares (not USD notional)
    tick_size: str like "0.01"
    neg_risk: bool, market-specific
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
    """Cancel all open orders for one token (YES or NO leg).
    Not used by the bot loop; exposed for ad-hoc cleanup."""
    return client.cancel_orders_for_token_id(to_decimal_token_id(token_id))


def get_open_orders(client, token_id=None, condition_id=None):
    """All open orders. Optional filters: token_id, condition_id."""
    kwargs = {}
    if token_id is not None:
        kwargs["token_id"] = to_decimal_token_id(token_id)
    if condition_id is not None:
        kwargs["condition_id"] = condition_id
    return client.get_orders(**kwargs)


# ---------------------------------------------------------------------------
# Balances & trades (diagnostic — not used by the bot loop)
# ---------------------------------------------------------------------------

def get_pusd_balance(client):
    """pUSD collateral balance as a float."""
    return client.get_pusd_balance()


def get_token_shares(client, token_id):
    """Outright YES or NO share balance as a float."""
    return client.get_token_balance(to_decimal_token_id(token_id))


def get_trades(client, condition_id=None, token_id=None, before=None, after=None):
    """Recent trades, optionally filtered. before/after take datetimes."""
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
    """CLOB heartbeat. Keeps the API key marked active."""
    return client.send_heartbeat()


# ---------------------------------------------------------------------------
# Open-orders parsing
# ---------------------------------------------------------------------------

def parse_open_orders(raw_orders, outcome_filter=None):
    """Convert OpenOrder pydantic models into uniform dicts.

    outcome_filter: "Yes" or "No" (case-sensitive, matches Polymarket's casing).
    Fully-matched orders (resting size 0) are dropped.
    """
    out = []
    for o in raw_orders:
        if outcome_filter is not None and o.outcome != outcome_filter:
            continue

        resting_size = float(o.original_size) - float(o.size_matched)
        if resting_size <= 0:
            continue

        price = float(o.price)
        out.append({
            "order_id": o.order_id,
            "side": o.side,
            "price": price,
            "size_usd": resting_size * price,
            "outcome": o.outcome,
            "asset_id": o.token_id,
        })
    return out