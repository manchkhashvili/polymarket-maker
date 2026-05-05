import re
from datetime import datetime, timezone

from binance import get_btc_spot
from deribit import get_iv_for_market, get_btc_instruments
from pricing import probability_above, probability_below


def parse_strike(question):
    """Extract strike price from question text. Handles $80,000 / $80000 format."""
    match = re.search(r'\$([\d,]+)', question)
    if not match:
        return None
    return float(match.group(1).replace(",", ""))


def parse_direction(question):
    """Detect 'above' or 'below' direction. Returns 'above', 'below', or None."""
    q = question.lower()
    if "above" in q:
        return "above"
    elif "below" in q:
        return "below"
    return None


def compute_fair_value(market, instruments=None):
    """Given a Polymarket market dict, compute the YES-side probability."""
    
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
    
    try:
        spot = get_btc_spot()
    except Exception as e:
        return {"is_valid": False, "reason": f"binance error: {e}"}
    
    if spot <= 0:
        return {"is_valid": False, "reason": f"binance returned bad spot: {spot}"}
    
    target_expiry_ts = int(end_date.timestamp())
    iv_data = get_iv_for_market(strike, target_expiry_ts, instruments)
    
    if iv_data is None:
        return {"is_valid": False, "reason": "could not get IV from Deribit"}
    
    iv = iv_data["iv"]
    deribit_spot = iv_data["underlying_price"]
    response_age = iv_data["response_age_seconds"]
    
    if iv < 0.05 or iv > 2.00:
        return {"is_valid": False, "reason": f"IV out of range: {iv*100:.1f}%"}
    
    if response_age > 60:
        return {"is_valid": False, "reason": f"Deribit response stale: {response_age:.0f}s old"}
    
    spot_diff_pct = abs(spot - deribit_spot) / spot
    if spot_diff_pct > 0.01:
        return {
            "is_valid": False,
            "reason": f"spot disagreement: Binance ${spot:,.0f} vs Deribit ${deribit_spot:,.0f} ({spot_diff_pct*100:.2f}%)"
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
        }
    }


if __name__ == "__main__":
    fake_market = {
        "question": "Will the price of Bitcoin be above $80,000 on May 8?",
        "endDate": "2026-05-08T12:00:00Z",
    }
    
    result = compute_fair_value(fake_market)
    
    if result["is_valid"]:
        p = result["probability"]
        inputs = result["inputs"]
        print(f"Question: {fake_market['question']}")
        print(f"  Spot: ${inputs['spot']:,.2f}")
        print(f"  Strike: ${inputs['strike']:,.0f}")
        print(f"  Direction: {inputs['direction']}")
        print(f"  T: {inputs['T_days']:.2f} days")
        print(f"  IV: {inputs['iv']*100:.2f}%")
        print(f"  → Probability YES: {p:.4f} ({p*100:.2f}%)")
    else:
        print(f"Invalid: {result['reason']}")