"""Finds news about a company around a date.

find_articles(symbol, term, day, rising)   what the AI may read
google_headlines(term, day)                Google News headlines, only shown to the user

Sources for the AI, none of which needs an account:
- GDELT, an open archive of company news (roughly 2017 to today). Often overloaded.
- Wikipedia's daily news pages: world and business events that move whole markets.
- SEC, official filings of companies listed in the USA, such as quarterly results.
  Only used if the Windows environment variable SEC_CONTACT holds your email address.

Optional: Ollama web search, used when GDELT has nothing. It finds the most company
news, but needs an Ollama account and has limits. Set the Windows environment
variable OLLAMA_API_KEY to use it.

Google allows its news feed only to be displayed in a personal reader. That is
why its headlines appear as links and are never passed to the AI.
"""
import json
import os
import re
import threading
import time
import xml.etree.ElementTree as ElementTree
from datetime import timedelta
from email.utils import parsedate_to_datetime
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

# The SEC asks programs to say who is calling. Your address is sent only to sec.gov.
# It is read from the Windows environment variable SEC_CONTACT, so it isn't in this file.
SEC_CONTACT = os.environ.get("SEC_CONTACT", "")

TIMEOUT_SECONDS = 12
MAX_ARTICLES = 12
MAX_WIKIPEDIA = 8
DAYS_BEFORE, DAYS_AFTER = 1, 2  # news window around the day of the move
MONTHS = ("January February March April May June July August September October November December").split()

GDELT_URL = "https://api.gdeltproject.org/api/v2/doc/doc"
GDELT_PAUSE_SECONDS = 6  # GDELT asks for at most one request every 5 seconds
GDELT_REST_SECONDS = 300  # after a failure, don't ask again for this long

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"
PROGRAM_NAME = "Opulesco/1.0 (personal desktop program)"

# What the item numbers in a US company's news filing (form 8-K) mean
SEC_ITEMS = {
    "1.01": "important new contract", "1.02": "end of an important contract", "1.03": "bankruptcy",
    "2.01": "purchase or sale of a business completed", "2.02": "quarterly or annual results published",
    "2.05": "restructuring costs", "2.06": "large write-down", "4.02": "earlier accounts are unreliable",
    "5.02": "change in top management or board", "7.01": "information for investors", "8.01": "other events",
}
SEC_FORMS = {"10-Q": "quarterly report", "10-K": "annual report", "6-K": "report of a foreign company"}

# Names the press uses, where they differ from the official name. Add your own.
PRESS_NAMES = {"BMW.DE": "BMW", "MUV2.DE": "Munich Re", "VOW3.DE": "Volkswagen", "MBG.DE": "Mercedes-Benz",
               "MC.PA": "LVMH", "MOH.DE": "LVMH", "MOH.F": "LVMH", "AI.PA": "Air Liquide", "AIL.DE": "Air Liquide",
               "IBM": "IBM", "IBM.DE": "IBM"}
LEGAL_FORMS = r"""(?:plc|inc|incorporated|corp|corporation|co|company|ltd|limited|ag|se|sa|spa|nv|ab|asa|oyj|a/s|as|publ
    |kgaa|gmbh|aktiengesellschaft|holdings?|group|international)"""

_cache = {}
_gdelt = {"lock": threading.Lock(), "last": 0.0, "blocked_until": 0.0}


def search_term(symbol, name):
    """Turn 'Trane Technologies plc' into 'Trane Technologies'."""
    if symbol in PRESS_NAMES:
        return PRESS_NAMES[symbol]
    short = re.sub(r"\b([A-Z])\.([A-Z])\.?(?=\s|$)", r"\1\2", name)  # S.A. is a legal form like SA
    short = re.sub(r'[(),"]|\.(?=\s|$)', " ", short)
    while True:
        cut = re.sub(r"(?:\s+and)?[\s&]+" + LEGAL_FORMS + r"\s*$", "", short, flags=re.I | re.X)
        if cut == short:
            short = re.sub(r"^the\s+|\.com$", "", " ".join(short.split()), flags=re.I)
            return short or symbol
        short = cut


def find_articles(symbol, term, day, rising):
    """Return (articles, note). The note says which kind of source was missing."""
    key = ("articles", symbol, day)
    if key in _cache:
        return _cache[key], ""

    company_news, reasons = [], []
    for source in (_from_gdelt, _from_ollama):
        try:
            company_news = _without_repeats(source(term, day, rising))[:MAX_ARTICLES]
        except (OSError, ValueError, KeyError, TypeError) as error:
            if isinstance(error, _Unavailable):
                reasons.append(str(error))
            continue
        if company_news:
            break

    reason = " ".join(reasons) or "No company news was found for this date."

    other = []
    for source in (lambda: _from_sec(symbol, day), lambda: _from_wikipedia(day)):
        try:
            other += source()
        except (OSError, ValueError, KeyError, TypeError):
            continue  # one missing source shouldn't stop the others

    articles = company_news + _without_repeats(other)
    if company_news:
        _cache[key] = articles
        return articles, ""
    if articles:
        filings = any(a["kind"] == "company filing" for a in articles)
        return articles, reason + " The AI only had general news" + (" and official filings." if filings else ".")
    return [], reason + " The AI had nothing to read."


def google_headlines(term, day):
    """Return up to five Google News headlines, for display only."""
    key = ("google", term, day)
    if key not in _cache:
        try:
            address = "https://news.google.com/rss/search?" + _google_query(term, day)
            root = ElementTree.fromstring(_download(address))
        except (OSError, ElementTree.ParseError):
            return []
        items = []
        for item in root.iter("item"):
            source = item.findtext("source") or ""
            title = (item.findtext("title") or "").strip()
            if source and title.endswith(" - " + source):
                title = title[: -len(source) - 3]
            try:
                published = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
            except (TypeError, ValueError):
                published = ""
            items.append(_article(title, item.findtext("link"), source, published))
        _cache[key] = _without_repeats(items)[:5]
    return _cache[key]


def google_link(term, day):
    """Return the address of the same search on the Google News website."""
    return "https://news.google.com/search?" + _google_query(term, day)


class _Unavailable(OSError):
    """A source that can't be used right now."""


def _google_query(term, day):
    first, last = day - timedelta(days=DAYS_BEFORE), day + timedelta(days=DAYS_AFTER)
    words = '"%s" stock after:%s before:%s' % (term, first, last)
    return urlencode({"q": words, "hl": "en-US", "gl": "US", "ceid": "US:en"})


def _from_gdelt(term, day, rising):
    unavailable = _Unavailable("The company news archive (GDELT) isn't answering right now.")
    with _gdelt["lock"]:
        if time.time() < _gdelt["blocked_until"]:
            raise unavailable
        time.sleep(max(0.0, _gdelt["last"] + GDELT_PAUSE_SECONDS - time.time()))
        first, last = day - timedelta(days=DAYS_BEFORE), day + timedelta(days=DAYS_AFTER)
        try:
            answer = _download(GDELT_URL + "?" + urlencode({
                "query": '"%s" (stock OR shares OR earnings OR market) sourcelang:english' % term,
                "mode": "artlist", "format": "json", "sort": "hybridrel", "maxrecords": 40,
                "startdatetime": first.strftime("%Y%m%d000000"),
                "enddatetime": last.strftime("%Y%m%d000000"),
            }))
        except OSError:
            _gdelt["blocked_until"] = time.time() + GDELT_REST_SECONDS
            raise unavailable
        finally:
            _gdelt["last"] = time.time()
    found = json.loads(answer or b"{}", strict=False).get("articles") or []
    return [
        _article(a.get("title"), a.get("url"), a.get("domain"),
                 re.sub(r"^(\d{4})(\d\d)(\d\d).*", r"\1-\2-\3", a.get("seendate") or ""))
        for a in found
    ]


OLLAMA_REST_SECONDS = 3600
OLLAMA_REFUSALS = {
    401: "Ollama's web search didn't accept the key in OLLAMA_API_KEY.",
    402: "Ollama's web search needs paid credits in your Ollama account (402). The AI on this computer stays free.",
    429: "Ollama's web search has reached its limit for now.",
}
_ollama = {"blocked_until": 0, "reason": ""}


def _from_ollama(term, day, rising):
    key = os.environ.get("OLLAMA_API_KEY", "").strip()
    if not key:
        return []
    if time.time() < _ollama["blocked_until"]:
        raise _Unavailable(_ollama["reason"])
    words = "%s shares %s %s why" % (term, "rise" if rising else "fall", day.strftime("%B %d %Y"))
    body = json.dumps({"query": words, "max_results": 8}).encode("utf-8")
    try:
        answer = json.loads(_download("https://ollama.com/api/web_search", body, {"Authorization": "Bearer " + key}))
    except OSError as error:
        code = getattr(error, "code", None)
        reason = OLLAMA_REFUSALS.get(code, "Ollama's web search didn't work (%s)." % (code or "no connection"))
        if code in OLLAMA_REFUSALS:  # the next date would be refused too
            _ollama.update(blocked_until=time.time() + OLLAMA_REST_SECONDS, reason=reason)
        raise _Unavailable(reason)
    return [
        _article(r.get("title"), r.get("url"), urlsplit(r.get("url") or "").hostname, "", r.get("content"))
        for r in answer.get("results") or []
    ]


def _from_wikipedia(day):
    """Read Wikipedia's news pages for the day and the day before, business first."""
    found = []
    for date in (day, day - timedelta(days=1)):
        page = "Portal:Current_events/%d_%s_%d" % (date.year, MONTHS[date.month - 1], date.day)
        key = ("wikipedia", date)
        if key not in _cache:
            address = WIKIPEDIA_URL + "?" + urlencode(
                {"action": "parse", "page": page, "prop": "wikitext", "format": "json", "formatversion": 2})
            text = json.loads(_download(address, headers={"User-Agent": PROGRAM_NAME})).get("parse", {}).get("wikitext", "")
            _cache[key] = _wikipedia_events(text, date)
        found += _cache[key]
    found.sort(key=lambda event: not event["business"])  # keeps the order otherwise
    return found[:MAX_WIKIPEDIA]


def _wikipedia_events(text, date):
    """Turn the page's source text into articles. Each event links to its news source."""
    events, heading = [], ""
    for line in text.splitlines():
        title = re.match(r"\s*(?:'''(.+?)'''|;\s*(.+))\s*$", line)
        if title:
            heading = (title[1] or title[2]).lower()
            continue
        link = re.search(r"\[(https?://[^\s\]]+)\s*([^\]]*)\]", line)
        if not line.startswith("*") or not link:
            continue
        plain = re.sub(r"\[https?://[^\]]*\]", "", line)
        plain = re.sub(r"\[\[(?:[^\]|]*\|)?([^\]]*)\]\]", r"\1", plain)
        plain = re.sub(r"\{\{[^}]*\}\}|<[^>]*>|'{2,}|^\*+", "", plain)
        source = re.sub(r"[()']", "", link[2]).strip() or urlsplit(link[1]).hostname
        event = _article(plain, link[1], source + ", via Wikipedia", date.isoformat())
        event["kind"] = "general news"
        event["business"] = any(word in heading for word in ("business", "econom", "financ"))
        events.append(event)
    return events


def _from_sec(symbol, day):
    """List official filings of a US-listed company from the day before to the day after."""
    if not SEC_CONTACT.strip() or "." in symbol:
        return []
    headers = {"User-Agent": "Opulesco " + SEC_CONTACT.strip()}
    if "sec companies" not in _cache:
        companies = json.loads(_download("https://www.sec.gov/files/company_tickers.json", headers=headers))
        _cache["sec companies"] = {c["ticker"]: c["cik_str"] for c in companies.values()}
    number = _cache["sec companies"].get(symbol)
    if not number:
        return []
    if ("sec", number) not in _cache:
        address = "https://data.sec.gov/submissions/CIK%010d.json" % number
        _cache[("sec", number)] = json.loads(_download(address, headers=headers))["filings"]["recent"]
    filings = _cache[("sec", number)]
    days = {(day + timedelta(days=shift)).isoformat() for shift in (-1, 0, 1)}
    found = []
    for i, filed in enumerate(filings["filingDate"]):
        form = filings["form"][i]
        if filed not in days or form not in ("8-K", *SEC_FORMS):
            continue
        topics = [SEC_ITEMS[item] for item in filings["items"][i].split(",") if item in SEC_ITEMS]
        what = ", ".join(topics) if form == "8-K" else SEC_FORMS[form]
        if what:
            address = "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (
                number, filings["accessionNumber"][i].replace("-", ""), filings["primaryDocument"][i])
            filing = _article("Official company filing: " + what, address, "SEC", filed)
            filing["kind"] = "company filing"
            found.append(filing)
    return found[:5]


def _article(title, url, source, published, text=""):
    return {
        "kind": "company news", "title": " ".join((title or "").split())[:300], "url": url or "", "source": source or "",
        "date": published, "text": " ".join((text or "").split())[:500],
    }


def _without_repeats(articles):
    """Drop repeated headlines and anything without a normal web address."""
    kept = {}
    for article in articles:
        if article["title"] and re.match(r"https?://", article["url"]):
            kept.setdefault(re.sub(r"\W+", "", article["title"].lower())[:60], article)
    return list(kept.values())


def _download(address, body=None, headers=None):
    request = Request(address, data=body, headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", **(headers or {})})
    with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
        return response.read(5_000_000)
