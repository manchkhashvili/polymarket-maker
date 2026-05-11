import re
from datetime import datetime, timezone

from binance import get_btc_spot
from deribit import get_iv_for_market
from pricing import probability_above, probability_below


def parse_strike(question):
    """Extract strike from question text. Handles '$80,000' or '$80000'."""
    match = re.search(r'\$([\d,]+)', question)
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def parse_direction(question):
    """Detect 'above' or 'below'. Returns 'above', 'below', or None."""
    q = question.lower()
    if "above" in q:
        return "above"
    if "below" in q:
        return "below"
    return None


def compute_fair_value(market):
    """Compute YES-side probability for a Polymarket BTC market.

    market: dict with 'question' (str) and 'endDate' (ISO 8601 str).
    Returns {is_valid: bool, ...}. On success: probability + inputs.
    """
    strike = parse_strike(market["question"])
    if strike is None:
        return {"is_valid": False, "reason": "could not parse strike"}

    direction = parse_direction(market["question"])
    if direction is None:
        return {"is_valid": False, "reason": "could not parse direction"}

    if not market.get("endDate"):
        return {"is_valid": False, "reason": "no endDate"}

    end_date = datetime.fromisoformat(market["endDate"].replace("Z", "+00:00"))
    now = datetime.now(timezone.utc)
    T_seconds = (end_date - now).total_seconds()
    T_years = T_seconds / (365.25 * 24 * 3600)

    if T_seconds < 3600:
        return {"is_valid": False, "reason": f"expiry too close: {T_seconds/60:.0f} minutes"}

    # Spot from Binance because Polymarket settles BTC markets against
    # Binance BTCUSDT. Deribit's index spot is fetched alongside IV and
    # used only as a sanity check (below).
    try:
        spot = get_btc_spot()
    except Exception as e:
        return {"is_valid": False, "reason": f"binance error: {e}"}

    if spot <= 0:
        return {"is_valid": False, "reason": f"binance returned bad spot: {spot}"}

    target_expiry_ts = int(end_date.timestamp())
    iv_data = get_iv_for_market(strike, target_expiry_ts)
    if iv_data is None:
        return {"is_valid": False, "reason": "could not get IV from Deribit"}

    iv = iv_data["iv"]
    deribit_spot = iv_data["underlying_price"]
    response_age = iv_data["response_age_seconds"]

    if iv < 0.05 or iv > 2.00:
        return {"is_valid": False, "reason": f"IV out of range: {iv*100:.1f}%"}

    if response_age > 60:
        return {"is_valid": False, "reason": f"Deribit response stale: {response_age:.0f}s"}

    # Sanity: Binance vs Deribit-index should agree to within ~1%.
    # Disagreement means one source is stale — halt rather than guess.
    spot_diff_pct = abs(spot - deribit_spot) / spot
    if spot_diff_pct > 0.01:
        return {
            "is_valid": False,
            "reason": (f"spot disagreement: Binance ${spot:,.0f} vs "
                       f"Deribit ${deribit_spot:,.0f} ({spot_diff_pct*100:.2f}%)"),
        }

    if direction == "above":
        prob = probability_above(spot, strike, T_years, iv)
    else:
        prob = probability_below(spot, strike, T_years, iv)

    return {
        "is_valid": True,
        "probability": prob,
        "inputs": {
            "spot": spot,
            "strike": strike,
            "direction": direction,
            "T_days": T_seconds / 86400,
            "iv": iv,
        },
    }


if __name__ == "__main__":
    from datetime import timedelta
    test_expiry = (datetime.now(timezone.utc) + timedelta(days=2)).isoformat()
    fake_market = {
        "question": "Will the price of Bitcoin be above $82,000 on test date?",
        "endDate": test_expiry,
    }
    result = compute_fair_value(fake_market)
    if result["is_valid"]:
        p = result["probability"]
        i = result["inputs"]
        print(f"Spot: ${i['spot']:,.2f}  Strike: ${i['strike']:,.0f}  "
              f"T: {i['T_days']:.2f}d  IV: {i['iv']*100:.2f}%")
        print(f"→ P(YES): {p:.4f} ({p*100:.2f}%)")
    else:
        print(f"Invalid: {result['reason']}")