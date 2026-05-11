import requests

BINANCE_URL = "https://api.binance.com/api/v3/ticker/price"
REQUEST_TIMEOUT = 5  # seconds


def get_btc_spot():
    """Current BTC/USDT spot price from Binance."""
    response = requests.get(
        BINANCE_URL,
        params={"symbol": "BTCUSDT"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    return float(response.json()["price"])


if __name__ == "__main__":
    print(f"BTC spot: ${get_btc_spot():,.2f}")