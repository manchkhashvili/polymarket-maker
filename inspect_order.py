# inspect_order.py
from polymarket import make_client, place_limit_order, get_open_orders, cancel_all
from py_clob_client_v2 import Side
import time
import json

client = make_client()
cancel_all(client)
time.sleep(2)

# Place one tiny order
token = "0x8c5ced403a6d9275d64ead2f5ca7c56350b1677bc2103eb356e125a21723ff7b"
resp = place_limit_order(client, token, Side.BUY, 0.10, 50, tick_size="0.01", neg_risk=False)
print("PLACE response:", resp)
time.sleep(2)

# Read it back
orders = get_open_orders(client)
print("\nOPEN ORDERS keys:")
if orders:
    print("first order keys:", list(orders[0].keys()))
    print("first order:", json.dumps(orders[0], indent=2, default=str))

# Clean up
cancel_all(client)
print("cleaned up")