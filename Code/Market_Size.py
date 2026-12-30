"""Adds the market value of companies: share price x number of shares, in euros.

add_sizes(companies, base)   base is the symbol of the company to compare with, or ""
                             returns the companies with "size", and the size of the base
"""
from concurrent.futures import ThreadPoolExecutor

import Fundamentals
import Yahoo_Finance

WORKERS = 10


def add_sizes(companies, base=""):
    symbols = [company["symbol"] for company in companies] + ([base] if base else [])
    sizes = _get_sizes(list(dict.fromkeys(symbols)))
    return [dict(company, size=sizes.get(company["symbol"])) for company in companies], sizes.get(base)


def _get_sizes(symbols):
    """Return {symbol: euros}. Companies without a reliable value are missing."""
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        prices = pool.submit(Yahoo_Finance.get_latest_prices, symbols)
        shares = dict(zip(symbols, pool.map(_shares, symbols)))
        prices = prices.result()
    Yahoo_Finance.save_known_companies()
    pairs = {currency: "EUR%s=X" % currency for _, currency in prices.values() if currency != "EUR"}
    rates = Yahoo_Finance.get_latest_prices(sorted(pairs.values())) if pairs else {}

    sizes = {}
    for symbol in symbols:
        count, reported_in = shares[symbol] or (None, None)
        price, currency = prices.get(symbol, (None, None))
        per_euro = 1 if currency == "EUR" else rates.get(pairs.get(currency), (None, None))[0]
        # US certificates can stand for several shares, so their value would be wrong
        certificate = symbol in Fundamentals.CERTIFICATES or (currency == "USD" != reported_in and "." not in symbol)
        if count and price and per_euro and not certificate:
            sizes[symbol] = price * count * Fundamentals.SHARE_FACTOR.get(symbol, 1) / per_euro
    return sizes


def _shares(symbol):
    try:
        return Yahoo_Finance.get_share_count(symbol)
    except Yahoo_Finance.YahooError:
        return None
