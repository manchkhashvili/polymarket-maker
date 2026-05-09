import os
import time
import hmac
import hashlib
import base64
import json
import requests
from dotenv import load_dotenv
from py_clob_client_v2 import (
    ClobClient,
    OrderArgs,
    OrderType,
    OrderPayload,
    PartialCreateOrderOptions,
    Side,
    BalanceAllowanceParams,
    AssetType,
    TradeParams,
)


HOST = "https://clob.polymarket.com"
CHAIN_ID = 137
SIGNATURE_TYPE = 1


# ---------------------------------------------------------------------------
# Token ID helpers
# ---------------------------------------------------------------------------

def to_decimal_token_id(token_id):
    """Polymarket APIs require ERC-1155 token IDs as decimal strings.
    Gamma API returns them as hex (0x...). This normalizes both forms.

    Accepts: int, hex string (0x...), or decimal string.
    Returns: decimal string.
    """
    if isinstance(token_id, int):
        return str(token_id)
    if isinstance(token_id, str):
        if token_id.startswith("0x") or token_id.startswith("0X"):
            return str(int(token_id, 16))
        return token_id  # already decimal
    raise ValueError(f"Unexpected token_id type: {type(token_id)}")


# ---------------------------------------------------------------------------
# Client setup
# ---------------------------------------------------------------------------

def make_client():
    """Initialize Polymarket CLOB v2 client."""
    load_dotenv()

    private_key = os.getenv("POLYMARKET_PRIVATE_KEY")
    funder = os.getenv("POLYMARKET_FUNDER_ADDRESS")

    if not private_key:
        raise ValueError("POLYMARKET_PRIVATE_KEY not set in .env")
    if not funder:
        raise ValueError("POLYMARKET_FUNDER_ADDRESS not set in .env")

    # L1 — derive API credentials
    l1_client = ClobClient(
        host=HOST,
        chain_id=CHAIN_ID,
        key=private_key,
        signature_type=SIGNATURE_TYPE,
        funder=funder,
    )
    creds = l1_client.create_or_derive_api_key()

    # L2 — full client
    client = ClobClient(
        host=HOST,
        chain_id=CHAIN_ID,
        key=private_key,
        creds=creds,
        signature_type=SIGNATURE_TYPE,
        funder=funder,
    )

    # Stash creds + key on the client for raw-HTTP helpers (heartbeat)
    client._private_key = private_key
    client._funder = funder
    client._creds = creds

    return client


# ---------------------------------------------------------------------------
# Market data
# ---------------------------------------------------------------------------

def get_orderbook(client, token_id):
    return client.get_order_book(to_decimal_token_id(token_id))


def get_midpoint(client, token_id):
    result = client.get_midpoint(to_decimal_token_id(token_id))
    return float(result["mid"])


# ---------------------------------------------------------------------------
# Order placement / management
# ---------------------------------------------------------------------------

def place_limit_order(client, token_id, side, price, size, tick_size="0.01", neg_risk=False):
    return client.create_and_post_order(
        order_args=OrderArgs(
            token_id=to_decimal_token_id(token_id),
            price=price,
            side=side,
            size=size,
        ),
        options=PartialCreateOrderOptions(tick_size=tick_size, neg_risk=neg_risk),
        order_type=OrderType.GTC,
    )


def cancel_order(client, order_id):
    return client.cancel_order(OrderPayload(orderID=order_id))


def cancel_all(client):
    return client.cancel_all()


def get_open_orders(client):
    return client.get_open_orders()


# ---------------------------------------------------------------------------
# Inventory & lifecycle helpers
# ---------------------------------------------------------------------------

def get_trades(client, market_condition_id=None, asset_id=None, before=None, after=None):
    """Fetch our recent trades. Server controls page size; for older trades,
    pass `before` (unix timestamp seconds) to paginate.

    Args:
        market_condition_id: filter to one market by condition_id (0x...)
        asset_id: filter to one outcome token (decimal string)
        before/after: unix timestamp seconds for pagination
    """
    kwargs = {}
    if market_condition_id is not None:
        kwargs["market"] = market_condition_id
    if asset_id is not None:
        kwargs["asset_id"] = to_decimal_token_id(asset_id)
    if before is not None:
        kwargs["before"] = before
    if after is not None:
        kwargs["after"] = after

    params = TradeParams(**kwargs) if kwargs else TradeParams()
    return client.get_trades(params)


def get_balance(client, token_id=None):
    """Read on-chain balance + allowance.

    If token_id is None: returns USDC collateral balance.
    If token_id is given: returns conditional token (YES or NO) balance.

    Source of truth for inventory at startup or after a crash.
    """
    if token_id is None:
        params = BalanceAllowanceParams(asset_type=AssetType.COLLATERAL)
    else:
        params = BalanceAllowanceParams(
            asset_type=AssetType.CONDITIONAL,
            token_id=to_decimal_token_id(token_id),
        )
    return client.get_balance_allowance(params)


def post_heartbeat(client):
    """Send heartbeat to Polymarket.

    Tries SDK method first; falls back to raw HTTP if missing.
    If not called every <10s, all open orders auto-cancel (dead-man switch).
    """
    # Try SDK wrapper first
    if hasattr(client, "post_heartbeat"):
        return client.post_heartbeat()

    # Fallback: raw HTTP with L2 (HMAC) auth
    return _post_heartbeat_raw(client)


def _post_heartbeat_raw(client):
    """Raw HTTP heartbeat — used when SDK doesn't expose it.

    Builds the L2 HMAC-signed request manually using the creds stashed on
    the client by make_client().
    """
    creds = client._creds
    method = "POST"
    path = "/heartbeat"
    body = ""
    timestamp = str(int(time.time()))

    # L2 HMAC signature: HMAC-SHA256 over timestamp+method+path+body
    message = timestamp + method + path + body
    secret_bytes = base64.urlsafe_b64decode(creds.api_secret)
    sig = hmac.new(secret_bytes, message.encode("utf-8"), hashlib.sha256).digest()
    signature = base64.urlsafe_b64encode(sig).decode("utf-8")

    headers = {
        "POLY_ADDRESS": client._funder,
        "POLY_SIGNATURE": signature,
        "POLY_TIMESTAMP": timestamp,
        "POLY_API_KEY": creds.api_key,
        "POLY_PASSPHRASE": creds.api_passphrase,
        "Content-Type": "application/json",
    }

    resp = requests.post(f"{HOST}{path}", headers=headers, data=body, timeout=10)
    resp.raise_for_status()
    try:
        return resp.json()
    except ValueError:
        return {"status": resp.status_code, "text": resp.text}