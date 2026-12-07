"""Polymarket taker fees (official docs, trading/fees): fee_usdc = C x feeRate x p x (1 - p), taker only, rounded to 5 dp.

feeRate comes per market from Gamma (`feesEnabled` + `feeSchedule.rate`; 0.01 for most crypto, 0.05 for some).
Only exponent == 1 has been observed; for other exponents the price term is raised to that power (unverified).
Cost per share the taker actually pays = p + fee/share.
"""


def fee_per_share(price: float, rate: float, exponent: float = 1.0) -> float:
    return rate * (price * (1 - price)) ** exponent if rate > 0 else 0.0


def fee_usd(shares: float, price: float, rate: float, exponent: float = 1.0) -> float:
    return round(shares * fee_per_share(price, rate, exponent), 5)


def all_in_cost(price: float, rate: float, exponent: float = 1.0) -> float:
    return price + fee_per_share(price, rate, exponent)


def shares_for_budget(budget_usd: float, price: float, rate: float, exponent: float = 1.0) -> tuple[float, float]:
    """Shares and fee when `budget_usd` must cover price AND fee."""
    c = all_in_cost(price, rate, exponent)
    sh = budget_usd / c
    return sh, fee_usd(sh, price, rate, exponent)
