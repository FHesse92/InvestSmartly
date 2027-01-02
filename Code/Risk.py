"""The tab "Risk": how much share prices went up and down in the period shown.

calculate(items, start, end, euro)   figures of each company, and how alike they moved

items = [{"symbol": ..., "dividends": True/False}, ...]. Days are counted since 1 January 1970.

The figures and how they are calculated:
day           typical daily change (standard deviation)
year          fluctuation per year = day x square root of 252 trading days
fall          largest fall = lowest value after a high / that high - 1
recovery      from the low of the largest fall until the old high was reached again
below         how far each day was below the highest value so far; the chart shows this
correlations  1 = two companies always move together, 0 = they have nothing to do with each other
"""
import math
from bisect import bisect_right

import Yahoo_Finance

TRADING_DAYS = 252  # in a year
FEWEST_DAYS = 21
FEWEST_WEEKS = 26  # half a year, for the correlation


def calculate(items, start, end, euro):
    companies, weeks = [], []
    for item in items:
        days, prices = Yahoo_Finance.get_series(item["symbol"], item.get("dividends"), euro)
        first = max(bisect_right(days, start) - 1, 0)
        last = bisect_right(days, end)
        days, prices = [max(day, start) for day in days[first:last]], prices[first:last]
        if not days:
            raise Yahoo_Finance.YahooError("%s has no prices in this period." % item["symbol"])
        values = [price / prices[0] * 100 for price in prices]
        companies.append({"symbol": item["symbol"], "days": days, "values": values, **_figures(values)})
        weeks.append(_weekly_changes(days, values))
    return {"companies": companies, "correlations": [
        [None if a is b else _correlation(a, b) for b in weeks] for a in weeks]}


def deviation(numbers):
    """The standard deviation: the typical distance from the average."""
    average = sum(numbers) / len(numbers)
    return math.sqrt(sum((x - average) ** 2 for x in numbers) / (len(numbers) - 1))


def _figures(values):
    """"from", "low" and "back" are positions: the high before the largest fall, its low, and the recovery."""
    changes = [new / old - 1 for old, new in zip(values, values[1:])]
    day = deviation(changes) if len(changes) >= FEWEST_DAYS else None
    high = before = low = 0
    fall, below = 0, []
    for i, value in enumerate(values):
        if value >= values[high]:
            high = i
        below.append(value / values[high] - 1)
        if below[-1] < fall:
            fall, before, low = below[-1], high, i
    back = next((i for i in range(low + 1, len(values)) if values[i] >= values[before]), None) if fall else None
    return {"day": day, "year": day and day * math.sqrt(TRADING_DAYS), "fall": fall,
            "from": before, "low": low, "back": back, "below": below}


def _weekly_changes(days, values):
    """Exchanges close at different hours, so single days don't match well."""
    last = {(day + 3) // 7: value for day, value in zip(days, values)}
    return {week: value / last[week - 1] - 1 for week, value in last.items() if week - 1 in last}


def _correlation(a, b):
    weeks = [week for week in a if week in b]
    if len(weeks) < FEWEST_WEEKS:
        return None
    x, y = [a[week] for week in weeks], [b[week] for week in weeks]
    middle_x, middle_y = sum(x) / len(x), sum(y) / len(y)
    together = sum((p - middle_x) * (q - middle_y) for p, q in zip(x, y))
    alone = sum((p - middle_x) ** 2 for p in x) * sum((q - middle_y) ** 2 for q in y)
    return together / math.sqrt(alone) if alone else None
