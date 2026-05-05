import requests
import math
from datetime import datetime, timezone


DERIBIT_API = "https://www.deribit.com/api/v2/public"


def get_btc_instruments():
    """Fetch all currently-active BTC options."""
    url = f"{DERIBIT_API}/get_instruments"
    params = {
        "currency": "BTC",
        "kind": "option",
        "expired": "false"
    }
    response = requests.get(url, params=params)
    return response.json()["result"]


def find_bracketing_expiries(target_ts, expiries):
    """Given a target unix timestamp (seconds) and sorted list of expiries,
    return (before, after) — the closest Deribit expiry before and after target.
    Either may be None if target is outside the range."""
    before = None
    after = None
    
    for ts in expiries:
        if ts <= target_ts:
            before = ts
        elif ts > target_ts:
            after = ts
            break
    
    return before, after


def get_iv_at_strike(expiry_ts, target_strike, instruments):
    """Find the call option at the given expiry whose strike is closest to
    target_strike, fetch its ticker, and return mark_iv as a decimal."""
    
    matching = [
        inst for inst in instruments
        if inst["expiration_timestamp"] // 1000 == expiry_ts
        and inst["option_type"] == "call"
    ]
    
    if not matching:
        return None
    
    closest = min(matching, key=lambda inst: abs(inst["strike"] - target_strike))
    instrument_name = closest["instrument_name"]
    actual_strike = closest["strike"]
    
    url = f"{DERIBIT_API}/ticker"
    params = {"instrument_name": instrument_name}
    response = requests.get(url, params=params)
    data = response.json()
    
    if "result" not in data:
        return None
    
    mark_iv_pct = data["result"].get("mark_iv")
    if mark_iv_pct is None:
        return None
    
    return {
        "instrument_name": instrument_name,
        "actual_strike": actual_strike,
        "iv": mark_iv_pct / 100,
    }


def get_iv_at_strike_with_meta(expiry_ts, target_strike, instruments):
    """Like get_iv_at_strike but also returns underlying_price and response timestamp."""
    matching = [
        inst for inst in instruments
        if inst["expiration_timestamp"] // 1000 == expiry_ts
        and inst["option_type"] == "call"
    ]
    
    if not matching:
        return None
    
    closest = min(matching, key=lambda inst: abs(inst["strike"] - target_strike))
    
    url = f"{DERIBIT_API}/ticker"
    params = {"instrument_name": closest["instrument_name"]}
    response = requests.get(url, params=params)
    data = response.json()
    
    if "result" not in data:
        return None
    
    result = data["result"]
    mark_iv_pct = result.get("mark_iv")
    underlying = result.get("underlying_price")
    timestamp_ms = result.get("timestamp")
    
    if mark_iv_pct is None or underlying is None:
        return None
    
    return {
        "iv": mark_iv_pct / 100,
        "underlying_price": underlying,
        "timestamp_ms": timestamp_ms,
    }


def interpolate_iv(expiry_before_ts, iv_before, expiry_after_ts, iv_after, target_ts, now_ts):
    """Linearly interpolate variance between two expiries to get IV at target.
    Times measured in years from now. Returns IV as a decimal."""
    
    SECONDS_PER_YEAR = 365.25 * 24 * 3600
    
    T_before = (expiry_before_ts - now_ts) / SECONDS_PER_YEAR
    T_after = (expiry_after_ts - now_ts) / SECONDS_PER_YEAR
    T_target = (target_ts - now_ts) / SECONDS_PER_YEAR
    
    var_before = iv_before ** 2 * T_before
    var_after = iv_after ** 2 * T_after
    
    var_target = var_before + (var_after - var_before) * (T_target - T_before) / (T_after - T_before)
    
    iv_target = math.sqrt(var_target / T_target)
    
    return iv_target


def get_iv_for_market(target_strike, target_expiry_ts, instruments=None):
    """Top-level function: given a strike and Polymarket expiry timestamp,
    return interpolated IV plus Deribit's underlying price + response freshness."""
    if instruments is None:
        instruments = get_btc_instruments()
    
    expiries = sorted({inst["expiration_timestamp"] // 1000 for inst in instruments})
    before, after = find_bracketing_expiries(target_expiry_ts, expiries)
    
    if before is None or after is None:
        return None
    
    iv_before_data = get_iv_at_strike_with_meta(before, target_strike, instruments)
    iv_after_data = get_iv_at_strike_with_meta(after, target_strike, instruments)
    
    if iv_before_data is None or iv_after_data is None:
        return None
    
    now_ts = int(datetime.now(timezone.utc).timestamp())
    iv_target = interpolate_iv(
        before, iv_before_data["iv"],
        after, iv_after_data["iv"],
        target_expiry_ts, now_ts
    )
    
    underlying = iv_before_data["underlying_price"]
    response_age = (now_ts * 1000 - iv_before_data["timestamp_ms"]) / 1000
    
    return {
        "iv": iv_target,
        "underlying_price": underlying,
        "response_age_seconds": response_age,
    }


if __name__ == "__main__":
    instruments = get_btc_instruments()
    expiries = sorted({inst["expiration_timestamp"] // 1000 for inst in instruments})
    
    print(f"Found {len(expiries)} unique BTC option expiries\n")
    
    test_target = datetime(2026, 5, 8, 12, 0, tzinfo=timezone.utc)
    test_target_ts = int(test_target.timestamp())
    
    before, after = find_bracketing_expiries(test_target_ts, expiries)
    
    print(f"Polymarket target: {test_target}")
    print(f"  Bracket before: {datetime.fromtimestamp(before, tz=timezone.utc)}")
    print(f"  Bracket after:  {datetime.fromtimestamp(after, tz=timezone.utc)}\n")
    
    target_strike = 80000
    
    iv_before = get_iv_at_strike(before, target_strike, instruments)
    iv_after = get_iv_at_strike(after, target_strike, instruments)
    
    print(f"At strike ${target_strike:,}:")
    print(f"  Before ({iv_before['instrument_name']}): IV = {iv_before['iv']*100:.2f}%")
    print(f"  After  ({iv_after['instrument_name']}): IV = {iv_after['iv']*100:.2f}%")
    
    now_ts = int(datetime.now(timezone.utc).timestamp())
    iv_target = interpolate_iv(
        before, iv_before["iv"],
        after, iv_after["iv"],
        test_target_ts, now_ts
    )
    
    print(f"\nInterpolated IV at target: {iv_target*100:.2f}%")