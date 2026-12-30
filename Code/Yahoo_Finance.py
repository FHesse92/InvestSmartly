"""All calls to Yahoo Finance. No other file contacts Yahoo.

get_price_history(symbol)   daily share prices, e.g. "ALV.DE"
get_financials(symbol)      numbers from annual and quarterly reports
get_euro_rate(currency)     daily exchange rate, e.g. "USD" = dollars per euro
search_companies(text)      companies matching a name
find_company(name, ticker)  the main listing of one company, or None
get_company(symbol)         name, exchange and industry of one share
get_latest_prices(symbols)  latest price of many shares at once
get_share_count(symbol)     number of shares of a company

Yahoo's data feed is unofficial and can change. If it does, only this file
needs fixing.
"""
import json
import re
import time
import unicodedata
from pathlib import Path
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

BASE_URL = "https://query1.finance.yahoo.com"
TIMEOUT_SECONDS = 25
CACHE_SECONDS = 30 * 60  # answers are reused for this long
SECONDS_PER_DAY = 86400
PRICES_AT_ONCE = 20  # Yahoo refuses more

# Some exchanges quote in hundredths of a currency, e.g. London in pence
SMALL_UNITS = {"GBp": "GBP", "ZAc": "ZAR", "ILA": "ILS"}

# The same share often trades in many places. Main exchanges come first in search
# results; these come later, because their price history is often short.
EXCHANGE_RANK = {"VIE": 1}
EXCHANGE_RANK.update(dict.fromkeys(
    ["FRA", "MUN", "STU", "DUS", "BER", "HAM", "HAN", "TLO", "SAO", "MEX", "BUE", "IOB", "CXE"], 2))
EXCHANGE_RANK.update(dict.fromkeys(["PNK", "OQB", "OQX", "NEO"], 3))

# Words that say nothing about which company is meant
FILLER_WORDS = set("""the and of co company corp corporation inc incorporated ltd limited plc
    ag se sa spa nv ab asa oyj kgaa gmbh aktiengesellschaft group holding holdings""".split())

# Items of the accounts. Flows add up over a period, balances are counted on one day.
FLOWS = (
    "OperatingRevenue", "OperatingIncome", "EBIT", "ReconciledDepreciation", "InterestExpense", "PretaxIncome",
    "NetIncomeCommonStockholders", "FreeCashFlow", "CashDividendsPaid",
    "RepurchaseOfCapitalStock", "TaxRateForCalcs")
BALANCES = (
    "TotalDebt", "CashAndCashEquivalents", "StockholdersEquity", "InvestedCapital", "OrdinarySharesNumber",
    "TotalAssets", "TangibleBookValue")

_cache = {}

KNOWN_FILE = Path(__file__).with_name("Known_Companies.json")
COMPANY_SECONDS = 90 * SECONDS_PER_DAY
SHARES_SECONDS = 14 * SECONDS_PER_DAY
_known = {}  # "company ALV.DE" or "shares ALV.DE" -> {"time": ..., "value": ...}
_new_entries = []


class YahooError(Exception):
    """A problem with Yahoo, in words that can be shown to the user."""


def get_price_history(symbol):
    """Return all daily prices of a share.

    currency   e.g. "EUR"
    days       dates, as days since 1 January 1970
    close      closing prices
    adjusted   closing prices with dividends reinvested
    """
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise YahooError("not a valid symbol")

    # The end time is rounded so that repeated calls can use the cache
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/v8/finance/chart/" + quote(symbol), period1=0, period2=end, interval="1d")
    result = ((answer.get("chart") or {}).get("result") or [None])[0]
    if not result or not result.get("timestamp"):
        raise YahooError("Yahoo has no price history for this symbol")

    info, prices = result["meta"], result["indicators"]
    close = prices["quote"][0].get("close") or []
    adjusted = (prices.get("adjclose") or [{}])[0].get("adjclose") or close

    currency = info.get("currency")
    divide_by = 100 if currency in SMALL_UNITS else 1
    time_zone = info.get("gmtoffset") or 0

    by_day = {}
    for timestamp, price, adjusted_price in zip(result["timestamp"], close, adjusted):
        if price and price > 0:  # Yahoo leaves gaps on some days
            if not adjusted_price or adjusted_price <= 0:
                adjusted_price = price
            day = (timestamp + time_zone) // SECONDS_PER_DAY
            by_day[day] = (round(price / divide_by, 6), round(adjusted_price / divide_by, 6))
    if not by_day:
        raise YahooError("Yahoo has no price history for this symbol")

    days = sorted(by_day)
    return {
        "currency": SMALL_UNITS.get(currency, currency),
        "days": days,
        "close": [by_day[day][0] for day in days],
        "adjusted": [by_day[day][1] for day in days],
    }


def get_financials(symbol):
    """Return reported numbers as {"annual": {item: {date: value}}, "quarterly": ..., "trailing": ...}.

    "trailing" is the sum of the last twelve months. Yahoo has about four years.
    """
    if not re.fullmatch(r"[A-Za-z0-9.&-]{1,20}", symbol):
        raise YahooError("not a valid symbol")
    names = ["annual" + item for item in FLOWS + BALANCES]
    names += ["quarterly" + item for item in BALANCES] + ["trailing" + item for item in FLOWS]
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/ws/fundamentals-timeseries/v1/finance/timeseries/" + quote(symbol),
                   symbol=symbol, type=",".join(names), period1=0, period2=end)

    entries = []
    for series in (answer.get("timeseries") or {}).get("result") or []:
        name = (series.get("meta") or {}).get("type", [""])[0]
        kind = next((k for k in ("annual", "quarterly", "trailing") if name.startswith(k)), None)
        for entry in series.get(name) or []:
            value = ((entry or {}).get("reportedValue") or {}).get("raw")
            if kind and isinstance(value, (int, float)):
                entries.append((entry["asOfDate"], entry.get("currencyCode"), kind, name[len(kind):], value))
    if not entries:
        raise YahooError("Yahoo has no company accounts for this symbol")

    currency = max(entries, key=lambda entry: entry[0])[1]
    result = {"currency": currency, "annual": {}, "quarterly": {}, "trailing": {}}
    for day, entry_currency, kind, item, value in entries:
        if entry_currency == currency:  # a company can change its reporting currency
            result[kind].setdefault(item, {})[day] = value
    return result


def get_euro_rate(currency):
    """Return how much of a currency one euro bought, day by day."""
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise YahooError("not a valid currency")
    return get_price_history("EUR" + currency + "=X")


def search_companies(text):
    """Return listed companies matching the text, main exchanges first."""
    answer = _call("/v1/finance/search", q=text[:60], quotesCount=15, newsCount=0, listsCount=0)
    matches = [
        match for match in answer.get("quotes") or []
        if match.get("quoteType") == "EQUITY" and match.get("symbol")
    ]
    matches.sort(key=lambda match: EXCHANGE_RANK.get(match.get("exchange"), 0))
    return [
        {
            "symbol": match["symbol"],
            "name": match.get("longname") or match.get("shortname") or match["symbol"],
            "exchange": match.get("exchDisp") or "",
            "industry": match.get("industry") or "",
            "main_exchange": match.get("exchange") not in EXCHANGE_RANK,
        }
        for match in matches
    ]


def get_company(symbol):
    """Return name, exchange and industry of a share, or None if Yahoo doesn't know the symbol."""
    return _remembered("company " + symbol, COMPANY_SECONDS, lambda: next(
        (match for match in search_companies(symbol) if match["symbol"] == symbol), None))


def get_share_count(symbol):
    """Return the latest number of shares and the currency of the accounts, or None."""
    def ask():
        end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
        answer = _call("/ws/fundamentals-timeseries/v1/finance/timeseries/" + quote(symbol), symbol=symbol,
                       type="quarterlyOrdinarySharesNumber,annualOrdinarySharesNumber",
                       period1=end - 3 * 365 * SECONDS_PER_DAY, period2=end)
        counts = []
        for series in (answer.get("timeseries") or {}).get("result") or []:
            name = (series.get("meta") or {}).get("type", [""])[0]
            for entry in series.get(name) or []:
                value = ((entry or {}).get("reportedValue") or {}).get("raw")
                if value:
                    counts.append((entry["asOfDate"], value, entry.get("currencyCode")))
        return max(counts)[1:] if counts else None
    return _remembered("shares " + symbol, SHARES_SECONDS, ask)


def get_latest_prices(symbols):
    """Return {symbol: (price, currency)}. Symbols that Yahoo doesn't answer for are missing."""
    prices = {}
    for start in range(0, len(symbols), PRICES_AT_ONCE):
        try:
            answer = _call("/v7/finance/spark", symbols=",".join(symbols[start:start + PRICES_AT_ONCE]),
                           range="1d", interval="1d")
        except YahooError:
            continue
        for result in (answer.get("spark") or {}).get("result") or []:
            info = ((result.get("response") or [{}])[0] or {}).get("meta") or {}
            price, currency = info.get("regularMarketPrice"), info.get("currency")
            if price and currency:
                small = currency in SMALL_UNITS
                prices[result["symbol"]] = (price / 100 if small else price, SMALL_UNITS.get(currency, currency))
    return prices


def _remembered(key, seconds, ask):
    """Answers that hardly ever change are kept in Known_Companies.json."""
    if not _known:
        _load_known_companies()
    entry = _known.get(key)
    if not entry or time.time() - entry["time"] > seconds:
        entry = _known[key] = {"time": time.time(), "value": ask()}
        _new_entries.append(key)
    return entry["value"]


def _load_known_companies():
    try:
        with open(KNOWN_FILE, encoding="utf-8") as file:
            _known.update({key: entry for key, entry in json.load(file).items() if entry["time"] and entry["value"]})
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        pass  # the file is only a memory: without it, Yahoo is asked again


def save_known_companies():
    if not _new_entries:
        return
    _new_entries.clear()
    try:
        with open(KNOWN_FILE, "w", encoding="utf-8") as file:
            json.dump({key: entry for key, entry in list(_known.items()) if entry["value"]},
                      file, ensure_ascii=False)
    except OSError:
        pass


def find_company(name, ticker=""):
    """Return the main listing of a company, or None if it isn't listed.

    The name decides. The ticker only helps when the name leads to a minor
    exchange or to nothing, and is checked against the name.
    """
    words = key_words(name)
    try:
        by_name = [m for m in search_companies(name) if _same_company(words, m)]
        if not by_name and words:
            by_name = [m for m in search_companies(" ".join(words[:2])) if _same_company(words, m)]
        if by_name and by_name[0]["main_exchange"]:
            return by_name[0]

        root = ticker.split(".")[0].upper()
        if len(root) >= 2:
            for match in search_companies(ticker):
                known = any(len(root) >= 3 and root in m["symbol"] for m in by_name)
                if match["symbol"].split(".")[0] == root and (known or _same_company(words, match)):
                    return match
        return by_name[0] if by_name else None
    except YahooError:
        return None


def key_words(name):
    """Split a name into lower-case words without accents and legal forms."""
    plain = unicodedata.normalize("NFKD", name).encode("ascii", "ignore").decode().lower()
    words = re.findall(r"[a-z0-9]+", plain.replace(".", "").replace("'", ""))
    return [word for word in words if word not in FILLER_WORDS] or words


def _same_company(words, match):
    """Check that most words of a name appear in the company Yahoo found."""
    if not words:
        return False
    if len(words) == 1 and match["symbol"].split(".")[0].lower() == words[0]:
        return True  # short names such as BMW
    found = key_words(match["name"])
    return words[0] in found and sum(word in found for word in words) / len(words) > 0.6


def _call(path, **parameters):
    """Ask Yahoo once, retry once on a passing fault, and remember the answer."""
    url = BASE_URL + path + "?" + urlencode(parameters)
    saved = _cache.get(url)
    if saved and time.time() - saved[0] < CACHE_SECONDS:
        return saved[1]

    request = Request(url, headers={"User-Agent": "Mozilla/5.0"})
    for last_try in (False, True):
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                answer = json.load(response)
            break
        except HTTPError as error:
            if error.code == 404:
                raise YahooError("Yahoo has no data for this symbol")
            if error.code == 429:
                raise YahooError("Yahoo is limiting requests; wait a few minutes and reload")
            if error.code < 500 or last_try:
                raise YahooError("Yahoo answered with error %d" % error.code)
        except (OSError, ValueError) as error:
            if last_try:
                reason = getattr(error, "reason", error)
                raise YahooError("could not reach Yahoo Finance (%s)" % reason)
        time.sleep(1)

    _cache[url] = (time.time(), answer)
    return answer
