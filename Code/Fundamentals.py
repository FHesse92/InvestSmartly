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
import gzip
import json
import math
import re
import threading
import xml.etree.ElementTree as ElementTree
from bisect import bisect_left, bisect_right
from datetime import date
from itertools import combinations
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import Shared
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
    insurance = get_insurance_figures(symbol) if insurer else None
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
    official = get_annual(symbol, name, currency)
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


# ========== Insurers ============================================================================================
# Solvency and combined ratios of insurers. Yahoo doesn't have them, and no free data service does.
#
# get_insurance_figures(symbol)    {"solvency": {...} or None, "combined": {...} or None, "note": ..., "own": True/False}
#
# They come from Company_Data.json: taken from company reports, each with its source.

OLD_AFTER_DAYS = 200


def get_insurance_figures(symbol):
    supplied, own = (
        Shared.company_data("insurance").get(symbol) or {}, Shared.memory("insurance").get(symbol) or {})
    result = {name: own.get(name) or supplied.get(name) for name in ("solvency", "combined")}
    result["note"] = "" if own.get("solvency") else supplied.get("note", "")
    result["own"] = bool(own)
    if result["solvency"]:
        age = (date.today() - date.fromisoformat(result["solvency"]["date"])).days
        result["solvency"] = dict(result["solvency"], old=age > OLD_AFTER_DAYS)
    return result


# ========== Official filings at the SEC =========================================================================
# Company accounts from the SEC, the US regulator. They come straight from the companies' filings.
#
# The SEC has all companies listed in the USA, including many from other countries, such as HSBC or
# Shell. Other companies are missing. It wants to know who is calling, so this only works if the
# Windows environment variable SEC_CONTACT holds your email address. It is sent only to sec.gov.
#
# get_annual(symbol, name, currency)   {item: {date: value}} with the same names as in Yahoo_Finance
# cross_check(symbol, name)            compares Yahoo's numbers with the filings
# get_report_areas(symbol, name)              revenue by business area and by product, from the latest annual report

REPORT_TIMEOUT_SECONDS = 20
COMPANIES_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json"
FOLDER_URL = "https://www.sec.gov/Archives/edgar/data/%d/%s/"
PAGE_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=%010d&type=%s"

# Yahoo's item: its names in US accounts and in international accounts (IFRS), and the sign Yahoo uses
ITEMS = {
    "OperatingRevenue": (["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                          "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"], ["Revenue"], 1),
    "OperatingIncome": (["OperatingIncomeLoss"], ["ProfitLossFromOperatingActivities"], 1),
    "PretaxIncome": (["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquity"
                      "MethodInvestments"], ["ProfitLossBeforeTax"], 1),
    "InterestExpense": (["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
                        ["InterestExpense", "FinanceCosts"], 1),
    "NetIncomeCommonStockholders": (
        ["NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss"],
        ["ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity", "ProfitLossAttributableToOwnersOfParent"], 1),
    "ReconciledDepreciation": (["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
                                "DepreciationAndAmortization"], ["DepreciationAndAmortisationExpense"], 1),
    "CashDividendsPaid": (["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
                          ["DividendsPaidClassifiedAsFinancingActivities"], -1),
    "RepurchaseOfCapitalStock": (["PaymentsForRepurchaseOfCommonStock"], ["PaymentsToAcquireOrRedeemEntitysShares"], -1),
    "StockholdersEquity": (["StockholdersEquity"], ["EquityAttributableToOwnersOfParent", "Equity"], 1),
    "TotalAssets": (["Assets"], ["Assets"], 1),
    "CashAndCashEquivalents": (["CashAndCashEquivalentsAtCarryingValue"], ["CashAndCashEquivalents"], 1),
    # Free cash flow is the first minus the second
    "from operations": (["NetCashProvidedByUsedInOperatingActivities"], ["CashFlowsFromUsedInOperatingActivities"], 1),
    "investments": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
                    ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"], 1),
}
CHECKED = (
    ("OperatingRevenue", "Revenue"), ("PretaxIncome", "Profit before tax"),
    ("NetIncomeCommonStockholders", "Profit"), ("StockholdersEquity", "Equity"), ("TotalAssets", "Total assets"),
    ("CashDividendsPaid", "Dividends paid"), ("FreeCashFlow", "Free cash flow"),
)
YEARS_CHECKED = 2

# How a report marks that an amount belongs to one part of the company: US accounts and IFRS
REPORT_PARTS = re.compile(r"Segment|Product|Brand|Therap|Franchise|Division|Business", re.I)  # areas and products
REPORT_PLACES = {"StatementGeographicalAxis", "GeographicalAreasAxis"}
SEGMENTS = {"StatementBusinessSegmentsAxis", "SegmentsAxis"}
OUTSIDE = re.compile(r"^(External|Unaffiliated)Customers?Member$", re.I)  # without sales inside the company
MORE_REVENUE = ["RegulatedAndUnregulatedOperatingRevenue", "ElectricUtilityRevenue", "RealEstateRevenueNet",
                "OperatingLeaseLeaseIncome", "OilAndGasRevenue", "HealthCareOrganizationRevenue", "PremiumsEarnedNet",
                "RevenuesExcludingInterestAndDividends"]  # other names for revenue in some industries
SAYS_NOTHING = re.compile(  # names that tell nothing about the business
    r"product and service,? other|(net |total )?(products?|services?|goods)( and (products?|services?|other))*( sales| revenues?)?$|(all |total )?other\b.*|"
    r"(products?|services?),? other$|corporate.*|collaborati.*|royalt.*|alliance.*|licen[cs].*|reportable.*|operating.*|"
    r"total.*|excluding.*|.*eliminations?.*|(single|one) .*segment|segments?$", re.I)
WHOLE_SEGMENT = {"ConsolidationItemsAxis", "SegmentConsolidationItemsAxis"}  # before sales between the segments
REGION = re.compile(r"america|europe|emea|asia|pacific|international|domestic|africa|middle east|china|japan|india|"
                    r"united states|canada|germany|kingdom|world|overseas|north|latin|foreign", re.I)
XBRL, DIMENSIONS = "{http://www.xbrl.org/2003/instance}", "{http://xbrl.org/2006/xbrldi}"
LINK, XLINK = "{http://www.xbrl.org/2003/linkbase}", "{http://www.w3.org/1999/xlink}"
MOST_PARTS, MOST_PRODUCTS = 7, 60
SAME, CLOSE = 0.01, 0.05  # allowed differences

_reports_cache = {}
_reports_lock = threading.Lock()


class ReportError(Exception):
    """A problem in words that can be shown to the user."""


def get_annual(symbol, name, currency):
    """Return the yearly numbers, or {} if the SEC doesn't have the company or can't be reached."""
    try:
        choices = _choices(symbol, name, currency)[0]
    except ReportError:
        return {}
    return {item: {day: values[0] for day, values in days.items()} for item, days in choices.items()}


def cross_check(symbol, name):
    """Return {"state": "checked" or "missing", "rows": [...], "url": ...} for the last two years."""
    accounts = Yahoo_Finance.get_financials(symbol)
    choices, number = _choices(symbol, name, accounts["currency"])
    rows = []
    for item, title in CHECKED:
        yahoo, official = accounts["annual"].get(item, {}), choices.get(item, {})
        for day in sorted(yahoo)[-YEARS_CHECKED:]:
            same_day = next((d for d in official if abs((_report_date(d) - _report_date(day)).days) <= 7), None)
            if not same_day:
                continue
            # A filing can name several kinds of revenue or profit. The one Yahoo chose counts.
            value = min(official[same_day], key=lambda v: abs(v - yahoo[day]))
            gap = abs(value - yahoo[day]) / max(abs(value), abs(yahoo[day]), 1)
            rows.append({"title": title, "date": day, "yahoo": yahoo[day], "official": value, "gap": gap,
                         "result": "same" if gap <= SAME else "close" if gap <= CLOSE else "different"})
    return {"state": "checked" if rows else "missing", "rows": rows, "currency": accounts["currency"],
            "url": PAGE_URL % (number, "10-K" if "." not in symbol else "20-F") if number else ""}


def get_report_areas(symbol, name):
    """Return {"areas": {name: amount}, "products": {name: amount}, "total": ..., "year": ...}, or None.

    A report can divide the revenue in several ways: by segment, by therapeutic area, by product or by region,
    and often in one table within another. The division that says most about the business is chosen.
    "products" are single products, if the report names them in addition.
    """
    number = _find_number(symbol, name)
    facts = _get_report(FACTS_URL % number) if number else None
    filing = _latest_report(facts.get("facts", {})) if facts else None
    if not filing:
        return None
    folder = FOLDER_URL % (number, filing.replace("-", ""))
    files = [entry["name"] for entry in (_get_report(folder + "index.json") or {}).get("directory", {}).get("item", [])]
    file = next((name for name in files if name.endswith("_htm.xml")), None)
    body = _load_report(folder + file) if file else None
    if not body:
        return None
    try:
        found = _read_areas(body)
    except (ElementTree.ParseError, ValueError):
        return None
    if found:
        file = next((name for name in files if name.endswith("_lab.xml")), None)
        names = _read_names(_load_report(folder + file)) if file else {}
        for part in ("areas", "products"):
            amounts = {}
            for member, amount in found[part].items():
                name = names.get(member) or _readable(member)
                amounts[name] = amounts.get(name, 0) + amount
            found[part] = amounts
    return found


def _latest_report(facts):
    """The number of the newest annual report."""
    names = [("us-gaap", tag) for tag in ITEMS["TotalAssets"][0]] + [("ifrs-full", tag) for tag in ITEMS["TotalAssets"][1]]
    entries = [entry for system, tag in names for unit in facts.get(system, {}).get(tag, {}).get("units", {}).values()
               for entry in unit if entry.get("form") in ("10-K", "20-F", "40-F")]
    return max(entries, key=lambda entry: entry.get("filed", ""))["accn"] if entries else None


def _read_areas(body):
    root = ElementTree.fromstring(body)
    parts = {}  # context -> (position in the report, last day, {axis: member})
    for position, context in enumerate(root.iter(XBRL + "context")):
        start, end = context.find(".//" + XBRL + "startDate"), context.find(".//" + XBRL + "endDate")
        if start is None or end is None or context.find(".//" + DIMENSIONS + "typedMember") is not None:
            continue
        if not 340 <= (_report_date(end.text.strip()) - _report_date(start.text.strip())).days <= 385:
            continue
        members = {m.get("dimension").split(":")[-1]: m.text.strip().split(":")[-1]
                   for m in context.iter(DIMENSIONS + "explicitMember")}
        for axis in WHOLE_SEGMENT:
            if members.get(axis) == "OperatingSegmentsMember":
                del members[axis]
        for axis in [axis for axis, member in members.items() if OUTSIDE.match(member)]:
            del members[axis]
            members["Outside"] = "OutsideMember"
        if all(axis in REPORT_PLACES or axis == "Outside" or REPORT_PARTS.search(axis) for axis in members):
            parts[context.get("id")] = (position, end.text.strip(), members)

    tags = ITEMS["OperatingRevenue"][0] + ["RevenuesNetOfInterestExpense"] + ITEMS["OperatingRevenue"][1] + MORE_REVENUE
    facts = []  # (tag, position, last day, members, amount)
    for fact in root:
        tag = fact.tag.split("}")[-1]
        if tag in tags and fact.get("contextRef") in parts and (fact.text or "").strip():
            position, end, members = parts[fact.get("contextRef")]
            facts.append((tag, position, end, members, float(fact.text)))
    totals = [(end, amount) for _, _, end, members, amount in facts if not members and amount > 0]
    if not totals:
        return None
    last_day = max(end for end, _ in totals)
    totals = [amount for end, amount in totals if end == last_day]
    total = max(totals)

    tables = _find_tables([fact for fact in facts if fact[2] == last_day])
    # Discounts for customers can stand as a negative amount beside the kinds of revenue
    before_discounts = [(axis, {name: amount for name, amount in members.items() if amount > 0}) for axis, members in tables
                        if min(members.values()) < 0
                        and any(abs(sum(members.values()) / total - 1) < 0.005 for total in totals)]
    tables = [(axis, {name: amount for name, amount in members.items() if amount > 0}) for axis, members in tables]
    # If one segment is nearly the whole company, a table may only divide that segment
    totals += [amount for axis, members in tables if axis in SEGMENTS for amount in members.values()
               if 0.9 * total <= amount < total]
    choices = []
    for axis, members in tables:
        areas = _divide(members, totals, total, 1.1 if axis in SEGMENTS else 1.005)
        if areas:
            choices.append((_quality(areas, total), axis, areas, ""))
    for axis, members in before_discounts:
        if len(members) > 1:
            choices.append((_quality(members, sum(members.values())), axis, members,
                            "Before discounts and other payments to customers."))
    if not any(choice[0] > 0.1 for choice in choices):  # second best: tables that don't match the total
        for axis, members in tables:
            whole = sum(members.values())
            if len(members) < 2:
                continue
            if axis in SEGMENTS:
                areas = _divide(members, totals, total, 1.7)
                if areas and sum(areas.values()) > total * 1.1:
                    choices.append((_quality(areas, sum(areas.values())), axis, areas,
                                    "Including sales between the segments."))
            if 0.5 <= whole / total < 0.97:
                areas = {**members, "OtherMember": members.get("OtherMember", 0) + total - whole}
                choices.append((_quality(areas, total), axis, areas, "Other is what the report doesn't divide."))
    if not choices:
        return None
    quality, axis, areas, note = max(choices, key=lambda choice: choice[0])
    total = max(total, sum(areas.values()))
    regions = _are_regions(areas)
    products = {} if regions else _find_products(tables, areas, total)
    return {"areas": areas, "products": products, "total": total, "year": last_day[:4],
            "kind": "region" if regions else "business" if axis in SEGMENTS else "product",
            "measure": "revenue, from the annual report filed with the SEC",
            "note": note if quality > 0.1 else "The report names no business areas."}


def _find_tables(facts):
    """[(axis, {member: amount})]: every way in which the report divides the revenue, in the order of the report."""
    tables = {}  # (tag, axis, other axes) -> {member: {members of the other axes: (position, amount)}}
    for tag, position, _, members, amount in facts:
        for axis in members:
            if axis not in REPORT_PLACES and axis != "Outside":
                others = tuple(sorted((name, member) for name, member in members.items() if name != axis))
                table = tables.setdefault((tag, axis, tuple(name for name, _ in others)), {})
                table.setdefault(members[axis], {}).setdefault(others, (position, amount))
    result = []
    for (_, axis, _), table in tables.items():
        rows = []
        for member, cells in table.items():
            places = {value for others in cells for name, value in others if name in REPORT_PLACES}
            if {"US", "NonUsMember"} <= places:  # leave out single countries beside these two
                cells = {others: cell for others, cell in cells.items()
                         if any(name in REPORT_PLACES and value in ("US", "NonUsMember") for name, value in others)}
            rows.append((min(position for position, _ in cells.values()), member,
                         sum(amount for _, amount in cells.values())))
        result.append((axis, {member: amount for _, member, amount in sorted(rows) if amount}))
    return result


def _divide(members, totals, revenue, most):
    """Return the areas that together make up one of the totals, as few as possible, otherwise None.

    most = how far the sum may lie above the total, because segments can sell to each other.
    """
    def complete(areas):
        rest = revenue - sum(areas.values())
        return {**areas, "OtherMember": areas.get("OtherMember", 0) + rest} if rest > revenue * 0.005 else areas
    telling = {name: amount for name, amount in members.items() if name not in ("ProductMember", "ServiceMember")}
    for rows in ([telling] if len(telling) >= 2 else []) + [members]:
        tops = [_without_parts(list(rows.items())),
                _without_parts(list(rows.items())[::-1])]  # the sum stands below or above its parts
        for areas in tops + [rows]:
            areas = dict(areas)
            if len(areas) < 2:
                continue
            whole = sum(areas.values())
            for total in totals:
                if 0.97 <= whole / total <= most:
                    return complete(areas)
            if len(areas) > 25:
                continue
            for left_out in (1, 2):  # another table can use the same marks, for example for licence income
                for names in combinations(areas, left_out):
                    rest = whole - sum(areas[name] for name in names)
                    if len(areas) - left_out >= 2 and any(abs(rest / total - 1) < 0.0005 for total in totals):
                        return complete({name: amount for name, amount in areas.items() if name not in names})
    return None


def _without_parts(rows):
    """Leave out the parts of a sum: an amount that equals the sum of the rows directly before it."""
    unit = next(unit for unit in (1e6, 1e5, 1e3, 1) if all(amount % unit == 0 for _, amount in rows) or unit == 1)
    kept = []
    for member, amount in rows:
        total = 0
        for count, (_, part) in enumerate(reversed(kept), 1):
            total += part
            if count >= 2 and abs(total - amount) <= unit * (count + 1):  # every amount is rounded
                del kept[-count:]
                break
        kept.append((member, amount))
    return kept


def _quality(areas, total):
    """How much a division says about the business: many clear parts are better than one large or vague one."""
    if _are_regions(areas):
        return 0
    largest = sorted((amount for name, amount in areas.items() if not SAYS_NOTHING.match(_readable(name))),
                     reverse=True)[:MOST_PARTS]
    clear = sum(largest)
    if not clear:
        return 0.1
    parts = math.exp(-sum(amount / clear * math.log(amount / clear) for amount in largest))
    return parts * min(1, clear / total) ** 2


def _are_regions(areas):
    return sum(bool(REGION.search(_readable(name))) for name in areas) * 2 >= len(areas)


def _find_products(tables, areas, total):
    """The single products, if they aren't shown as areas already."""
    products = {}
    for axis, members in tables:
        if axis in SEGMENTS or "Product" not in axis or len(members) < 5:
            continue
        rows = list(members.items())
        sums = {name for order in (rows, rows[::-1]) for name in _part_sums(order)}
        for name, amount in rows:
            if (name not in areas and name not in sums and amount < total / 2
                    and not SAYS_NOTHING.match(_readable(name)) and not REGION.search(_readable(name))):
                products[name] = max(amount, products.get(name, 0))
    largest = sorted(products.items(), key=lambda entry: -entry[1])[:MOST_PRODUCTS]
    return {name: amount for name, amount in largest if amount >= total * 0.002}


def _part_sums(rows):
    """The rows that are the sum of the rows before them."""
    found = set()
    for end in range(2, len(rows)):
        if len(_without_parts(rows[:end + 1])) <= len(_without_parts(rows[:end])) - 1:
            found.add(rows[end][0])
    return found


def _read_names(body):
    """The names of the areas and products as the company writes them: {"MounjaroMember": "Mounjaro"}"""
    names = {}
    try:
        root = ElementTree.fromstring(body or b"")
    except ElementTree.ParseError:
        return names
    for link in root.iter(LINK + "labelLink"):
        members = {loc.get(XLINK + "label"): loc.get(XLINK + "href", "").split("_")[-1] for loc in link.iter(LINK + "loc")}
        labels = {label.get(XLINK + "label"): label.text for label in link.iter(LINK + "label")
                  if (label.get(XLINK + "role") or "").endswith("/label") and label.text}
        for arc in link.iter(LINK + "labelArc"):
            member, text = members.get(arc.get(XLINK + "from")), labels.get(arc.get(XLINK + "to"))
            if member and text:
                text = " ".join(re.sub(r"\s*\[(Member|Domain)\]\s*$", "", text).split())
                names[member] = text.capitalize() if text.isupper() and len(text) > 5 else text
    return names


def _readable(member):
    """CommercialHVACSegmentMember becomes Commercial HVAC."""
    name = re.sub(r"(?:Reportable|Operating)?(?:Segments?)?(?:Member)?$", "", member) or member
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).split()
    small = {"And", "Of", "The", "For", "In"}
    words = {"Product": ["Products"], "Service": ["Services"]}.get(" ".join(words), words)
    return " ".join(word.lower() if (i and word in small) else word for i, word in enumerate(words))


def _choices(symbol, name, currency):
    """Return {item: {date: [value, other possible value, ...]}} and the company's number at the SEC."""
    number = _find_number(symbol, name)
    if not number:
        return {}, None
    facts = _get_report(FACTS_URL % number)
    facts = facts.get("facts", {}) if facts else {}
    result = {}
    for item, (us_names, ifrs_names, sign) in ITEMS.items():
        for system, names in (("us-gaap", us_names), ("ifrs-full", ifrs_names)):
            for tag in names:
                entries = facts.get(system, {}).get(tag, {}).get("units", {}).get(currency, [])
                for day, value in _yearly(entries).items():
                    values = result.setdefault(item, {}).setdefault(day, [])
                    if sign * value not in values:
                        values.append(sign * value)
    earned, spent = result.pop("from operations", {}), result.pop("investments", {})
    result["FreeCashFlow"] = {day: [earned[day][0] - value for value in spent[day]] for day in earned if day in spent}
    return result, number


def _yearly(entries):
    """Keep whole years and balances from annual reports. A later report corrects an earlier one."""
    found = {}
    for entry in sorted(entries, key=lambda e: e.get("filed", "")):
        if not str(entry.get("form", "")).startswith(("10-K", "20-F", "40-F")):
            continue
        if entry.get("start") and not 340 <= (_report_date(entry["end"]) - _report_date(entry["start"])).days <= 385:
            continue
        found[entry["end"]] = entry["val"]
    return found


def _find_number(symbol, name):
    companies = _get_report(COMPANIES_URL).values()
    if "." not in symbol:
        return next((c["cik_str"] for c in companies if c["ticker"] == symbol), None)
    wanted = Yahoo_Finance.key_words(name)
    numbers = {c["cik_str"] for c in companies if Yahoo_Finance.key_words(c["title"]) == wanted}
    return numbers.pop() if len(numbers) == 1 else None  # unclear: rather none than the wrong company


def _get_report(url):
    """Load JSON from the SEC and remember it. None if the SEC has no accounts for the company."""
    if url not in _reports_cache:
        body = _load_report(url)
        try:
            _reports_cache[url] = json.loads(body) if body else None
        except ValueError:
            raise ReportError("The SEC couldn't be reached.")
    return _reports_cache[url]


def _load_report(url):
    """Load a file from the SEC. None if it doesn't exist."""
    contact = Shared.SEC_CONTACT.strip()
    if not contact:
        raise ReportError("no contact")
    request = Request(url, headers={"User-Agent": "Opulesco " + contact, "Accept-Encoding": "gzip"})
    with _reports_lock:  # one at a time, as the SEC asks programs to be gentle
        try:
            with urlopen(request, timeout=REPORT_TIMEOUT_SECONDS) as response:
                body = response.read()
            return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
        except HTTPError as error:
            if error.code != 404:
                raise ReportError("The SEC answered with error %d." % error.code)
            return None
        except (OSError, EOFError):
            raise ReportError("The SEC couldn't be reached.")


def _report_date(text):
    return date.fromisoformat(text)


# ========== Interpretation and questions, by the AI =============================================================
# Lets the AI on this computer put a comparison of key figures into words.
#
# interpret(companies)                              the overall interpretation
# answer_question(question, companies, background, history)  answers a question about it
#
# companies = [{"symbol": ..., "name": ..., "industry": ...}, ...]
#
# A small AI is good with words but poor with numbers. So this file prepares the
# facts first: every value, who is highest and lowest, and the trend. Afterwards
# it checks the answer and leaves out sentences with numbers that aren't in the facts.

MAX_COMPANIES = 6

# key, name, unit, and which direction is usually better ("" = depends)
FIGURES = [
    ("pe", "P/E ratio", "x", "lower is cheaper"),
    ("ev_ebit", "EV/EBIT", "x", "lower is cheaper"),
    ("fcf_yield", "Free cash flow yield", "%", "higher is cheaper"),
    ("pb", "Price-to-book", "x", "lower is cheaper"),
    ("ptbv", "Price-to-tangible-book", "x", "lower is cheaper"),
    ("margin", "Operating margin", "%", "higher is better"),
    ("roic", "Return on invested capital", "%", "higher is better"),
    ("roe", "Return on equity", "%", "higher is better, but debt pushes it up"),
    ("revenue_growth", "Revenue growth per year", "%", "higher is better"),
    ("eps_growth", "Growth of profit per share per year", "%", "higher is better"),
    ("net_debt_ebitda", "Net debt / EBITDA", "x", "lower is safer, below 0 means net cash"),
    ("interest_cover", "Interest coverage", "x", "higher is safer"),
    ("debt_equity", "Debt-to-equity", "x", "lower is safer"),
    ("equity_ratio", "Equity ratio", "%", "higher is safer, but banks and insurers are always low"),
    ("dividend_yield", "Dividend yield", "%", "very high can be a warning"),
    ("payout", "Payout ratio", "%", "above 100% can't last"),
    ("total_yield", "Dividends plus buybacks as a share of the price", "%", "higher means more is returned"),
    ("shares", "Change in number of shares per year", "%", "below 0 means buybacks"),
]
TRENDS = ("margin", "roic", "roe", "pe")

INTERPRET_INSTRUCTIONS = """You explain a comparison of company key figures to a private investor in plain English.
Use only the facts given. Every number you write must be copied from the facts.
Rules:
- "overview": three to five sentences. Say what differs most between the companies, and what
  the price seems to reflect. Connect the figures, for example a high P/E with high returns and growth.
- "companies": for each company one sentence on its main strength and one on its main weakness.
  Use the company names exactly as given. A weakness can be a high price.
- "check_next": two or three short questions the figures can't answer and that are worth looking into.
- If the companies are in different industries, say that this limits the comparison.
- Take the notes seriously. "loss", "not used" and "no data" are not good or bad scores.
- The past doesn't predict the future. Never advise to buy, sell or hold, and make no forecasts.
Reply in JSON."""

INTERPRET_FORMAT = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "companies": {
            "type": "array",
            "maxItems": MAX_COMPANIES,
            "items": {
                "type": "object",
                "properties": {key: {"type": "string"} for key in ("name", "strength", "weakness")},
                "required": ["name", "strength", "weakness"],
            },
        },
        "check_next": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    },
    "required": ["overview", "companies", "check_next"],
}

QUESTION_INSTRUCTIONS = """You are a patient teacher who helps a private investor understand company key figures.
Answer the question directly, in plain English and short sentences, in 80 to 200 words.
Rules:
- If the reader is confused by a figure, start with the idea in one sentence. Then give a simple
  everyday example with small round numbers, clearly introduced with "Imagine". Then apply it to the
  companies, using only their numbers from the facts.
- Don't just repeat the background text; explain it differently.
- Numbers about the companies must be copied from the facts. Never calculate or guess new ones.
- If the facts can't answer the question, say so, and say where to look, such as the annual report.
- Never advise to buy, sell or hold, and make no forecasts.
- Separate paragraphs with a line break. No headings, lists or tables.
Reply in JSON."""

QUESTION_FORMAT = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}

ADVICE = re.compile(r"\b(buy|sell|hold on to|recommend\w*|should invest|good investment|bad investment)\b", re.I)


class InterpretationError(Exception):
    """A problem in words that can be shown to the user."""


def interpret(companies):
    """Return the AI's checked interpretation."""
    facts, names = _interpret_facts(companies[:MAX_COMPANIES])
    answer = Shared.ask_ai(INTERPRET_INSTRUCTIONS, facts, INTERPRET_FORMAT, max_words=600)
    removed = []

    def checked(text):
        return keep_correct(text, facts, removed)

    result = {"overview": checked(answer.get("overview")), "companies": [], "check_next": []}
    for entry in answer.get("companies") or []:
        name = next((n for n in names if n.lower() == str(entry.get("name", "")).strip().lower()), None)
        strength, weakness = checked(entry.get("strength")), checked(entry.get("weakness"))
        if name and (strength or weakness) and name not in [c["name"] for c in result["companies"]]:
            result["companies"].append({"name": name, "strength": strength, "weakness": weakness})
    result["check_next"] = [text for text in map(checked, answer.get("check_next") or []) if text]
    result["removed"] = len(removed)
    if not result["overview"] and not result["companies"]:
        raise InterpretationError("The AI's answer didn't match the figures, so it isn't shown. Try again.")
    return result


def keep_correct(text, facts, removed):
    """Leave out sentences with buying advice or numbers that aren't in the facts; collect them in removed."""
    allowed, good = _numbers(facts), []
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip()):
        wrong = any(not _is_known(number, allowed) for number in _numbers(sentence))
        if sentence and (wrong or ADVICE.search(sentence)):
            removed.append(sentence)
        elif sentence:
            good.append(sentence)
    return " ".join(good)


def answer_question(question, companies, background="", history=()):
    """Answer a question about the comparison or about a key figure.

    background   the explanations and calculations of the figures asked about
    history      earlier questions and answers: [{"question": ..., "answer": ...}, ...]
    """
    question = str(question).strip()[:500]
    if not question:
        raise InterpretationError("Type a question first.")
    facts, names = _interpret_facts(companies[:MAX_COMPANIES])
    text = "FACTS\n" + facts
    if background:
        text += "\n\nBACKGROUND\n" + str(background)[:6000]
    for earlier in list(history)[-2:]:
        text += "\n\nEARLIER QUESTION: %s\nYOUR ANSWER: %s" % (
            str(earlier.get("question", ""))[:300], str(earlier.get("answer", ""))[:900])
    allowed = _numbers(text)
    reply = Shared.ask_ai(QUESTION_INSTRUCTIONS, text + "\n\nQUESTION: " + question, QUESTION_FORMAT, max_words=600)

    # Invented numbers are fine in an example, but not in a sentence about one of the companies
    short_names = [name.split()[0].lower() for name in names]
    paragraphs, removed = [], 0
    for paragraph in str(reply.get("answer") or "").splitlines():
        good = []
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph.strip()):
            about_company = any(re.search(r"\b%s\b" % re.escape(name), sentence.lower()) for name in short_names)
            wrong = about_company and any(not _is_known(number, allowed) for number in _numbers(sentence))
            if wrong or ADVICE.search(sentence):
                removed += 1
            elif sentence:
                good.append(sentence)
        if good:
            paragraphs.append(" ".join(good))
    if not paragraphs:
        raise InterpretationError("The AI gave no usable answer. Try asking in other words.")
    return {"answer": "\n".join(paragraphs), "removed": removed}


def _interpret_facts(companies):
    """Write all figures as text, one line per figure, with the highest and lowest named."""
    found = []
    for company in companies:
        try:
            data = get_fundamentals(
                company["symbol"], company.get("industry", ""), company["name"])
        except Yahoo_Finance.YahooError:
            continue
        found.append((company["name"], company.get("industry", ""), data))
    if not found:
        raise InterpretationError("There are no company accounts to interpret.")

    lines = ["Companies:"]
    for name, industry, data in found:
        lines.append("- %s (industry: %s)" % (name, industry or "unknown"))
        lines += ["  Note: " + note for note in data["notes"]]

    lines.append("\nKey figures, last twelve months at today's share price:")
    for key, title, unit, meaning in FIGURES:
        values = [(name, data["now"].get(key)) for name, _, data in found]
        numbers = [value for _, value in values if isinstance(value, float)]
        parts = []
        for name, value in values:
            text = as_text(value, unit)
            if len(numbers) > 1 and isinstance(value, float):
                text += " (highest)" if value == max(numbers) else " (lowest)" if value == min(numbers) else ""
            parts.append(name + " " + text)
        if numbers:
            lines.append("- %s [%s]: %s" % (title, meaning, "; ".join(parts)))

    for name, _, data in found:
        reported = data.get("insurance") or {}
        solvency, combined = reported.get("solvency"), reported.get("combined")
        if solvency:
            lines.append("- %s, solvency ratio (%s) [above 100%% is required, higher is safer]: %s%% on %s" % (
                name, solvency["rule"], format(solvency["value"], "g"), solvency["date"]))
        if combined:
            lines.append("- %s, combined ratio %s [below 100%% is a profit, lower is better]: %s%%, %s" % (
                name, "(%s)" % combined["business"] if combined["business"] else "",
                format(combined["value"], "g"), combined["period"]))

    lines.append("\nTrend, end of financial year:")
    for key, title, unit, _ in FIGURES:
        for name, _, data in found if key in TRENDS else []:
            years = [(y["date"][:4], y[key]) for y in data["years"] if isinstance(y.get(key), float)]
            if len(years) > 1:
                lines.append("- %s, %s: %s in %s, %s in %s" % (
                    name, title, as_text(years[0][1], unit), years[0][0], as_text(years[-1][1], unit), years[-1][0]))
    return "\n".join(lines), [name for name, _, _ in found]


def as_text(value, unit):
    if not isinstance(value, float):
        return value or "no data"
    return "%.1f%%" % (value * 100) if unit == "%" else "%.1f" % value


def _numbers(text):
    """All numbers in a text as (number, unit), with unit "%", "money" or "".

    Signs are left out: 'fell 2.2%' and '-2.2%' mean the same.
    """
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 1,000 -> 1000
    found = re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(%|percent\b|(?:m|b|tr)illion\b)?", text, re.I)
    return [(float(number), "%" if unit.lower() in ("%", "percent") else "money" if unit else "")
            for number, unit in found]


def _is_known(number, allowed):
    """Accept exact and rounded numbers from the facts, and small counts such as '2 companies'."""
    value, unit = number
    if unit == "" and value.is_integer() and (value <= 6 or value == 100):
        return True
    return any(
        unit == known_unit and (abs(value - known) < 0.051 or (value.is_integer() and abs(value - known) <= 0.5))
        for known, known_unit in allowed)
