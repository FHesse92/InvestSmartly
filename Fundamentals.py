"""Calculates key figures from company accounts.

get_fundamentals(symbol, industry)   key figures now, the amounts behind them ("parts"),
                                     and key figures for each past year

"Now" uses the last twelve months where Yahoo has them, otherwise the last
annual report, together with today's share price. Past years use that year's
accounts and the share price at the end of the financial year.

The figures and their formulas:
pe               market value / profit
ev_ebit          (market value + net debt) / operating profit before interest and tax
fcf_yield        free cash flow / market value
pb               market value / equity
margin           operating profit / revenue
roic             operating profit after tax / invested capital
roe              profit / equity
revenue_growth   now: average per year over the years available; past: against the year before
eps_growth       the same for profit per share
net_debt_ebitda  (debt - cash) / (operating profit + depreciation); below 0 = more cash than debt
interest_cover   operating profit / interest
debt_equity      debt / equity
dividend_yield   dividends paid / market value
payout           dividends paid / profit
shares           change in the number of shares, as for revenue_growth
"""
from bisect import bisect_right
from datetime import date

import Yahoo_Finance

# Without meaning for banks and insurers: their debt and cash are part of the business
NOT_FOR_FINANCIALS = (
    "ev_ebit", "fcf_yield", "margin", "roic", "net_debt_ebitda", "interest_cover", "debt_equity")
NEEDS_MARKET_VALUE = ("pe", "ev_ebit", "fcf_yield", "pb", "dividend_yield")

# Yahoo counts Berkshire's shares as A shares; one A share equals 1500 B shares
SHARE_FACTOR = {"BRK-B": 1500}
# US certificates that stand for several shares, although price and accounts are both in dollars
CERTIFICATES = {"BP", "SHEL", "HSBC", "RIO", "BHP", "BTI", "DEO", "UL"}


def get_fundamentals(symbol, industry=""):
    accounts = Yahoo_Finance.get_financials(symbol)
    history = Yahoo_Finance.get_price_history(symbol)
    currency = accounts["currency"]
    annual, quarterly, trailing = accounts["annual"], accounts["quarterly"], accounts["trailing"]
    notes = []

    kind = industry.lower()
    financial = "bank" in kind or "insurance" in kind
    if financial:
        notes.append("Bank or insurer: figures on debt, cash flow and operating profit don't apply.")
    if "insurance" in kind:
        notes.append("Accounting rules for many insurers changed in 2023, so revenue growth across "
                     "that year says little.")
    if "auto manufacturers" in kind:
        notes.append("Car maker: the debt includes loans and leases to customers, so it looks high.")

    certificate = symbol in CERTIFICATES or ("." not in symbol and history["currency"] != currency)
    if certificate:
        notes.append("Shares traded in the USA may be certificates for several shares, so valuation "
                     "figures are left out. Choose the listing in the home country instead.")

    price_at = _price_function(history, currency)

    def market_value(day, shares):
        price = None if certificate else price_at(day)
        return price * shares * SHARE_FACTOR.get(symbol, 1) if price and shares else None

    years = []
    dates = sorted(set(annual.get("NetIncomeCommonStockholders", {})) | set(annual.get("StockholdersEquity", {})))
    for i, day in enumerate(dates):
        items = {name: values.get(day) for name, values in annual.items()}
        before = {name: values.get(dates[i - 1]) for name, values in annual.items()} if i else {}
        years.append({
            "date": day,
            **_figures(_parts(items, market_value(day, items.get("OrdinarySharesNumber"))), financial),
            **_growth(before, items, 1),
        })

    # The newest value of every item, whichever report it comes from
    items, as_of = {}, ""
    for name in set(annual) | set(quarterly) | set(trailing):
        newest = {}
        for report in (annual, trailing if name in Yahoo_Finance.FLOWS else quarterly):
            newest.update(report.get(name, {}))
        if newest:
            items[name] = newest[max(newest)]
            if name == "NetIncomeCommonStockholders":
                as_of = max(newest)
    # Debt and cash must come from the same day
    debt, cash = ({**annual.get(n, {}), **quarterly.get(n, {})} for n in ("TotalDebt", "CashAndCashEquivalents"))
    both = set(debt) & set(cash)
    if both:
        items["TotalDebt"], items["CashAndCashEquivalents"] = debt[max(both)], cash[max(both)]

    parts = _parts(items, market_value(None, items.get("OrdinarySharesNumber")))
    now = _figures(parts, financial)
    if len(dates) > 1:
        first, last = ({name: v.get(d) for name, v in annual.items()} for d in (dates[0], dates[-1]))
        span = round((date.fromisoformat(dates[-1]) - date.fromisoformat(dates[0])).days / 365.25)
        now.update(_growth(first, last, max(span, 1)))
        parts.update({
            "years": max(span, 1), "first_year": dates[0][:4], "last_year": dates[-1][:4],
            "revenue_first": first.get("OperatingRevenue"), "revenue_last": last.get("OperatingRevenue"),
            "eps_first": _per_share(first), "eps_last": _per_share(last),
            "shares_first": first.get("OrdinarySharesNumber"), "shares_last": last.get("OrdinarySharesNumber"),
        })
    return {"currency": currency, "as_of": as_of, "now": now, "parts": parts, "years": years, "notes": notes}


def _parts(items, value):
    """The amounts that go into the formulas, in the currency of the accounts."""
    get = items.get
    ebit, depreciation = get("EBIT"), get("ReconciledDepreciation")
    debt, cash = get("TotalDebt"), get("CashAndCashEquivalents")
    tax = min(max(get("TaxRateForCalcs") if get("TaxRateForCalcs") is not None else 0.25, 0), 0.5)
    net_debt = debt - cash if debt is not None and cash is not None else None
    return {
        "market_value": value,
        "enterprise_value": value + net_debt if value is not None and net_debt is not None else None,
        "profit": get("NetIncomeCommonStockholders"),
        "equity": get("StockholdersEquity"),
        "revenue": get("OperatingRevenue"),
        "ebit": ebit,
        "operating_profit": get("OperatingIncome") if get("OperatingIncome") is not None else ebit,
        "profit_after_tax": ebit * (1 - tax) if ebit is not None else None,
        "ebitda": ebit + depreciation if ebit is not None and depreciation is not None else None,
        "capital": get("InvestedCapital"),
        "free_cash_flow": get("FreeCashFlow"),
        "debt": debt,
        "net_debt": net_debt,
        "interest": get("InterestExpense"),
        "dividends": abs(get("CashDividendsPaid")) if get("CashDividendsPaid") is not None else None,
    }


def _figures(parts, financial):
    """Calculate the figures of one point in time. Text instead of a number says why it's missing."""
    figures = {
        "pe": _ratio(parts["market_value"], parts["profit"], "loss"),
        "ev_ebit": _ratio(parts["enterprise_value"], parts["ebit"], "loss"),
        "fcf_yield": _ratio(parts["free_cash_flow"], parts["market_value"]),
        "pb": _ratio(parts["market_value"], parts["equity"], "negative equity"),
        "margin": _ratio(parts["operating_profit"], parts["revenue"]),
        "roic": _ratio(parts["profit_after_tax"], parts["capital"]),
        "roe": _ratio(parts["profit"], parts["equity"], "negative equity"),
        "net_debt_ebitda": _ratio(parts["net_debt"], parts["ebitda"], "loss"),
        "interest_cover": _ratio(parts["ebit"], parts["interest"]),
        "debt_equity": _ratio(parts["debt"], parts["equity"], "negative equity"),
        "dividend_yield": _ratio(parts["dividends"], parts["market_value"]),
        "payout": _ratio(parts["dividends"], parts["profit"], "loss"),
    }
    if financial:
        figures.update(dict.fromkeys(NOT_FOR_FINANCIALS, "not used"))
    return figures


def _growth(first, last, years):
    """Average change per year between two annual reports."""
    def change(old, new):
        if old is None or new is None:
            return None
        if old <= 0 or new <= 0:
            return "loss"
        return (new / old) ** (1 / years) - 1

    return {
        "revenue_growth": change(first.get("OperatingRevenue"), last.get("OperatingRevenue")),
        "eps_growth": change(_per_share(first), _per_share(last)),
        "shares": change(first.get("OrdinarySharesNumber"), last.get("OrdinarySharesNumber")),
    }


def _per_share(items):
    profit, shares = items.get("NetIncomeCommonStockholders"), items.get("OrdinarySharesNumber")
    return profit / shares if profit is not None and shares else None


def _ratio(top, bottom, if_not_positive=None):
    """Divide, or say why that makes no sense."""
    if top is None or bottom is None:
        return None
    return top / bottom if bottom > 0 else if_not_positive


def _price_function(history, currency):
    """Return a function giving the share price on a date, in the currency of the accounts."""
    def euro_rate(name):
        return None if name == "EUR" else Yahoo_Finance.get_euro_rate(name)

    def value_on(series, day):
        position = bisect_right(series["days"], day) - 1
        return series["close"][position] if position >= 0 else None

    same = history["currency"] == currency
    rate_from, rate_to = (None, None) if same else (euro_rate(history["currency"]), euro_rate(currency))

    def price_at(day=None):
        number = history["days"][-1] if day is None else (date.fromisoformat(day) - date(1970, 1, 1)).days
        price = value_on(history, number)
        if same or price is None:
            return price
        per_euro_from = value_on(rate_from, number) if rate_from else 1
        per_euro_to = value_on(rate_to, number) if rate_to else 1
        return price / per_euro_from * per_euro_to if per_euro_from and per_euro_to else None

    return price_at
