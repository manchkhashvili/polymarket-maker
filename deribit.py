import requests
import math
import time
from datetime import datetime, timezone


DERIBIT_API = "https://www.deribit.com/api/v2/public"
REQUEST_TIMEOUT = 5  # seconds
INSTRUMENTS_CACHE_TTL = 60  # seconds

_instruments_cache = None
_instruments_cache_ts = 0.0


def get_btc_instruments(use_cache=True):
    """Fetch all currently-active BTC options. Cached for INSTRUMENTS_CACHE_TTL
    seconds — instruments rarely change, no need to refetch every iteration.
    """
    global _instruments_cache, _instruments_cache_ts
    now = time.time()
    if use_cache and _instruments_cache is not None \
            and (now - _instruments_cache_ts) < INSTRUMENTS_CACHE_TTL:
        return _instruments_cache

    response = requests.get(
        f"{DERIBIT_API}/get_instruments",
        params={"currency": "BTC", "kind": "option", "expired": "false"},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
    _instruments_cache = response.json()["result"]
    _instruments_cache_ts = now
    return _instruments_cache


def find_bracketing_expiries(target_ts, expiries):
    """Closest Deribit expiry before/after target_ts (unix seconds).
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


def get_iv_at_strike_with_meta(expiry_ts, target_strike, instruments):
    """Pick the call at expiry_ts with strike closest to target_strike, fetch
    its ticker, return mark_iv (decimal), underlying price, and timestamp."""
    matching = [
        inst for inst in instruments
        if inst["expiration_timestamp"] // 1000 == expiry_ts
        and inst["option_type"] == "call"
    ]
    if not matching:
        return None

    closest = min(matching, key=lambda inst: abs(inst["strike"] - target_strike))

    response = requests.get(
        f"{DERIBIT_API}/ticker",
        params={"instrument_name": closest["instrument_name"]},
        timeout=REQUEST_TIMEOUT,
    )
    response.raise_for_status()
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


def interpolate_iv(expiry_before_ts, iv_before, expiry_after_ts, iv_after,
                   target_ts, now_ts):
    """Linearly interpolate variance between two expiries, return IV at target.
    
    Why variance and not IV directly: in Black-Scholes, total variance
    (iv^2 * T) is approximately additive across non-overlapping time intervals,
    so it interpolates more cleanly than IV itself.
    """
    SECONDS_PER_YEAR = 365.25 * 24 * 3600

    T_before = (expiry_before_ts - now_ts) / SECONDS_PER_YEAR
    T_after = (expiry_after_ts - now_ts) / SECONDS_PER_YEAR
    T_target = (target_ts - now_ts) / SECONDS_PER_YEAR

    if T_target <= 0 or T_after <= T_before:
        raise ValueError("invalid expiry ordering for IV interpolation")

    var_before = iv_before ** 2 * T_before
    var_after = iv_after ** 2 * T_after
    var_target = var_before + (var_after - var_before) * (T_target - T_before) / (T_after - T_before)

    return math.sqrt(var_target / T_target)


def get_iv_for_market(target_strike, target_expiry_ts, instruments=None):
    """Interpolated IV at the Polymarket strike+expiry, plus Deribit spot and
    response freshness."""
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
        target_expiry_ts, now_ts,
    )

    # Underlying price is the BTC index — identical across expiries at the
    # same instant, so we just use the first response.
    underlying = iv_before_data["underlying_price"]
    response_age = (now_ts * 1000 - iv_before_data["timestamp_ms"]) / 1000

    return {
        "iv": iv_target,
        "underlying_price": underlying,
        "response_age_seconds": response_age,
    }


if __name__ == "__main__":
    from datetime import timedelta

    instruments = get_btc_instruments()
    expiries = sorted({inst["expiration_timestamp"] // 1000 for inst in instruments})
    print(f"Found {len(expiries)} unique BTC option expiries\n")

    # Pick a target ~5 days from now (between two real Deribit expiries)
    test_target = datetime.now(timezone.utc) + timedelta(days=5)
    test_target_ts = int(test_target.timestamp())
    before, after = find_bracketing_expiries(test_target_ts, expiries)

    print(f"Polymarket target: {test_target}")
    print(f"  Bracket before: {datetime.fromtimestamp(before, tz=timezone.utc)}")
    print(f"  Bracket after:  {datetime.fromtimestamp(after, tz=timezone.utc)}")

    iv_before = get_iv_at_strike_with_meta(before, 80000, instruments)
    iv_after = get_iv_at_strike_with_meta(after, 80000, instruments)
    print(f"\nIV before: {iv_before['iv']*100:.2f}%  after: {iv_after['iv']*100:.2f}%")

    now_ts = int(datetime.now(timezone.utc).timestamp())
    iv_target = interpolate_iv(
        before, iv_before["iv"], after, iv_after["iv"],
        test_target_ts, now_ts,
    )
    print(f"Interpolated IV at target: {iv_target*100:.2f}%")