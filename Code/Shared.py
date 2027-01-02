"""Functions that several other scripts need.

The AI on this computer     ask_ai, start_job, stop_job
News                        find_articles, google_headlines, google_link, search_term, download
Stock market indexes        find_largest, get_index_companies, find_members, plain_name
Files                       company_data, memory, save_memory

The only file of the program with data is Company_Data.json. Everything that the program remembers is in
Memory.json, in the folder "Opulesco" of the user's home folder, beside the portfolios.
"""
import json
import os
import re
import socket
import threading
import time
import unicodedata
import xml.etree.ElementTree as ElementTree
from pathlib import Path
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from http.client import HTTPConnection, HTTPException
from urllib.parse import urlencode, urlsplit
from urllib.request import Request, urlopen

# ========== Files ======================================================================================
FOLDER = Path.home() / "Opulesco"  # replacing the program files never deletes anything in it
MEMORY_FILE = "Memory.json"
PROGRAM_FOLDER = Path(__file__).resolve().parent

_memory = {}
_memory_lock = threading.RLock()


def company_data(part):
    """Figures from company reports that come with the program: "business_areas" or "insurance"."""
    return _read_json(PROGRAM_FOLDER / "Company_Data.json").get(part) or {}


def memory(part):
    """What the program remembers, as a dictionary that can be changed. Call save_memory() afterwards.

    companies    answers of Yahoo that hardly ever change
    matches      business areas that the AI found for a company
    products     business areas that the AI chose for products
    insurance    the user's own figures, same layout as in Company_Data.json
    spin_offs    spin-offs that were added, and everything else of the search for them
    """
    with _memory_lock:
        if not _memory:
            _memory.update(_read_memory_file())
        return _memory.setdefault(part, {})


def save_memory():
    """Write a new file first and then swap it in, so that a crash can't leave half a file."""
    with _memory_lock:
        content = {part: dict(entries) for part, entries in _memory.items()}
        FOLDER.mkdir(parents=True, exist_ok=True)
        new = FOLDER / (MEMORY_FILE + ".new")
        new.write_text(json.dumps(content, ensure_ascii=False), encoding="utf-8")
        os.replace(new, FOLDER / MEMORY_FILE)


def _read_memory_file():
    path = FOLDER / MEMORY_FILE
    if path.exists():
        content = _read_json(path)
        if not content:  # damaged: keep it, in case something in it is still needed
            path.replace(path.with_suffix(".damaged"))
        return {part: entries for part, entries in content.items() if isinstance(entries, dict)}
    # The first start since there is only one file: take over the files of earlier versions
    return {
        "companies": _read_json(PROGRAM_FOLDER / "Known_Companies.json"),
        "matches": _read_json(PROGRAM_FOLDER / "Business_Matches.json"),
        "products": _read_json(PROGRAM_FOLDER / "Sorted_Areas.json"),
        "insurance": _read_json(PROGRAM_FOLDER / "My_Insurance_Figures.json"),
        "spin_offs": _read_json(FOLDER / "Spin_Off_Memory.json")}


def _read_json(path):
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return content if isinstance(content, dict) else {}
    except (OSError, ValueError):
        return {}


# ========== The AI on this computer =============================================================================
# Talks to the free AI model that runs on this computer (Ollama).
#
# ask_ai(instructions, question, answer_format)   returns the AI's answer as data
# start_job(name)                              names the work of the current request
# stop_job(name)                               stops it, also inside Ollama
#
# One-time setup:
# 1. Install Ollama from https://ollama.com/download
# 2. Open a Command Prompt and run:  ollama pull qwen3:8b

MODEL = "qwen3:8b"  # with 8 GB of memory or less, use "qwen3:4b"
OLLAMA_ADDRESS = ("127.0.0.1", 11434)
CONTEXT_SIZE = 8192  # how much text the AI can take in at once; more needs more memory
AI_TIMEOUT_SECONDS = 600  # a slow computer can need minutes for the first answer

_ai_request = threading.local()  # every request from the GUI runs in its own thread
_ai_lock = threading.Lock()
_ai_connections = {}  # job name -> open connection to Ollama
_stopped_jobs = set()  # names of jobs that were stopped


class AIError(Exception):
    """A problem with the AI, in words that can be shown to the user."""


def ask_ai(instructions, question, answer_format, max_words=600):
    """Ask the AI and return its answer in the form given by answer_format."""
    answer = _call_ollama("/api/chat", {
        "model": _choose_model(),
        "messages": [
            {"role": "system", "content": instructions},
            {"role": "user", "content": question},
        ],
        "format": answer_format,
        "think": False,
        "stream": False,
        "keep_alive": "30m",  # makes the next answers faster
        "options": {"temperature": 0, "num_predict": int(max_words * 1.5), "num_ctx": CONTEXT_SIZE},
    })
    try:
        return json.loads(answer["message"]["content"])
    except (KeyError, TypeError, ValueError):
        raise AIError("The AI gave an unusable answer. Try again or word it differently.")


def _choose_model():
    """Use MODEL if it is installed, otherwise the first other local model."""
    installed = [m["name"] for m in _call_ollama("/api/tags").get("models") or []]
    if MODEL in installed:
        return MODEL
    local = [name for name in installed if not name.endswith("cloud") and "embed" not in name]
    if not local:
        raise AIError("No AI model is installed yet. Open a Command Prompt and run: ollama pull " + MODEL)
    return local[0]


def start_job(name):
    """Name the work of the current request, so that it can be stopped."""
    _ai_request.job = name


def stop_job(name):
    """Stop a job. Ollama stops writing as soon as the connection is closed."""
    with _ai_lock:
        _stopped_jobs.add(name)
        connection = _ai_connections.get(name)
    if connection and connection.sock:
        try:
            connection.sock.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass  # it had just finished


def _call_ollama(path, content=None):
    job = getattr(_ai_request, "job", "")
    body = json.dumps(content).encode("utf-8") if content else None
    connection = HTTPConnection(*OLLAMA_ADDRESS, timeout=AI_TIMEOUT_SECONDS)
    try:
        connection.connect()
        with _ai_lock:
            if job in _stopped_jobs:
                raise AIError("Stopped.")
            if job:
                _ai_connections[job] = connection
        connection.request("POST" if body else "GET", path, body, {"Content-Type": "application/json"})
        response = connection.getresponse()
        answer = json.loads(response.read())
        if response.status != 200:
            raise AIError("Ollama reported: %s" % answer.get("error", "error %d" % response.status))
        return answer
    except (OSError, ValueError, HTTPException) as error:
        if job in _stopped_jobs:
            raise AIError("Stopped.")
        if isinstance(error, (TimeoutError, socket.timeout)):
            raise AIError("The AI took too long. Try a smaller model, such as qwen3:4b.")
        raise AIError("Ollama isn't running. Start it from the Start menu, or install it from ollama.com/download")
    finally:
        with _ai_lock:
            _ai_connections.pop(job, None)
        connection.close()


# ========== News ================================================================================================
# Finds news about a company around a date.
#
# find_articles(symbol, term, day, rising)   what the AI may read
# google_headlines(term, day)                Google News headlines, only shown to the user
#
# Sources for the AI, none of which needs an account:
# - GDELT, an open archive of company news (roughly 2017 to today). Often overloaded.
# - Wikipedia's daily news pages: world and business events that move whole markets.
# - SEC, official filings of companies listed in the USA, such as quarterly results.
#   Only used if the Windows environment variable SEC_CONTACT holds your email address.
#
# Optional: Ollama web search, used when GDELT has nothing. It finds the most company
# news, but needs an Ollama account and has limits. Set the Windows environment
# variable OLLAMA_API_KEY to use it.
#
# Google allows its news feed only to be displayed in a personal reader. That is
# why its headlines appear as links and are never passed to the AI.

# The SEC asks programs to say who is calling. Your address is sent only to sec.gov.
# It is read from the Windows environment variable SEC_CONTACT, so it isn't in this file.
SEC_CONTACT = os.environ.get("SEC_CONTACT", "")

NEWS_TIMEOUT_SECONDS = 12
MAX_ARTICLES = 12
MAX_WIKIPEDIA = 8
DAYS_BEFORE, DAYS_AFTER = 1, 2  # news window around the day of the move
MONTH_NAMES = ("January February March April May June July August September October November December").split()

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

_news_cache = {}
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
    if key in _news_cache:
        return _news_cache[key], ""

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
        _news_cache[key] = articles
        return articles, ""
    if articles:
        filings = any(a["kind"] == "company filing" for a in articles)
        return articles, reason + " The AI only had general news" + (" and official filings." if filings else ".")
    return [], reason + " The AI had nothing to read."


def google_headlines(term, day):
    """Return up to five Google News headlines, for display only."""
    key = ("google", term, day)
    if key not in _news_cache:
        try:
            address = "https://news.google.com/rss/search?" + _google_query(term, day)
            root = ElementTree.fromstring(download(address))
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
            items.append(_news_article(title, item.findtext("link"), source, published))
        _news_cache[key] = _without_repeats(items)[:5]
    return _news_cache[key]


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
            answer = download(GDELT_URL + "?" + urlencode({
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
        _news_article(a.get("title"), a.get("url"), a.get("domain"),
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
        answer = json.loads(download("https://ollama.com/api/web_search", body, {"Authorization": "Bearer " + key}))
    except OSError as error:
        code = getattr(error, "code", None)
        reason = OLLAMA_REFUSALS.get(code, "Ollama's web search didn't work (%s)." % (code or "no connection"))
        if code in OLLAMA_REFUSALS:  # the next date would be refused too
            _ollama.update(blocked_until=time.time() + OLLAMA_REST_SECONDS, reason=reason)
        raise _Unavailable(reason)
    return [
        _news_article(r.get("title"), r.get("url"), urlsplit(r.get("url") or "").hostname, "", r.get("content"))
        for r in answer.get("results") or []
    ]


def _from_wikipedia(day):
    """Read Wikipedia's news pages for the day and the day before, business first."""
    found = []
    for date in (day, day - timedelta(days=1)):
        page = "Portal:Current_events/%d_%s_%d" % (date.year, MONTH_NAMES[date.month - 1], date.day)
        key = ("wikipedia", date)
        if key not in _news_cache:
            address = WIKIPEDIA_URL + "?" + urlencode(
                {"action": "parse", "page": page, "prop": "wikitext", "format": "json", "formatversion": 2})
            text = json.loads(download(address, headers={"User-Agent": PROGRAM_NAME})).get("parse", {}).get("wikitext", "")
            _news_cache[key] = _wikipedia_events(text, date)
        found += _news_cache[key]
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
        event = _news_article(plain, link[1], source + ", via Wikipedia", date.isoformat())
        event["kind"] = "general news"
        event["business"] = any(word in heading for word in ("business", "econom", "financ"))
        events.append(event)
    return events


def _from_sec(symbol, day):
    """List official filings of a US-listed company from the day before to the day after."""
    if not SEC_CONTACT.strip() or "." in symbol:
        return []
    headers = {"User-Agent": "Opulesco " + SEC_CONTACT.strip()}
    if "sec companies" not in _news_cache:
        companies = json.loads(download("https://www.sec.gov/files/company_tickers.json", headers=headers))
        _news_cache["sec companies"] = {c["ticker"]: c["cik_str"] for c in companies.values()}
    number = _news_cache["sec companies"].get(symbol)
    if not number:
        return []
    if ("sec", number) not in _news_cache:
        address = "https://data.sec.gov/submissions/CIK%010d.json" % number
        _news_cache[("sec", number)] = json.loads(download(address, headers=headers))["filings"]["recent"]
    filings = _news_cache[("sec", number)]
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
            filing = _news_article("Official company filing: " + what, address, "SEC", filed)
            filing["kind"] = "company filing"
            found.append(filing)
    return found[:5]


def _news_article(title, url, source, published, text=""):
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


def download(address, body=None, headers=None):
    request = Request(address, data=body, headers={"User-Agent": "Mozilla/5.0", "Content-Type": "application/json", **(headers or {})})
    with urlopen(request, timeout=NEWS_TIMEOUT_SECONDS) as response:
        return response.read(5_000_000)


# ========== Members of the stock market indexes =================================================================
# Finds out which companies belong to a stock market index, from the member lists in Wikipedia.
#
# find_largest(company)            returns the largest index that contains the company, "" if there is none
# get_index_companies(index)             returns all members as [{"symbol", "name", "group", "country"}]
# find_members(index, companies)   returns {"in": [symbols], "out": [symbols], "date": ..., "problem": ...}
#
# companies = [{"symbol": ..., "name": ...}, ...]
#
# Companies are recognised by their stock symbol, otherwise by their name. A company that
# can't be checked with certainty appears neither in "in" nor in "out".

LIST_TIMEOUT_SECONDS = 8
LIST_REST_SECONDS = 60  # after a failure, so that the chart doesn't wait again and again

# Name of the index: Wikipedia page, number of members
INDEX_PAGES = {
    "S&P 500": ("List of S&P 500 companies", 500), "DAX": ("DAX", 40), "FTSE 100": ("FTSE 100 Index", 100),
    "CAC 40": ("CAC 40", 40), "AEX": ("AEX index", 25), "BEL 20": ("BEL 20", 20), "FTSE MIB": ("FTSE MIB", 40),
    "IBEX 35": ("IBEX 35", 35), "SMI": ("Swiss Market Index", 20), "ATX": ("Austrian Traded Index", 20),
    "OMX Stockholm 30": ("OMX Stockholm 30", 30), "OMX Copenhagen 25": ("OMX Copenhagen 25", 25),
    "STOXX Europe 600": ("STOXX Europe 600", 600), "Nikkei 225": ("Nikkei 225", 225),
    "MDAX": ("MDAX", 50), "Hang Seng": ("Hang Seng Index", 80), "S&P/TSX Composite": ("S&P/TSX Composite Index", 200),
    "S&P/ASX 200": ("S&P/ASX 200", 200), "Nifty 50": ("NIFTY 50", 50),
}
WITHOUT_SYMBOLS = {"ATX"}  # this list has names only, so a missing company may just be spelled differently
ALL_COMPANIES = {"KOSPI", "TAIEX"}  # contain practically every company of their exchange

# Endings of the symbols on the exchanges each index belongs to. No ending means the USA.
GERMAN = "DE F MU BE DU HM HA SG".split()
HOME_ENDINGS = {
    "S&P 500": [""], "DAX": GERMAN, "FTSE 100": ["L"], "CAC 40": ["PA"], "AEX": ["AS"], "BEL 20": ["BR"],
    "FTSE MIB": ["MI"], "IBEX 35": ["MC"], "SMI": ["SW"], "ATX": ["VI"], "OMX Stockholm 30": ["ST"],
    "OMX Copenhagen 25": ["CO"], "Nikkei 225": ["T"], "Hang Seng": ["HK"], "S&P/TSX Composite": ["TO", "V"],
    "S&P/ASX 200": ["AX"], "Nifty 50": ["NS", "BO"], "TAIEX": ["TW"], "KOSPI": ["KS"],
}
HOME_COUNTRY = {ending: index for index, endings in HOME_ENDINGS.items() for ending in endings}

# The same symbol can mean different companies in different countries, so the exchange counts too.
# Euronext runs several exchanges; codes such as XPAR for Paris stand in the links of the list.
EXCHANGES = {
    **dict.fromkeys(GERMAN, "frankfurt|xetra|deutsche b"), "L": "london", "PA": "xpar", "AS": "xams", "BR": "xbru",
    "MI": "italiana|milan", "MC": "madrid|bolsa", "SW": "swiss|six", "VI": "vienna|wiener", "ST": "stockholm",
    "CO": "copenhagen", "HE": "helsinki", "OL": "xosl", "IR": "xmsm|xdub", "LS": "xlis", "WA": "warsaw", "AT": "athens",
}

HEADING = re.compile(r"^(==+)\s*(.*?)\s*\1\s*$", re.M)
MEMBERS = re.compile(r"component|constituent|composition|list of companies", re.I)
NOT_CURRENT = re.compile(r"former|past|previous|histor|change|by country|annual", re.I)
MONTH_PATTERN = "January|February|March|April|May|June|July|August|September|October|November|December"

# What exchanges add to a name: the kind of share, or its nominal value such as "DK-,10"
SHARE_KIND = re.compile(
    r"[\s.,]+(?:(?:dk|sk|nk|eo|dl|sf|ls|yn|hd)\s*-?[\d.,]+|(?:nam|namen|inh|vz|regs?|shs?|on)\.?(?:\s*[ab])?|(?:class|cl\.?) [a-c]"
    r"|(?:(?:un)?sponsored|spon\.?|unsp\.?)?\s*(?:adr|ads|gdr)s?)[\s.]*$", re.I)

_lists_cache = {}  # (index, today) -> (rows, date of the list)
_failed_lists = {}  # index -> time of the last failed attempt


def find_largest(company):
    """Return (index, sure): the largest known index that contains the company, "" if there is none.

    "sure" is False if a list couldn't be read, so that there may be another or a larger one.
    """
    ending = _ending(company)
    home = HOME_COUNTRY.get(ending)
    if ending in EXCHANGES:  # Europe: the 600 before the country's own index
        order = ["STOXX Europe 600", home, "S&P 500", "Nikkei 225"]
    else:
        order = [home, "STOXX Europe 600", "S&P 500", "Nikkei 225"]
    sure = True
    for index in dict.fromkeys(filter(None, order)):
        result = find_members(index, [company])
        if result["in"]:
            return index, sure
        sure = sure and not result["problem"]
    return "", sure


def get_index_companies(index):
    """Return the members with their Yahoo symbol and the industry group named in the list.

    Only for the indexes in READERS. "country" stands only in the European list. Empty if Wikipedia can't be reached.
    """
    try:
        rows, _ = _member_list(index)
    except (OSError, ValueError, KeyError, TypeError):
        return []
    return [company for company in map(READERS[index], rows) if company]


def _read_stoxx(row):
    cells = _cells(row["text"])
    if len(cells) < 6:
        return None
    rest = row["text"].split("||", 1)[1]
    ending = next((e for e, pattern in EXCHANGES.items() if re.search(pattern, rest, re.I)), None)
    symbol = _yahoo_symbol(cells[1])
    country = re.search(r"\{\{flag\w*\|([^{}|]+)", row["text"])
    return {"symbol": symbol + "." + ending, "name": cells[0], "group": cells[-1],
            "country": country.group(1).strip() if country else ""} if ending and symbol else None


def _read_sp500(row):
    symbol = re.search(r"\{\{[^{}|]*\|\s*([A-Z][A-Z.]*)", row["text"])
    cells = _cells(row["text"])
    if not symbol or len(cells) < 3:
        return None
    return {"symbol": _yahoo_symbol(symbol.group(1)), "name": cells[0], "group": cells[2]}


def _read_nikkei(row):
    symbol = re.search(r"\{\{tyo\d?\|(\w+)", row["text"], re.I)
    return {"symbol": symbol.group(1) + ".T", "name": _cells(row["text"])[0], "group": row["group"]} if symbol else None


def _read_mdax(row):
    """This list is old, but Yahoo sorts out the shares that no longer exist."""
    cells = _cells(row["text"])
    symbol = cells[-1].strip() if cells else ""
    name = re.search(r"\[\[(?!File:)(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", row["text"])
    if not name or not re.fullmatch(r"(?=.*[A-Z])[A-Z0-9]{2,5}", symbol):
        return None
    return {"symbol": symbol + ".DE", "name": name.group(1), "group": "", "country": "Germany"}


def _read_tsx(row):
    symbol = re.search(r"\{\{TSX link\|([A-Z.]+)", row["text"], re.I)
    cells = _cells(row["text"])
    if not symbol or len(cells) < 2:
        return None
    return {"symbol": _yahoo_symbol(symbol.group(1)) + ".TO", "name": cells[0], "group": " ".join(cells[1:])}


def _read_asx(row):
    cells = _cells(row["text"])
    symbol = cells[0].split("|")[0].strip() if cells else ""
    if len(cells) < 3 or not re.fullmatch(r"[A-Z0-9]{3}", symbol):
        return None
    if re.search(r", (?:United States|New Zealand|Canada)", cells[-1]):
        return None  # only listed in Australia as well
    return {"symbol": symbol + ".AX", "name": cells[1], "group": " ".join(cells[2:4])}


def _read_hang_seng(row):
    symbol = re.search(r"\{\{SEHK\|(\d+)", row["text"], re.I)
    cells = _cells(row["text"])
    if not symbol or not cells:
        return None
    return {"symbol": symbol.group(1).zfill(4) + ".HK", "name": cells[0], "group": ""}


def _read_nifty(row):
    cells = _cells(row["text"])
    if len(cells) < 3 or not re.fullmatch(r"[A-Z0-9&-]+", cells[1]):
        return None
    return {"symbol": cells[1] + ".NS", "name": cells[0], "group": ""}


READERS = {
    "STOXX Europe 600": _read_stoxx, "S&P 500": _read_sp500, "Nikkei 225": _read_nikkei, "MDAX": _read_mdax,
    "S&P/TSX Composite": _read_tsx, "S&P/ASX 200": _read_asx, "Hang Seng": _read_hang_seng, "Nifty 50": _read_nifty,
}


def _cells(line):
    """The readable text of each cell. Cells with only a template, such as a symbol, are left out."""
    text = re.sub(r"\{\{flag\|([^{}]*)\}\}", r"\1", line)
    text = re.sub(r"\{\{[^{}]*\}\}", "", text)
    text = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", text)
    text = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", text)
    cells = [re.sub(r"\s+", " ", cell).strip(" |*}") for cell in re.split(r"\|\||\n\|", "\n" + text)]
    return [cell for cell in cells if cell]


def _yahoo_symbol(symbol):
    """VOLV B becomes VOLV-B, BT.A becomes BT-A, and AV. becomes AV."""
    return re.sub(r"[ .]+", "-", symbol.strip(" ."))


def find_members(index, companies):
    result = {"in": [], "out": [], "date": "", "problem": ""}
    if index in ALL_COMPANIES:
        result["in"] = [c["symbol"] for c in companies if _ending(c) in HOME_ENDINGS[index]]
        return result
    if index not in INDEX_PAGES:
        return result
    try:
        rows, result["date"] = _member_list(index)
    except (OSError, ValueError, KeyError, TypeError):
        result["problem"] = "The member list in Wikipedia can't be reached right now."
        return result

    complete = len(rows) >= 0.8 * INDEX_PAGES[index][1]
    if not complete:
        result["problem"] = "The member list in Wikipedia couldn't be read completely."
    for company in companies:
        name = plain_name(company["symbol"], company["name"])
        answers = [_is_company(row, company, name, index) for row in rows]
        if True in answers and _is_elsewhere(company, index):
            answers = []
        if True in answers:
            result["in"].append(company["symbol"])
        elif complete and index not in WITHOUT_SYMBOLS and None not in answers:
            result["out"].append(company["symbol"])
    return result


def _ending(company):
    return company["symbol"].rpartition(".")[2] if "." in company["symbol"] else ""


def _is_company(row, company, name, index):
    """True, False, or None if the symbol fits but it could be another company."""
    same_name = len(name) > 2 and name in row["names"]
    if same_name or not _has_symbol(row, company):
        return same_name
    ending = _ending(company)
    if index != "STOXX Europe 600":
        return ending in HOME_ENDINGS[index]  # DTE is Deutsche Telekom in Germany, DTE Energy in the USA
    exchange = EXCHANGES.get(ending)
    if not exchange:
        return False
    return True if re.search(exchange, row["text"], re.I) else None


def _has_symbol(row, company):
    return _name_key(company["symbol"].partition(".")[0]) in row["symbols"]


def _is_elsewhere(company, index):
    """Two companies can share a name, such as Merck in Germany and Merck in the USA.
    So a company that is in the main index of its own region isn't looked for in another region."""
    ending = _ending(company)
    main = "STOXX Europe 600" if ending in EXCHANGES else HOME_COUNTRY.get(ending)
    if main not in INDEX_PAGES or main == index or HOME_COUNTRY.get(ending) == index:
        return False
    try:
        rows, _ = _member_list(main)
    except (OSError, ValueError, KeyError, TypeError):
        return False
    exchange = EXCHANGES.get(ending, "")
    return any(_has_symbol(row, company) and re.search(exchange, row["text"], re.I) for row in rows)


def _member_list(index):
    """Return the members as rows, and the date of the list."""
    key = (index, date.today())
    if key not in _lists_cache:
        if time.time() < _failed_lists.get(index, 0) + LIST_REST_SECONDS:
            raise OSError("The list couldn't be reached a moment ago.")
        address = WIKIPEDIA_URL + "?" + urlencode({
            "action": "parse", "format": "json", "formatversion": 2, "redirects": 1, "prop": "wikitext",
            "page": INDEX_PAGES[index][0]})
        request = Request(address, headers={"User-Agent": PROGRAM_NAME})
        try:
            with urlopen(request, timeout=LIST_TIMEOUT_SECONDS) as reply:
                text = json.loads(reply.read())["parse"]["wikitext"]
        except OSError:
            _failed_lists[index] = time.time()
            raise
        _lists_cache[key] = _read_list(text)
    return _lists_cache[key]


def _read_list(text):
    text = re.sub(r"<!--.*?-->|<ref[^>/]*/>|<ref.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"\[\[File:(?:[^\[\]]|\[\[[^\]]*\]\])*\]\]", "", text)
    section = _member_section(text)
    table = section.find("{|")
    intro = section[:table] if table >= 0 else section[:1500]
    if table >= 0:
        lines = re.split(r"^\|-.*$", section[table:], flags=re.M)[1:]
    else:
        lines, groups, group = [], [], ""
        for line in section.splitlines():
            heading = HEADING.match(line)
            if heading:
                group = heading.group(2)
            elif line.startswith("*"):
                lines.append(line)
                groups.append(group)
    rows = [row for row in map(_read_row, lines) if row]
    if table < 0:  # a list with headings for the industries
        for row, group in zip(rows, groups):
            row["group"] = group
    return rows, _newest_date(intro)


def _member_section(text, wanted=MEMBERS):
    """The part with the current members, without former members and changes."""
    headings = list(HEADING.finditer(text))
    kept, inside = [], False
    for i, heading in enumerate(headings):
        title, level = heading.group(2), len(heading.group(1))
        if level == 2:
            if kept and inside:
                break
            inside = bool(wanted.search(title)) and not NOT_CURRENT.search(title)
        if inside and not (level > 2 and NOT_CURRENT.search(title)):
            end = headings[i + 1].start() if i + 1 < len(headings) else len(text)
            kept.append(text[heading.start():end])
    if not kept and wanted is MEMBERS:
        return _member_section(text, re.compile("^companies$", re.I))
    return "\n".join(kept)


def _read_row(line):
    if line.lstrip().startswith("!") or not line.strip(" \n|}"):
        return None
    inside_templates = [part for template in re.findall(r"\{\{([^{}]*)\}\}", line)
                        for part in template.split("|")[1:] if "=" not in part]
    links = re.findall(r"\[\[([^\[\]|]*)(?:\|([^\[\]]*))?\]\]", line)
    plain = re.sub(r"\{\{[^{}]*\}\}", " ", line)
    plain = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", plain)
    plain = re.sub(r"\[https?://\S+ ([^\]]*)\]", r"\1", plain)
    cells = [cell.strip() for cell in re.split(r"\|\||\n\|", "\n" + plain.lstrip("*")) if cell.strip(" |")]

    # Numbers in cells can be ranks or years; as symbols they only count inside templates
    symbols = set()
    for candidate in inside_templates + [cell for cell in cells if not cell.isdigit()]:
        candidate = candidate.strip()
        if re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9 .&-]{0,14}", candidate):
            symbols.add(_name_key(candidate))
            symbols.add(_name_key(re.sub(r"\.[A-Z]{1,2}$", "", candidate)))  # ADS.DE -> ADS
    names = {plain_name("", name) for link in links[:2] for name in link if name}
    return {"symbols": symbols, "names": names, "text": line}


def _name_key(symbol):
    """BRK-B, BRK.B and BRK B become the same; 0005 becomes 5."""
    key = re.sub(r"[^A-Z0-9]", "", symbol.upper())
    return key.lstrip("0") if key.isdigit() else key


def plain_name(symbol, name):
    """Nestlé S.A. -> nestle"""
    while True:  # some exchanges add the kind of share: NOVO NORDISK NAM.B DK-,10
        cut = SHARE_KIND.sub("", name)
        if cut == name or not cut.strip():
            break
        name = cut
    name = re.sub(r"\b(?:[A-Za-z]\.){2,}", lambda form: form.group().replace(".", ""), name)
    name = unicodedata.normalize("NFKD", search_term(symbol, name))
    return re.sub(r"[^a-z0-9]", "", name.encode("ascii", "ignore").decode().lower())


def _newest_date(text):
    """The latest date mentioned above the list, such as '22 September 2025'."""
    found = []
    for year, month, day in re.findall(r"\b(20\d\d)[|-](\d\d?)(?:[|-](\d\d?))?\b", text):
        found.append((int(year), int(month), int(day or 0)))
    for pattern in (r"(?P<d>\d\d?) (?P<m>%s) (?P<y>20\d\d)", r"(?P<m>%s) (?P<d>\d\d?), (?P<y>20\d\d)",
                    r"(?P<m>%s) (?P<y>20\d\d)"):
        for match in re.finditer(pattern % MONTH_PATTERN, text):
            parts = match.groupdict()
            month = MONTH_PATTERN.split("|").index(parts["m"]) + 1
            found.append((int(parts["y"]), month, int(parts.get("d") or 0)))
    today = date.today()
    found = [d for d in found if 1 <= d[1] <= 12 and d <= (today.year, today.month, today.day)]
    if not found:
        return ""
    year, month, _ = max(found)
    return "%s %d" % (MONTH_PATTERN.split("|")[month - 1], year)
