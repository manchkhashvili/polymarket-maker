import os
import time
from dotenv import load_dotenv
from py_clob_client_v2 import (
    ClobClient,
    OrderArgs,
    OrderType,
    OrderPayload,
    PartialCreateOrderOptions,
    Side,
)


HOST = "https://clob.polymarket.com"
CHAIN_ID = 137
SIGNATURE_TYPE = 1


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
    
    return client


def get_orderbook(client, token_id):
    return client.get_order_book(token_id)


def get_midpoint(client, token_id):
    result = client.get_midpoint(token_id)
    return float(result["mid"])


def place_limit_order(client, token_id, side, price, size, tick_size="0.01", neg_risk=False):
    return client.create_and_post_order(
        order_args=OrderArgs(
            token_id=token_id,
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


if __name__ == "__main__":
    client = make_client()
    print("Auth successful\n")
    
    print("Cancelling any existing open orders...")
    print(cancel_all(client))
    print()
    
    yes_token = "26986708195158700571278152804386584887032328564807122674965182939535547052640"
    
    print("Placing test order: BUY 50 @ $0.10")
    response = place_limit_order(
        client=client,
        token_id=yes_token,
        side=Side.BUY,
        price=0.10,
        size=50,
        tick_size="0.01",
    )
    print(f"Response: {response}\n")
    
    placed_order_id = response.get("orderID")
    
    # wait a moment for propagation
    time.sleep(2)
    
    orders = get_open_orders(client)
    print(f"Open orders raw: {orders}")
    print(f"Type: {type(orders)}")
    
    # cancel the order we just placed regardless of whether get_open_orders returns it
    if placed_order_id:
        print(f"\nCancelling order {placed_order_id}...")
        print(cancel_order(client, placed_order_id))