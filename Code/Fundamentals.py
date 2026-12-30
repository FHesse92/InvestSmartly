"""Calculates key figures from company accounts.

get_fundamentals(symbol, industry)   key figures now, the amounts behind them ("parts"),
                                     and key figures for each past year
                                     for banks and insurers also "rough" (figures that say
                                     little for them), for insurers "insurance" (solvency and combined ratio)
get_price_drivers(symbol, industry, start, end)
                                     how much of a price change came from profit and
                                     how much from the valuation (P/E)

"Now" uses the last twelve months where Yahoo has them, otherwise the last
annual report, together with today's share price. Past years use that year's
accounts and the share price at the end of the financial year.

The figures and their formulas:
pe               market value / profit
ev_ebit          (market value + net debt) / operating profit before interest and tax
fcf_yield        free cash flow / market value
pb               market value / equity
ptbv             market value / equity without goodwill and other intangible assets
margin           operating profit / revenue
roic             operating profit after tax / invested capital
roe              profit / equity
revenue_growth   now: average per year over the years available; past: against the year before
eps_growth       the same for profit per share
net_debt_ebitda  (debt - cash) / (operating profit + depreciation); below 0 = more cash than debt
interest_cover   operating profit / interest
debt_equity      debt / equity
equity_ratio     equity / everything the company owns
dividend_yield   dividends paid / market value
payout           dividends paid / profit
total_yield      (dividends + share buybacks) / market value
shares           change in the number of shares, as for revenue_growth
"""
import math
from bisect import bisect_left, bisect_right
from datetime import date

import Insurance_Figures
import Official_Reports
import Yahoo_Finance

# Without meaning for insurers: most of their cash belongs to customers until it is paid out
NOT_FOR_INSURERS = ("ev_ebit", "fcf_yield", "margin", "roic", "net_debt_ebitda")
# For banks, borrowed money is also the raw material, and interest its price
NOT_FOR_BANKS = NOT_FOR_INSURERS + ("interest_cover", "debt_equity")

# Numbers that are looked up in official filings if Yahoo doesn't have them
GAPS = {
    "PretaxIncome": "profit before tax", "InterestExpense": "interest", "ReconciledDepreciation": "depreciation",
    "FreeCashFlow": "free cash flow", "CashDividendsPaid": "dividends", "RepurchaseOfCapitalStock": "share buybacks",
    "StockholdersEquity": "equity", "TotalAssets": "total assets", "CashAndCashEquivalents": "cash",
}

# Yahoo counts Berkshire's shares as A shares; one A share equals 1500 B shares
SHARE_FACTOR = {"BRK-B": 1500}
# US certificates that stand for several shares, although price and accounts are both in dollars
CERTIFICATES = {"BP", "SHEL", "HSBC", "RIO", "BHP", "BTI", "DEO", "UL"}


def get_fundamentals(symbol, industry="", name=""):
    accounts = Yahoo_Finance.get_financials(symbol)
    history = Yahoo_Finance.get_price_history(symbol)
    currency = accounts["currency"]
    annual, quarterly, trailing = accounts["annual"], accounts["quarterly"], accounts["trailing"]
    notes = []

    kind = industry.lower()
    insurer = "insurance" in kind and "broker" not in kind  # a broker is an ordinary service company
    not_used = NOT_FOR_BANKS if "bank" in kind else NOT_FOR_INSURERS if insurer else ()
    if "bank" in kind:
        notes.append("Bank: borrowed money is its raw material, so figures on debt, cash flow and operating "
                     "profit are only rough. The equity ratio shows its safety cushion.")
    if insurer:
        notes.append("Insurer: figures on cash flow, operating margin and net debt are only rough, because most of "
                     "the cash belongs to customers. Debt can include deposits at the insurer's own bank, so "
                     "debt-to-equity is only a rough comparison.")
        notes.append("Accounting rules for many insurers changed in 2023, so revenue growth across "
                     "that year says little.")
    insurance = Insurance_Figures.get_figures(symbol) if insurer else None
    if insurance and insurance["note"]:
        notes.append(insurance["note"])
    if "auto manufacturers" in kind:
        notes.append("Car maker: the debt includes loans and leases to customers, so it looks high.")

    certificate = _is_certificate(symbol, history, currency)
    if certificate:
        notes.append("Shares traded in the USA may be certificates for several shares, so valuation "
                     "figures are left out. Choose the listing in the home country instead.")

    filled = _fill_gaps(annual, symbol, name, currency)
    if filled:
        notes.append("Missing at Yahoo and taken from the company's filings with the US regulator SEC: %s."
                     % ", ".join(filled))
    ebit_note = _add_ebit(accounts, "bank" in kind, insurer)
    if ebit_note:
        notes.append(ebit_note)

    # Some balances of a year end are only in the quarterly reports
    for name in Yahoo_Finance.BALANCES:
        for day in annual.get("NetIncomeCommonStockholders", {}):
            if day in quarterly.get(name, {}):
                annual.setdefault(name, {}).setdefault(day, quarterly[name][day])

    price_at = _price_function(history, currency)

    def market_value(day, shares):
        price = None if certificate else price_at(day)
        return price * shares * SHARE_FACTOR.get(symbol, 1) if price and shares else None

    years = []
    dates = sorted(set(annual.get("NetIncomeCommonStockholders", {})) | set(annual.get("StockholdersEquity", {})))
    for i, day in enumerate(dates):
        items = {name: values.get(day) for name, values in annual.items()}
        before = {name: values.get(dates[i - 1]) for name, values in annual.items()} if i else {}
        parts = _parts(items, market_value(day, items.get("OrdinarySharesNumber")))
        years.append({
            "date": day,
            "eps": _per_share(items),
            "profit": items.get("NetIncomeCommonStockholders"),
            "share_count": items.get("OrdinarySharesNumber"),
            **_figures(parts, not_used),
            "rough": _rough(parts, not_used),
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

    # The same for operating profit and revenue
    profit_name = "OperatingIncome" if "OperatingIncome" in items else "EBIT"
    profit, revenue = ({**annual.get(n, {}), **trailing.get(n, {})} for n in (profit_name, "OperatingRevenue"))
    both = set(profit) & set(revenue)
    if both:
        items["OperatingRevenue"] = revenue[max(both)]
        if insurer:
            items[profit_name] = profit[max(both)]
    # Yahoo leaves the debt out of an insurer's capital in quarters without a figure for it
    if insurer and {"StockholdersEquity", "TotalDebt"} <= set(items):
        items["InvestedCapital"] = items["StockholdersEquity"] + items["TotalDebt"]

    parts = _parts(items, market_value(None, items.get("OrdinarySharesNumber")))
    now = _figures(parts, not_used)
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
    return {"currency": currency, "as_of": as_of, "now": now, "parts": parts, "years": years, "notes": notes,
            "rough": _rough(parts, not_used), "insurance": insurance}


def get_price_drivers(symbol, industry, start, end):
    """Split a price change into profit per share and P/E: price = profit per share x P/E.

    Uses the last financial year that had ended on the first and on the last day.
    Also returns the key figures of the years in the period. "problem" says why there is no split.
    """
    data = get_fundamentals(symbol, industry)
    history = Yahoo_Finance.get_price_history(symbol)
    days = history["days"]
    first, last = bisect_left(days, _day_number(start)), bisect_right(days, _day_number(end)) - 1
    if last <= first:
        return {"problem": "There are no prices in this period.", "years": [], "now": None, "notes": []}

    ended = [year for year in data["years"] if _day_number(year["date"]) <= days[last]]
    before = [year for year in ended if _day_number(year["date"]) <= days[first]]
    result = {
        "problem": "",
        "years": ended[max(len(before) - 1, 0):],
        "now": data["now"] if days[-1] - days[last] <= 30 else None,  # today's figures only fit a recent end
        "notes": data["notes"],
    }
    if not ended:
        result["problem"] = "Yahoo has no company accounts for this period."
    elif not before:
        result["problem"] = "Yahoo's accounts start with the year to %s, after the period began." % ended[0]["date"]
    elif before[-1] is ended[-1]:
        result["problem"] = ("No financial year ended in this period, so the yearly profit stayed the same. "
                             "The price moved with the valuation, meaning expectations.")
    elif _is_certificate(symbol, history, data["currency"]):
        result["problem"] = "These shares may be certificates for several shares, so the P/E can't be calculated."
    elif before[-1]["eps"] is None or ended[-1]["eps"] is None:
        result["problem"] = "Yahoo has no profit per share for this period."
    elif before[-1]["eps"] <= 0 or ended[-1]["eps"] <= 0:
        result["problem"] = "The company made a loss in one of the years, so there is no useful P/E."
    if result["problem"]:
        return result

    price_at, factor = _price_function(history, data["currency"]), SHARE_FACTOR.get(symbol, 1)
    used = [date.fromordinal(date(1970, 1, 1).toordinal() + days[i]).isoformat() for i in (first, last)]
    prices = [price_at(day) for day in used]
    if not all(prices):
        result["problem"] = "The exchange rate for this period is missing."
        return result
    first_eps, last_eps = before[-1]["eps"], ended[-1]["eps"]
    first_pe, last_pe = prices[0] * factor / first_eps, prices[1] * factor / last_eps
    profit, valuation = abs(math.log(last_eps / first_eps)), abs(math.log(last_pe / first_pe))
    result.update({
        "first_year": before[-1]["date"], "last_year": ended[-1]["date"], "currency": data["currency"],
        "converted": history["currency"] != data["currency"],
        "first_day": used[0], "last_day": used[1], "first_price": prices[0], "last_price": prices[1],
        "first_profit": before[-1]["profit"], "last_profit": ended[-1]["profit"],
        "first_shares": before[-1]["share_count"] * factor, "last_shares": ended[-1]["share_count"] * factor,
        "price_change": prices[1] / prices[0] - 1,
        "profit_change": last_eps / first_eps - 1,
        "valuation_change": last_pe / first_pe - 1,
        "first_eps": first_eps / factor, "last_eps": last_eps / factor,
        "first_pe": first_pe, "last_pe": last_pe,
        "profit_weight": profit / (profit + valuation) if profit + valuation else 0,
    })
    return result


def _fill_gaps(annual, symbol, name, currency):
    """Add yearly numbers that Yahoo doesn't have from official filings. Returns what was added."""
    days = sorted(annual.get("NetIncomeCommonStockholders", {}))
    if not days or all(days[-1] in annual.get(item, {}) for item in GAPS):
        return []
    official = Official_Reports.get_annual(symbol, name, currency)
    added = []
    for item, title in GAPS.items():
        for day, value in official.get(item, {}).items():
            same_day = next((d for d in days if abs(_day_number(d) - _day_number(day)) <= 7), None)
            if same_day and same_day not in annual.get(item, {}):
                annual.setdefault(item, {})[same_day] = value
                added += [title] if title not in added else []
    return added


def _add_ebit(accounts, bank, insurer):
    """Calculate EBIT where Yahoo has none. Returns a note for the user."""
    annual, note = accounts["annual"], ""
    for report in (annual, accounts["trailing"]):
        ebit, pretax, interest = (dict(report.get(n, {})) for n in ("EBIT", "PretaxIncome", "InterestExpense"))
        if bank:  # interest is a bank's cost of buying money, so it stays deducted
            ebit = pretax
            note = "Bank: profit before tax is used as EBIT, because interest is a normal cost for a bank."
        else:
            for day, value in pretax.items():
                if day in ebit:
                    continue
                if day in interest:
                    ebit[day] = value + interest[day]
                elif report.get("OperatingIncome", {}).get(day) is not None:
                    ebit[day] = report["OperatingIncome"][day]
                elif insurer and not annual.get("InterestExpense"):
                    ebit[day] = value
                    note = "Yahoo has no EBIT and no interest here, so profit before tax is used. EV/EBIT looks a bit high."
            for day, value in report.get("OperatingIncome", {}).items():
                ebit.setdefault(day, value)
        if ebit:
            report["EBIT"] = ebit
    return note if annual.get("EBIT") else ""


def _is_certificate(symbol, history, currency):
    return symbol in CERTIFICATES or ("." not in symbol and history["currency"] != currency)


def _day_number(text):
    return (date.fromisoformat(text) - date(1970, 1, 1)).days


def _parts(items, value):
    """The amounts that go into the formulas, in the currency of the accounts."""
    get = items.get
    ebit, depreciation = get("EBIT"), get("ReconciledDepreciation")
    debt, cash = get("TotalDebt"), get("CashAndCashEquivalents")
    tax = min(max(get("TaxRateForCalcs") if get("TaxRateForCalcs") is not None else 0.25, 0), 0.5)
    net_debt = debt - cash if debt is not None and cash is not None else None
    dividends = abs(get("CashDividendsPaid")) if get("CashDividendsPaid") is not None else None
    buybacks = get("RepurchaseOfCapitalStock")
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
        "before_interest": (get("PretaxIncome") + get("InterestExpense")
                            if get("PretaxIncome") is not None and get("InterestExpense") is not None else ebit),
        "dividends": dividends,
        "payouts": dividends + abs(buybacks) if dividends is not None and buybacks is not None else None,
        "assets": get("TotalAssets"),
        "tangible_equity": get("TangibleBookValue"),
    }


def _figures(parts, not_used):
    """Calculate the figures of one point in time. Text instead of a number says why it's missing."""
    figures = {
        "pe": _ratio(parts["market_value"], parts["profit"], "loss"),
        "ev_ebit": _ratio(parts["enterprise_value"], parts["ebit"], "loss"),
        "fcf_yield": _ratio(parts["free_cash_flow"], parts["market_value"]),
        "pb": _ratio(parts["market_value"], parts["equity"], "negative equity"),
        "ptbv": _ratio(parts["market_value"], parts["tangible_equity"], "negative equity"),
        "margin": _ratio(parts["operating_profit"], parts["revenue"]),
        "roic": _ratio(parts["profit_after_tax"], parts["capital"]),
        "roe": _ratio(parts["profit"], parts["equity"], "negative equity"),
        "net_debt_ebitda": _ratio(parts["net_debt"], parts["ebitda"], "loss"),
        "interest_cover": _ratio(parts["before_interest"], parts["interest"]),
        "debt_equity": _ratio(parts["debt"], parts["equity"], "negative equity"),
        "equity_ratio": _ratio(parts["equity"], parts["assets"]),
        "dividend_yield": _ratio(parts["dividends"], parts["market_value"]),
        "payout": _ratio(parts["dividends"], parts["profit"], "loss"),
        "total_yield": _ratio(parts["payouts"], parts["market_value"]),
    }
    figures.update(dict.fromkeys(not_used, "not used"))
    return figures


def _rough(parts, not_used):
    """The figures left out above. The page shows them marked as rough; the AI doesn't get them."""
    every = _figures(parts, ())
    return {key: every[key] for key in not_used}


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
        number = history["days"][-1] if day is None else _day_number(day)
        price = value_on(history, number)
        if same or price is None:
            return price
        per_euro_from = value_on(rate_from, number) if rate_from else 1
        per_euro_to = value_on(rate_to, number) if rate_to else 1
        return price / per_euro_from * per_euro_to if per_euro_from and per_euro_to else None

    return price_at
