"""Company accounts from the SEC, the US regulator. They come straight from the companies' filings.

The SEC has all companies listed in the USA, including many from other countries, such as HSBC or
Shell. Other companies are missing. It wants to know who is calling, so this only works if the
Windows environment variable SEC_CONTACT holds your email address. It is sent only to sec.gov.

get_annual(symbol, name, currency)   {item: {date: value}} with the same names as in Yahoo_Finance
cross_check(symbol, name)            compares Yahoo's numbers with the filings
"""
import gzip
import json
import threading
from datetime import date
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import News_Search
import Yahoo_Finance

TIMEOUT_SECONDS = 20
COMPANIES_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json"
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
SAME, CLOSE = 0.01, 0.05  # allowed differences

_cache = {}
_lock = threading.Lock()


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
            same_day = next((d for d in official if abs((_date(d) - _date(day)).days) <= 7), None)
            if not same_day:
                continue
            # A filing can name several kinds of revenue or profit. The one Yahoo chose counts.
            value = min(official[same_day], key=lambda v: abs(v - yahoo[day]))
            gap = abs(value - yahoo[day]) / max(abs(value), abs(yahoo[day]), 1)
            rows.append({"title": title, "date": day, "yahoo": yahoo[day], "official": value, "gap": gap,
                         "result": "same" if gap <= SAME else "close" if gap <= CLOSE else "different"})
    return {"state": "checked" if rows else "missing", "rows": rows, "currency": accounts["currency"],
            "url": PAGE_URL % (number, "10-K" if "." not in symbol else "20-F") if number else ""}


def _choices(symbol, name, currency):
    """Return {item: {date: [value, other possible value, ...]}} and the company's number at the SEC."""
    number = _find_number(symbol, name)
    if not number:
        return {}, None
    facts = _get(FACTS_URL % number)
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
        if entry.get("start") and not 340 <= (_date(entry["end"]) - _date(entry["start"])).days <= 385:
            continue
        found[entry["end"]] = entry["val"]
    return found


def _find_number(symbol, name):
    companies = _get(COMPANIES_URL).values()
    if "." not in symbol:
        return next((c["cik_str"] for c in companies if c["ticker"] == symbol), None)
    wanted = Yahoo_Finance.key_words(name)
    numbers = {c["cik_str"] for c in companies if Yahoo_Finance.key_words(c["title"]) == wanted}
    return numbers.pop() if len(numbers) == 1 else None  # unclear: rather none than the wrong company


def _get(url):
    """Load JSON from the SEC. None if the SEC has no accounts for the company."""
    contact = News_Search.SEC_CONTACT.strip()
    if not contact:
        raise ReportError("no contact")
    with _lock:  # one at a time, as the SEC asks programs to be gentle
        if url in _cache:
            return _cache[url]
        request = Request(url, headers={"User-Agent": "InvestSmartly " + contact, "Accept-Encoding": "gzip"})
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read()
            _cache[url] = json.loads(gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body)
        except HTTPError as error:
            if error.code != 404:
                raise ReportError("The SEC answered with error %d." % error.code)
            _cache[url] = None
        except (OSError, ValueError, EOFError):
            raise ReportError("The SEC couldn't be reached.")
        return _cache[url]


def _date(text):
    return date.fromisoformat(text)
