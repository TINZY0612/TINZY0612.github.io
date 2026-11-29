"""Deterministic long-only gold allocation. Dates are completed UTC daily bars.

The public-data version is separate from the Refinitiv research backtest.
No credentials, network access, or order execution belong in this module.
"""
import bisect
import calendar
import datetime as dt
import math

VERSION = "gold-goldprice-v1"
RISK_BUDGET = 0.16


def months_before(day, months):
    index = day.year * 12 + day.month - 1 - months
    year, month = divmod(index, 12)
    return dt.date(year, month + 1, min(day.day, calendar.monthrange(year, month + 1)[1]))


def previous_business_day(day):
    day -= dt.timedelta(days=1)
    while day.weekday() > 4:
        day -= dt.timedelta(days=1)
    return day


def asof(series, day):
    dates = sorted(series)
    position = bisect.bisect_right(dates, day) - 1
    if position < 0:
        raise ValueError("Required earlier observation is missing")
    key = dates[position]
    return key, series[key]


def ewma_volatility(prices):
    """Match pandas ewm(com=60, adjust=False, min_periods=63).std(bias=False)."""
    values = [prices[d] for d in sorted(prices)]
    returns = [b / a - 1 for a, b in zip(values, values[1:])]
    if len(returns) < 63:
        raise ValueError("At least 63 daily returns are required")
    mean, variance, squared_weights = returns[0], 0.0, 1.0
    alpha = 1 / 61
    for value in returns[1:]:
        delta = value - mean
        mean += alpha * delta
        variance = (1 - alpha) * (variance + alpha * delta * delta)
        squared_weights = (1 - alpha) ** 2 * squared_weights + alpha ** 2
    vol = math.sqrt(252 * variance / (1 - squared_weights))
    if not math.isfinite(vol) or vol <= 1e-8:
        raise ValueError("Volatility is zero or invalid")
    return vol


def policy_signal(yield2, funds, day):
    cutoff = previous_business_day(day)
    sessions = [d for d in sorted(yield2) if d <= cutoff][-20:]
    if len(sessions) != 20:
        raise ValueError("Twenty Treasury sessions are required")
    spreads = []
    for date in sessions:
        funds_date, rate = asof(funds, date)
        if (date - funds_date).days > 7:
            raise ValueError("Federal funds observation is stale")
        spreads.append(yield2[date] - rate)
    if (cutoff - sessions[-1]).days > 7:
        raise ValueError("Treasury observations are stale")
    return {"score": int(sum(spreads) < 0), "spread_pp": sum(spreads) / 20,
            "as_of": sessions[-1].isoformat(), "rate_cutoff": cutoff.isoformat(),
            "yield2": yield2[sessions[-1]], "funds": asof(funds, sessions[-1])[1]}


def momentum(prices, cash_rates, day, months, month_end=False):
    # For official month-end decisions use the last close of the calendar
    # lookback month, as in the paper. Daily previews use calendar anniversaries.
    start = months_before(day, months)
    if month_end:
        start = start.replace(day=calendar.monthrange(start.year, start.month)[1])
    first, initial = asof(prices, start)
    if (start - first).days > 7:
        raise ValueError("Lookback closing price is missing")
    final, last = asof(prices, day)
    dates = [first] + [d for d in sorted(prices) if first < d <= final]
    carry = 1.0
    for earlier, later in zip(dates, dates[1:]):
        rate_date, rate = asof(cash_rates, previous_business_day(later))
        if (later - rate_date).days > 10:
            raise ValueError("Cash carry input is stale")
        carry *= (1 + rate / 100) ** ((later - earlier).days / 365.25)
    gold_return = last / initial - 1
    excess = gold_return - (carry - 1)
    return {"score": int(excess > 0), "excess_return": excess,
            "gold_return": gold_return, "cash_carry": carry - 1,
            "start": first.isoformat(), "end": final.isoformat()}


def allocation(prices, rates, day, month_end=False):
    eligible = {d: p for d, p in prices.items() if d <= day}
    actual, _ = asof(eligible, day)
    m6 = momentum(eligible, rates["DGS3MO"], actual, 6, month_end)
    m12 = momentum(eligible, rates["DGS3MO"], actual, 12, month_end)
    vol = ewma_volatility(eligible)
    policy = policy_signal(rates["DGS2"], rates["DFF"], actual)
    score = (m6["score"] + m12["score"]) / 2
    weight = min(1.0, ((score + policy["score"]) / 2) * RISK_BUDGET / vol)
    return {"as_of": actual.isoformat(), "weight": weight, "cash_weight": 1 - weight,
            "momentum6": m6, "momentum12": m12, "momentum_score": score,
            "volatility": vol, "policy": policy, "risk_budget": RISK_BUDGET}


def validate_prices(prices, today):
    if len(prices) < 260:
        raise ValueError("Insufficient daily history for both momentum horizons")
    dates = sorted(prices)
    if any(d >= today or d.weekday() > 4 for d in dates):
        raise ValueError("Partial, future or weekend bars are not accepted")
    if any(not math.isfinite(p) or p <= 0 for p in prices.values()):
        raise ValueError("Gold prices must be positive and finite")
    if (today - dates[-1]).days > 5:
        raise ValueError("Daily gold history is stale")
    if any((b - a).days > 7 for a, b in zip(dates, dates[1:])):
        raise ValueError("Gold history has an unexplained gap")
    if any(abs(prices[b] / prices[a] - 1) > .30 for a, b in zip(dates, dates[1:])):
        raise ValueError("An extreme daily move needs source review")
