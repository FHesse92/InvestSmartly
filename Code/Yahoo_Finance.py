"""All calls to Yahoo Finance. No other file contacts Yahoo.

get_price_history(symbol)   daily share prices, e.g. "ALV.DE"
get_financials(symbol)      numbers from annual and quarterly reports
get_series(symbol, ...)     days and prices, with dividends or in euros if wanted
get_euro_rate(currency)     daily exchange rate, e.g. "USD" = dollars per euro
search_companies(text)      companies matching a name or an ISIN, with funds=True also ETFs and funds
find_company(name, ticker)  the main listing of one company, or None
with_name(name, matches)    only those companies whose name fits
get_profile(symbol, name)   sector of a share and the other exchanges where it trades
get_monthly(symbol)         the last price of each month
get_splits(symbol)          only the share splits and spin-offs of a share
forget()                    asks Yahoo for everything again, instead of reusing answers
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
from bisect import bisect_right
from urllib.error import HTTPError
from urllib.parse import quote, urlencode
from urllib.request import Request, urlopen

import Shared

BASE_URL = "https://query1.finance.yahoo.com"
TIMEOUT_SECONDS = 25
CACHE_SECONDS = 30 * 60  # answers are reused for this long
SECONDS_PER_DAY = 86400
PRICES_AT_ONCE = 20  # Yahoo refuses more

# Some exchanges quote in hundredths of a currency, e.g. London in pence
# Yahoo gives no currency for these
MISSING_CURRENCY = {"^STOXX50E": "EUR"}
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

COMPANY_SECONDS = 90 * SECONDS_PER_DAY
SHARES_SECONDS = 14 * SECONDS_PER_DAY
_new_entries = []  # since the memory was saved the last time


class YahooError(Exception):
    """A problem with Yahoo, in words that can be shown to the user."""


def get_price_history(symbol):
    """Return all daily prices of a share.

    currency   e.g. "EUR"
    days       dates, as days since 1 January 1970
    close      closing prices
    adjusted   closing prices with dividends reinvested
    dividends  [day, amount per share], the day from which buyers no longer get the dividend;
               amounts from before a share split are converted to today's shares
    splits     [day, new shares, old shares], for example [day, 11, 10] for one free share for every ten.
               Odd ratios such as 1128:1000 are spin-offs, see Portfolio.js. All prices are already
               converted to today's shares
    """
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise YahooError("not a valid symbol")

    # The end time is rounded so that repeated calls can use the cache
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/v8/finance/chart/" + quote(symbol), period1=0, period2=end, interval="1d", events="div,split")
    result = ((answer.get("chart") or {}).get("result") or [None])[0]
    if not result or not result.get("timestamp"):
        raise YahooError("Yahoo has no price history for this symbol")

    info, prices = result["meta"], result["indicators"]
    close = prices["quote"][0].get("close") or []
    adjusted = (prices.get("adjclose") or [{}])[0].get("adjclose") or close

    currency = info.get("currency") or MISSING_CURRENCY.get(symbol)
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

    dividends = []
    for entry in ((result.get("events") or {}).get("dividends") or {}).values():
        if entry.get("amount") and entry.get("date"):
            day = (entry["date"] + time_zone) // SECONDS_PER_DAY
            dividends.append([day, round(entry["amount"] / divide_by, 6)])

    days = sorted(by_day)
    return {
        "currency": SMALL_UNITS.get(currency, currency),
        "days": days,
        "close": [by_day[day][0] for day in days],
        "adjusted": [by_day[day][1] for day in days],
        "dividends": sorted(dividends),
        "splits": _splits(result),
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


def get_series(symbol, dividends=False, euro=False):
    """The days and prices of a share, as the browser shows them: with dividends reinvested, in euros, or both."""
    history = get_price_history(symbol)
    days, prices = history["days"], history["adjusted" if dividends else "close"]
    if not euro or history["currency"] == "EUR":
        return days, prices
    rate = get_euro_rate(history["currency"])
    found = [(day, price, bisect_right(rate["days"], day) - 1) for day, price in zip(days, prices)]
    found = [(day, price / rate["close"][i]) for day, price, i in found if i >= 0]
    return [day for day, _ in found], [price for _, price in found]


def get_euro_rate(currency):
    """Return how much of a currency one euro bought, day by day."""
    if not re.fullmatch(r"[A-Z]{3}", currency):
        raise YahooError("not a valid currency")
    symbol = "EUR" + currency + "=X"
    history = get_price_history(symbol)

    # For currencies, both the open and the close that Yahoo gives for a day are from the start of that day
    # in London. The rate at the end of a day is therefore the next day's open.
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/v8/finance/chart/" + quote(symbol), period1=0, period2=end, interval="1d", events="div,split")  # from the cache
    result = answer["chart"]["result"][0]
    prices = result["indicators"]["quote"][0]
    bars = {}
    for timestamp, start, close in zip(result["timestamp"], prices.get("open") or [], prices["close"]):
        if start and close:
            day = (timestamp + 2 * 3600) // SECONDS_PER_DAY  # in summer, London's day starts at 23:00 of the day before
            bars[day] = (start, close)
    if not bars:
        return history
    days = sorted(bars)
    rates = [bars[following][0] for following in days[1:]] + [bars[days[-1]][1]]  # the last one is the latest rate
    rates = [round(rate, 6) for rate in rates]
    return {"currency": history["currency"], "days": days, "close": rates, "adjusted": rates}


def search_companies(text, funds=False):
    """Return listed companies matching the text, main exchanges first."""
    kinds = ("EQUITY", "ETF", "MUTUALFUND") if funds else ("EQUITY",)
    answer = _call("/v1/finance/search", q=text[:60], quotesCount=15, newsCount=0, listsCount=0)
    matches = [
        match for match in answer.get("quotes") or []
        if match.get("quoteType") in kinds and match.get("symbol")
    ]
    matches.sort(key=lambda match: EXCHANGE_RANK.get(match.get("exchange"), 0))
    return [
        {
            "symbol": match["symbol"],
            "name": match.get("longname") or match.get("shortname") or match["symbol"],
            "exchange": match.get("exchDisp") or "",
            "industry": match.get("industry") or "",
            "sector": match.get("sector") or "",
            "main_exchange": match.get("exchange") not in EXCHANGE_RANK,
            **({"kind": "Share" if match["quoteType"] == "EQUITY" else "ETF" if match["quoteType"] == "ETF" else "Fund"}
               if funds else {}),
        }
        for match in matches
    ]


def get_company(symbol):
    """Return name, exchange and industry of a share, or None if Yahoo doesn't know the symbol."""
    return _remembered("company " + symbol, COMPANY_SECONDS, lambda: next(
        (match for match in search_companies(symbol) if match["symbol"] == symbol), None))


def get_profile(symbol, name):
    """Return {"sector", "listings", "american"} of a share.

    listings are the symbols of the same company at main exchanges, the most traded one first. Yahoo doesn't
    know the sector for every listing, so it is taken from another one if necessary. american is the symbol in the
    USA, even if it is hardly traded there. Portfolio.py compares its prices.
    """
    def ask():
        words = key_words(name)
        same = [m for m in search_companies(name) if set(key_words(m["name"])) == set(words)]
        if not same:  # Yahoo finds nothing for very long names
            same = [m for m in search_companies(" ".join(words[:2])) if set(key_words(m["name"])) == set(words)]
        sectors = [m["sector"] for m in sorted(same, key=lambda m: m["symbol"] != symbol) if m["sector"]]
        if not sectors:
            sectors = [m["sector"] for m in search_companies(symbol) if m["symbol"] == symbol and m["sector"]]
        # Symbols such as 0R2B.L or 1AI.MI are only copies of foreign shares
        listings = [m["symbol"] for m in same
                    if m["main_exchange"] and not re.match(r"\d.*\.(L|IL|MI)$", m["symbol"])]
        american = next((m["symbol"] for m in same if "." not in m["symbol"] and m["symbol"] != symbol), "")
        return {"sector": sectors[0] if sectors else "", "listings": listings,
                "american": american} if sectors or listings or american else None
    found = _remembered("profile 2 %s %s" % (symbol, name), COMPANY_SECONDS, ask)
    save_known_companies()
    return found or {"sector": "", "listings": [], "american": ""}


def get_splits(symbol):
    """Return only the splits of get_price_history, with a small answer from Yahoo."""
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise YahooError("not a valid symbol")
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/v8/finance/chart/" + quote(symbol), period1=0, period2=end, interval="3mo", events="split")
    result = ((answer.get("chart") or {}).get("result") or [None])[0] or {}
    return _splits(result)


def get_monthly(symbol):
    """Return the last price of each month as {"currency", "close": {"2026-12": price}}."""
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise YahooError("not a valid symbol")
    end = int(time.time() // CACHE_SECONDS + 1) * CACHE_SECONDS
    answer = _call("/v8/finance/chart/" + quote(symbol), period1=0, period2=end, interval="1mo")
    result = ((answer.get("chart") or {}).get("result") or [None])[0]
    if not result or not result.get("timestamp"):
        raise YahooError("Yahoo has no price history for this symbol")
    info = result["meta"]
    divide_by = 100 if info.get("currency") in SMALL_UNITS else 1
    close = {}
    for timestamp, price in zip(result["timestamp"], result["indicators"]["quote"][0].get("close") or []):
        if price and price > 0:
            # Half a day is added, because some months begin in the evening of the last day before
            month = time.gmtime(timestamp + (info.get("gmtoffset") or 0) + SECONDS_PER_DAY // 2)
            close["%04d-%02d" % month[:2]] = price / divide_by
    return {"currency": SMALL_UNITS.get(info.get("currency"), info.get("currency")), "close": close}


def _splits(result):
    time_zone = (result.get("meta") or {}).get("gmtoffset") or 0
    splits = []
    for entry in ((result.get("events") or {}).get("splits") or {}).values():
        new, old = entry.get("numerator") or 0, entry.get("denominator") or 0
        if entry.get("date") and new > 0 and old > 0 and new != old:
            splits.append([(entry["date"] + time_zone) // SECONDS_PER_DAY, new, old])
    return sorted(splits)


def forget():
    """Forget all answers of Yahoo that can change, so that the next request asks again."""
    _cache.clear()
    known = Shared.memory("companies")
    for key in [key for key in list(known) if key.startswith("profile ")]:
        known.pop(key, None)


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
    """Answers that hardly ever change are kept in the program's memory, see Shared.py."""
    known = Shared.memory("companies")  # "company ALV.DE" or "shares ALV.DE" -> {"time": ..., "value": ...}
    entry = known.get(key)
    if not entry or not entry["value"] or time.time() - entry["time"] > seconds:
        entry = known[key] = {"time": time.time(), "value": ask()}
        _new_entries.append(key)
    return entry["value"]


def save_known_companies():
    if not _new_entries:
        return
    _new_entries.clear()
    try:
        Shared.save_memory()
    except OSError:
        pass  # without it, Yahoo is asked again next time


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


def with_name(name, matches):
    """Keep only the matches whose name fits."""
    words = key_words(name)
    return [match for match in matches if _same_company(words, match)]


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
