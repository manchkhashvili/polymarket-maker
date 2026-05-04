import requests


def get_btc_spot():
    url = "https://api.binance.com/api/v3/ticker/price"
    params = {"symbol": "BTCUSDT"}
    response = requests.get(url, params=params)
    data = response.json()
    return float(data["price"])


if __name__ == "__main__":
    price = get_btc_spot()
    print(f"BTC spot: ${price:,.2f}")