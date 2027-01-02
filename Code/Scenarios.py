"""The tab "Scenarios": what a share could be worth, with the user's own assumptions. Not a forecast.

get_start(symbol, name, industry, euro)   today's numbers and the suggested assumptions
calculate(request)                        prices for the assumptions, and the profit that a wished price needs

Price = profit per share x P/E. So the price after some years is
    profit per share today x (1 + growth) ^ years x P/E at the end
Turned around, a wished price needs a profit of: wished price / P/E at the end.

The range from past fluctuation uses neither profit nor assumptions:
    price x e ^ (+ or - fluctuation per year x square root of the years)
In about one of three cases, the price ends outside of it.
"""
import math
from bisect import bisect_right

import Fundamentals
import Risk
import Yahoo_Finance

GROWTH = [0, 5, 10]  # suggested profit growth in % a year, the same for every company
LOWEST, HIGHEST = 0.5, 1.5  # the suggested P/E stays within this range around today's ...
LEAST = 0.2  # ... but at least this far away from it
PAST_DAYS = 5 * 365  # for the fluctuation
FEWEST_PRICES = 61


def get_start(symbol, name, industry, euro):
    days, prices = Yahoo_Finance.get_series(symbol, euro=euro)
    first = max(bisect_right(days, days[-1] - PAST_DAYS) - 1, 0)
    changes = [math.log(new / old) for old, new in zip(prices[first:], prices[first + 1:])]
    swing = None
    if len(changes) >= FEWEST_PRICES:
        # Trading days per year from the data itself, so it also fits other calendars
        swing = Risk.deviation(changes) * math.sqrt(len(changes) / (days[-1] - days[first]) * 365.25)
    result = {"price": prices[-1], "swing": swing, "since": days[first], "pe": None, "eps": None, "suggested": None}

    try:
        accounts = Fundamentals.get_fundamentals(symbol, industry, name)
    except Yahoo_Finance.YahooError:
        return result  # without accounts, only the range from past fluctuation is possible
    pe = accounts["now"].get("pe")
    if pe and pe > 0:
        result.update(pe=pe, eps=prices[-1] / pe, suggested=_suggest(pe, accounts["years"]))
    return result


def _suggest(pe, years):
    """Today's P/E in the middle, beside it the lowest and highest of the past years, within limits."""
    past = [year for year in years if (year.get("pe") or 0) > 0]
    values = [year["pe"] for year in past] or [pe]
    low = min(pe * (1 - LEAST), max(pe * LOWEST, min(values)))
    high = max(pe * (1 + LEAST), min(pe * HIGHEST, max(values)))
    return {"growth": GROWTH, "pe": [round(x, 1) for x in (low, pe, high)],
            "basis": past[0]["date"][:4] if past else ""}


def calculate(request):
    """request = {"price", "eps", "pe", "swing", "years", "wish": % a year or None,
                  "cases": [{"growth": %, "pe"} or None, ...]}"""
    price, years = request["price"], request["years"]
    result = {"cases": [], "need": None, "low": None, "high": None}
    if request.get("swing"):
        factor = math.exp(request["swing"] * math.sqrt(years))
        result.update(low=price / factor, high=price * factor)
    if not request.get("pe"):
        return result

    eps = request["eps"]
    for case in request["cases"]:
        if case:
            target = eps * (1 + case["growth"] / 100) ** years * case["pe"]
            case = {"growth": case["growth"] / 100, "pe": case["pe"], "target": target,
                    "total": target / price - 1, "yearly": (target / price) ** (1 / years) - 1}
        result["cases"].append(case)
    if request.get("wish") is not None and any(result["cases"]):
        wish = request["wish"] / 100
        target = price * (1 + wish) ** years
        result["need"] = {"wish": wish, "target": target, "rows": [
            _needed(case["pe"], target, eps, wish, request["pe"], years)
            for case in sorted(filter(None, result["cases"]), key=lambda case: case["pe"])]}
    return result


def _needed(pe_then, target, eps, wish, pe_now, years):
    profit = target / pe_then
    return {"pe": pe_then, "needed": profit, "change": profit / eps - 1,
            "growth": (1 + wish) * (pe_now / pe_then) ** (1 / years) - 1}
