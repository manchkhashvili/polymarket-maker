"""Smoke test for the new polymarket.py functions.

Run after extending polymarket.py with get_trades, get_balance, post_heartbeat.
Just calls each function and prints output. No orders placed.

Goal: confirm the shape of return values before we use them in bot logic.
"""
from polymarket import make_client, get_trades, get_balance, post_heartbeat


# May 10 BTC > $80k market
CONDITION_ID = "0x098ce6adfb86675af40290435b6d57748dbbe9364bceea47119e6f87d98713e0"
YES_TOKEN_ID = "0x8c5ced403a6d9275d64ead2f5ca7c56350b1677bc2103eb356e125a21723ff7b"


def main():
    client = make_client()
    print("Auth OK\n")
    
    print("=" * 60)
    print("1. USDC collateral balance")
    print("=" * 60)
    bal_usdc = get_balance(client)
    print(f"Type: {type(bal_usdc)}")
    print(f"Value: {bal_usdc}\n")
    
    print("=" * 60)
    print("2. Conditional balance for YES token (May 10 BTC>$80k)")
    print("=" * 60)
    bal_yes = get_balance(client, token_id=YES_TOKEN_ID)
    print(f"Type: {type(bal_yes)}")
    print(f"Value: {bal_yes}\n")
    
    print("=" * 60)
    print("3. Trade history for May 10 market")
    print("=" * 60)
    trades = get_trades(client, market_condition_id=CONDITION_ID)
    print(f"Type: {type(trades)}")
    print(f"Count: {len(trades) if hasattr(trades, '__len__') else 'unknown'}")
    print(f"First trade (if any): {trades[0] if trades and len(trades) > 0 else 'none'}\n")
    
    print("=" * 60)
    print("4. Heartbeat")
    print("=" * 60)
    try:
        hb = post_heartbeat(client)
        print(f"Type: {type(hb)}")
        print(f"Value: {hb}")
    except AttributeError as e:
        print(f"FAILED — client.post_heartbeat doesn't exist: {e}")
        print("Will need to implement via raw requests.post() instead.")
    except Exception as e:
        print(f"FAILED — {type(e).__name__}: {e}")


if __name__ == "__main__":
    main()