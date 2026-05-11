import math
from scipy.stats import norm


def probability_above(spot, strike, T_years, iv):
    """Probability that BTC ends above strike at time T, given current spot and IV.
    
    Args:
        spot: current price of BTC (USD)
        strike: the price threshold (USD)
        T_years: time to expiry in years (e.g. 5/365 for 5 days)
        iv: implied volatility as decimal (0.40 for 40%)
    
    Returns:
        Probability between 0 and 1.
    """
    if T_years <= 0:
        return 1.0 if spot > strike else 0.0
    
    d2 = (math.log(spot / strike) + (-(iv ** 2)/ 2) * T_years) / (iv * math.sqrt(T_years))
    return norm.cdf(d2)


def probability_below(spot, strike, T_years, iv):
    """Probability that BTC ends below strike. Just 1 minus probability_above."""
    return 1.0 - probability_above(spot, strike, T_years, iv)


if __name__ == "__main__":
    # quick sanity test using the worked example from earlier
    spot = 80000
    strike = 85000
    T = 5 / 365
    iv = 0.40
    
    p = probability_above(spot, strike, T, iv)
    print(f"P(BTC > ${strike:,} in 5 days at {iv*100:.0f}% IV) = {p:.4f} ({p*100:.2f}%)")
    
    # higher vol → higher probability of reaching strike above spot
    p_high_vol = probability_above(spot, strike, T, 0.80)
    print(f"P(BTC > ${strike:,} in 5 days at 80% IV) = {p_high_vol:.4f} ({p_high_vol*100:.2f}%)")
    
    # below same strike — should sum to 1 with above
    p_below = probability_below(spot, strike, T, iv)
    print(f"P(BTC < ${strike:,} in 5 days at {iv*100:.0f}% IV) = {p_below:.4f} ({p_below*100:.2f}%)")
    print(f"Above + below = {p + p_below:.4f}")