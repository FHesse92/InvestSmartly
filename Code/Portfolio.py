"""Keeps the user's portfolios in a file on this computer.

load()          returns {"version": 3, "portfolios": [...], "folder": "C:\\Users\\...\\Opulesco"}
save(content)   checks everything and saves it; returns the same as load()

One portfolio: {"id", "name", "purchases": [{"id", "symbol", "name", "kind", "exchange", "industry",
"shares", "price", "date", "costs"}], "sales": [the same]}. Prices are in euros per share.
A purchase can also have "fixed": true: its number of shares already contains all later free shares and splits.

The file is My_Portfolios.json in the folder "Opulesco" of the user's home folder. It isn't among the
program files, so replacing those never deletes it. The state before the last change is kept as
My_Portfolios_before.json. Nothing of this leaves the computer: Yahoo only sees the symbols.
Values and curves are calculated in Portfolio.js. It also checks that nobody sells more shares than they own,
because free shares, splits and spin-offs count there, too (Portfolio.js).
"""
import json
import math
import os
import re
import threading
import time
import unicodedata
import xml.etree.ElementTree as ElementTree
from datetime import date, timedelta
from email.utils import parsedate_to_datetime
from statistics import median
from urllib.error import HTTPError
from urllib.parse import urlencode

import Shared
import Yahoo_Finance

FILE_NAME = "My_Portfolios.json"
COPY_NAME = "My_Portfolios_before.json"
MOST_PORTFOLIOS = 50
MOST_PURCHASES = 2000  # in one portfolio, and as many sales
TEXTS = {"name": 120, "kind": 20, "exchange": 40, "industry": 80}  # the longest text for each

_lock = threading.Lock()


class PortfolioError(Exception):
    """A problem in words that can be shown to the user."""


def load():
    with _lock:
        return _answer(_read())


def save(content):
    portfolios = _check(content)
    with _lock:
        now = _read()
        if content.get("version") != now["version"]:
            raise PortfolioError("The portfolios were changed in another window. Reload this page, then try again.")
        new = {"version": now["version"] + 1, "portfolios": portfolios}
        _write(new)
        return _answer(new)


def _answer(content):
    return {**content, "folder": str(Shared.FOLDER)}


def _read():
    path = Shared.FOLDER / FILE_NAME
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return {"version": int(content["version"]), "portfolios": _check(content)}
    except FileNotFoundError:
        return {"version": 0, "portfolios": []}
    except OSError as error:
        raise PortfolioError("The file %s can't be opened (%s)." % (path, error.strerror))
    except (ValueError, KeyError, TypeError, AttributeError, PortfolioError):
        # Never start again with an empty list: the next change would then overwrite everything
        raise PortfolioError(
            "The file %s is damaged. The state before the last change is in %s. To go back to it, delete the first "
            "file and rename the second one to %s." % (path, COPY_NAME, FILE_NAME))


def _write(content):
    """Write a new file first and then swap it in, so that a crash can't leave half a file."""
    path, new = Shared.FOLDER / FILE_NAME, Shared.FOLDER / (FILE_NAME + ".new")
    try:
        Shared.FOLDER.mkdir(parents=True, exist_ok=True)
        with open(new, "w", encoding="utf-8") as file:
            json.dump(content, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            (Shared.FOLDER / COPY_NAME).write_bytes(path.read_bytes())
        os.replace(new, path)
    except OSError as error:
        raise PortfolioError("Not saved. The folder %s can't be written to (%s)." % (Shared.FOLDER, error.strerror))


def _check(content):
    """Return clean portfolios, or stop with a message."""
    portfolios = content.get("portfolios") if isinstance(content, dict) else None
    if not isinstance(portfolios, list) or len(portfolios) > MOST_PORTFOLIOS:
        raise PortfolioError("At most %d portfolios are possible." % MOST_PORTFOLIOS)
    clean = []
    for portfolio in portfolios:
        name = " ".join(str(portfolio["name"]).split())[:60]
        purchases = portfolio["purchases"]
        if not name:
            raise PortfolioError("A portfolio needs a name.")
        if any(name.lower() == other["name"].lower() for other in clean):
            raise PortfolioError("There is already a portfolio called %s." % name)
        if not isinstance(purchases, list) or len(purchases) > MOST_PURCHASES:
            raise PortfolioError("A portfolio can have at most %d purchases." % MOST_PURCHASES)
        sales = portfolio.get("sales") or []  # files from older versions have none
        if not isinstance(sales, list) or len(sales) > MOST_PURCHASES:
            raise PortfolioError("A portfolio can have at most %d sales." % MOST_PURCHASES)
        purchases = [_check_entry(one, "buy") for one in purchases]
        sales = [_check_entry(one, "sell") for one in sales]
        clean.append({"id": _id(portfolio), "name": name, "purchases": purchases, "sales": sales})
    return clean


def _check_entry(one, kind):
    """kind is "buy" or "sell"."""
    symbol = str(one["symbol"])
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise PortfolioError("%s isn't a valid symbol." % symbol[:20])
    name = str(one.get("name") or symbol)
    clean = {"id": _id(one), "symbol": symbol}
    clean.update({key: str(one.get(key) or "")[:length] for key, length in TEXTS.items()})
    clean["name"] = name[:TEXTS["name"]]
    for key, words in (("shares", "number of shares"), ("price", kind + " price"), ("costs", "costs")):
        value = one.get(key) or 0
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not 0 <= value < 1e12 or (value == 0 and key != "costs"):
            raise PortfolioError("The %s of %s must be a number above 0." % (words, name[:40]))
        clean[key] = value
    try:
        day = date.fromisoformat(str(one["date"]))
    except ValueError:
        raise PortfolioError("The %s date of %s is missing or impossible." % (kind, name[:40]))
    if not date(1970, 1, 1) <= day <= date.today() + timedelta(days=1):  # another time zone can be a day ahead
        raise PortfolioError("The %s date of %s must be between 1970 and today." % (kind, name[:40]))
    clean["date"] = day.isoformat()
    if one.get("fixed") is True:
        clean["fixed"] = True
    return clean


def _id(entry):
    text = str(entry["id"])
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", text):
        raise PortfolioError("An entry has no valid number.")
    return text


# ========== Search for spin-offs ================================================================================
# Looks for spin-offs that Yahoo doesn't mention and that aren't in the list in Portfolio.js.
#
# check_spin_offs(symbol, name, other, since)   everything that was found for one company
# mark_checked(keys)                  remembers findings the user has dealt with
# own_spins(), change_spins(request)  spin-offs added to the list in Portfolio.js, by the program or the user
#
# If a filing names the new company and Yahoo shows the jump in the price, "ready" holds the complete spin-off. Then
# Portfolio.js adds the new shares without asking. The number of shares comes from the filing and must fit the prices.
#
# Four checks. Portfolio.js adds more: the list, Yahoo's own hints, and the prices the user paid.
# - listings  Compares the prices at two exchanges. After a spin-off, Yahoo often lowers the old prices of one
#             listing but not of the other, so the relation between the two jumps.
# - memory    Remembers a price of each share. If Yahoo later gives another price for that same day, something
#             happened in between.
# - filing    A company that is split off and listed in the USA must register with the SEC, weeks before it
#             happens. Only used if the Windows environment variable SEC_CONTACT holds your email address.
# - news      Google News headlines with the company's name and a word for spin-off. They are only shown as links.
#
# The prices and the findings marked as checked are in Memory.json, see Shared.py.

KEEP_SPIN_SECONDS = 6 * 3600  # news and filings are asked for again after this time
FIRST_DAY = date(1970, 1, 1)
SMALLEST_JUMP = 1.04  # smaller changes can't be told from ordinary differences between two exchanges
SETTLED_DAYS = 5  # Yahoo sometimes corrects the prices of the last few days

SPIN_WORDS = re.compile(r"spin(?:ning|s)?[\s-]?(?:off|out)s?\b|spun[\s-]off|demerge[rs]?\b|abspalt|spaltet|scission", re.I)
# A spin-off of another kind: films, games, shoes
OTHER_MEANING = re.compile(r"\b(tv|series|film|movie|game|season|netflix|sneakers?|shoes?|podcast|xbox|show|anime|serie)\b", re.I)
REAL_PLAN = re.compile(
    r"complet|record date|distribut|(?:begin|start)s? trading|shareholder|stockholder|effective|approv|announc"
    r"|(?:to|will|plans?|intends?) (?:\w+ )?(?:spin|demerge|separate)|aktion|abschluss|beschlie|plant|scission de", re.I)

MEMORY_LISTS = ("changes", "checked", "spins", "refused")

_spin_lock = threading.Lock()
_spin_cache = {}


def check_spin_offs(symbol, name, other, since):
    """since = the first day of ownership as text. Returns {"found": [...], "failed": [...], "checked": [...]}."""
    first = date.fromisoformat(since)
    term = Shared.search_term(symbol, name)
    found, failed = [], []
    for title, work in (
        ("prices at a second exchange", lambda: _compare_listings(symbol, other, first) if other else []),
        ("remembered prices", lambda: _compare_memory(symbol)),
        ("US filings", lambda: _kept(("sec", term, first), lambda: _spins_from_sec(term, first))),
        ("news", lambda: _kept(("news", term, first), lambda: _spins_from_news(term, first))),
    ):
        try:
            found += work()
        except (OSError, ValueError, KeyError, TypeError, IndexError, ElementTree.ParseError,
                Yahoo_Finance.YahooError, PortfolioError):
            failed.append(title)
    if not Shared.SEC_CONTACT.strip():
        failed.append("US filings (SEC_CONTACT isn't set)")
    for one in found:
        one["key"] = "|".join([one["kind"], symbol, one["date"], one.get("title", "")[:80]])
    ready = []
    try:
        ready = _complete(symbol, other, first, [one for one in found if one["kind"] == "filing"])
    except (OSError, ValueError, KeyError, TypeError, IndexError, Yahoo_Finance.YahooError):
        pass  # the findings are still shown
    memory = _read_memory()
    ready = [{**one, "name": name} for one in ready if [name, one["child"]["symbol"]] not in memory["refused"]]
    return {"found": found, "failed": failed, "checked": memory["checked"], "ready": ready}


# ---- Spin-offs that are complete ----
NUMBER_WORDS = {word: number for number, word in enumerate(
    "one two three four five six seven eight nine ten eleven twelve".split(), 1)}
NUMBER_WORDS.update(fifteen=15, twenty=20, twentyfive=25)
RATIO_TEXT = re.compile(
    r"\b(%(n)s|\d+)(?: \(\d+\))? (?:ordinary |common )?shares? of (?:[\w.,&’' -]{0,80}?)(?:common stock|ordinary shares?)?[\w.,&’' -]{0,60}?"
    r"for (?:each|every) (?:(%(n)s|\d+)(?: \(\d+\))? )?(?:shares?|ordinary)" % {"n": "|".join(NUMBER_WORDS)}, re.I)


def ratio_in(text):
    """Find "one share of NewCo common stock for every three shares of OldCo" and return 1/3, or None."""
    text = re.sub(r"\s+", " ", re.sub(r"<[^>]*>|&#160;|&nbsp;", " ", text)).replace("twenty-five", "twentyfive")
    counts = {}
    for new, old in RATIO_TEXT.findall(text):
        numbers = [NUMBER_WORDS.get(word.lower()) or int(word) if word else 1 for word in (new, old)]
        if all(0 < number <= 100 for number in numbers):
            counts[tuple(numbers)] = counts.get(tuple(numbers), 0) + 1
    return max(counts, key=counts.get) if counts else None


def _complete(symbol, other, first, filings):
    ready = []
    for filing in filings:
        ticker = re.search(r"\(([A-Z][A-Z.-]{0,6})\b", filing["title"])
        if not ticker:
            continue
        ticker = ticker[1].replace(".", "-")
        for parent in filter(None, (symbol, other)):
            one = _with_event(parent, ticker, filing, first)
            if one:
                ready.append(one)
                break
    return ready


def _with_event(parent, ticker, filing, first):
    """Connect the new company with a jump in the price of the old one."""
    events = [(day, new / old) for day, new, old in Yahoo_Finance.get_splits(parent)
              if old >= 100 and 1.005 < new / old < 20 and _iso(day) > first.isoformat()
              and 0 <= (date.fromisoformat(_iso(day)) - date.fromisoformat(filing["date"])).days < 550]
    if not events:
        return None
    child, old = Yahoo_Finance.get_price_history(ticker), Yahoo_Finance.get_price_history(parent)
    if child["currency"] != old["currency"]:
        return None
    for day, factor in events:
        if not -10 <= day - child["days"][0] <= 45:  # the new shares begin to trade around the spin-off
            continue
        estimate = (factor - 1) * _price_then(old, day) / _price_then(child, day)
        numbers = _kept(("document", filing["document"]), lambda: [{"ratio": ratio_in(Shared.download(
            filing["document"], headers={"User-Agent": "Opulesco " + Shared.SEC_CONTACT.strip()})
            .decode("utf-8", "ignore"))}])[0]["ratio"]
        if not numbers:  # without the text, only ratios that can't be mixed up
            numbers = min(((1, n) for n in range(1, 6)), key=lambda x: abs(x[0] / x[1] / estimate - 1))
            most = 0.08
        else:
            most = 0.2  # the prices of the first day are only a rough measure
        if abs(numbers[0] / numbers[1] / estimate - 1) > most:
            continue
        found = [m for m in Yahoo_Finance.search_companies(ticker) if m["symbol"] == ticker]
        if not found:
            continue
        return {
            "date": _iso(day), "new": numbers[0], "old": numbers[1], "factor": round(factor, 4),
            "child": {"symbol": ticker, "name": found[0]["name"], "exchange": found[0]["exchange"]}}
    return None


def _price_then(history, day):
    """The real closing price of a day, before later splits and spin-offs."""
    i = next(i for i, d in enumerate(history["days"]) if d >= day)
    price = history["close"][i]
    for later, new, old in history["splits"]:
        if later > day:
            price *= new / old
    return price


# ---- Spin-offs added to the list ----
def own_spins():
    return {"spins": _read_memory()["spins"]}


def change_spins(request):
    """request = {"add": spin} or {"remove": {"name", "symbol"}}, symbol = that of the new company."""
    with _spin_lock:
        memory = _read_memory()
        if "add" in request:
            one, child = request["add"], request["add"]["child"]
            clean = {
                "name": str(one["name"])[:120], "date": date.fromisoformat(str(one["date"])).isoformat(),
                "new": float(one["new"]), "old": float(one["old"]), "factor": float(one["factor"]),
                "quiet": [str(x)[:20] for x in one.get("quiet") or []][:20], "auto": bool(one.get("auto")),
                "child": {key: str(child.get(key) or "")[:120] for key in ("symbol", "name", "exchange")}}
            if not (0 < clean["new"] <= 1000 and 0 < clean["old"] <= 1000 and 1 < clean["factor"] < 50
                    and re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", clean["child"]["symbol"]) and clean["name"]):
                raise ValueError
            key = [clean["name"], clean["child"]["symbol"]]
            memory["spins"] = [x for x in memory["spins"] if [x["name"], x["child"]["symbol"]] != key] + [clean]
            memory["refused"] = [x for x in memory["refused"] if x != key]
        else:
            key = [str(request["remove"]["name"]), str(request["remove"]["symbol"])]
            memory["spins"] = [x for x in memory["spins"] if [x["name"], x["child"]["symbol"]] != key]
            memory["refused"] = memory["refused"] + [key]  # so that it isn't added again by itself
        _write_memory(memory)
        return {"spins": memory["spins"]}


def mark_checked(keys):
    with _spin_lock:
        memory = _read_memory()
        memory["checked"] = list(dict.fromkeys(memory["checked"] + [str(key)[:300] for key in keys]))[-2000:]
        _write_memory(memory)
        return {"checked": memory["checked"]}


def forget_spin_offs():
    _spin_cache.clear()


def _kept(key, ask):
    entry = _spin_cache.get(key)
    if not entry or time.time() - entry[0] > KEEP_SPIN_SECONDS:
        entry = _spin_cache[key] = (time.time(), ask())
    return [dict(one) for one in entry[1]]


# ---- Two exchanges ----
def _compare_listings(symbol, other, first):
    """Compare month-end prices in euros. A jump that stays is a spin-off, a split or free shares."""
    own, second = Yahoo_Finance.get_monthly(symbol), Yahoo_Finance.get_monthly(other)
    rates = [Yahoo_Finance.get_monthly("EUR%s=X" % x["currency"])["close"] if x["currency"] != "EUR" else None
             for x in (own, second)]
    months, relation = [], []
    for month in sorted(own["close"]):
        if month < first.isoformat()[:7] or month not in second["close"]:
            continue
        values = []
        for one, rate in zip((own, second), rates):
            if rate is not None and month not in rate:
                break
            values.append(one["close"][month] / (rate[month] if rate is not None else 1))
        if len(values) == 2:
            months.append(month)
            relation.append(values[0] / values[1])
    return [
        {"kind": "listings", "date": months[i] + "-15", "factor": round(factor, 3), "other": other}
        for i, factor in jumps(relation)
    ]


def jumps(relation):
    """Return [(position, factor)] where the relation changes for good. factor is always above 1."""
    found = []
    for i in range(1, len(relation)):
        before, after = relation[max(0, i - 3):i], relation[i:i + 3]
        factor = median(after) / median(before)
        factor = max(factor, 1 / factor)
        # Months next to each other must agree, and a single new month needs a clearer jump
        needed = SMALLEST_JUMP if len(after) > 1 and len(before) > 1 else 1.07
        direct = max(relation[i] / relation[i - 1], relation[i - 1] / relation[i])
        if factor < needed or direct < 1 + (factor - 1) * 0.6:
            continue
        # 2, 3, 1.5 and the like: another number of shares in one American certificate
        if factor > 1.45 and abs(factor * 2 - round(factor * 2)) < 0.03 * factor:
            continue
        found.append((i, factor))
    return found


# ---- Prices remembered from earlier ----
def _compare_memory(symbol):
    history = Yahoo_Finance.get_price_history(symbol)
    days, close = history["days"], history["close"]
    with _spin_lock:
        memory = _read_memory()
        old = memory["prices"].get(symbol)
        if old and old["day"] in days:
            factor = old["close"] / close[days.index(old["day"])]
            for day, new, before in history["splits"]:  # Yahoo mentions these, so they are known
                if day > old["day"]:
                    factor /= new / before
            if abs(factor - 1) > 0.01:
                memory["changes"].append({
                    "symbol": symbol, "from": _iso(old["day"]), "date": date.today().isoformat(),
                    "factor": round(max(factor, 1 / factor), 3)})
        settled = [i for i, day in enumerate(days) if day <= days[-1] - SETTLED_DAYS]
        if settled:
            new = {"day": days[settled[-1]], "close": close[settled[-1]]}
            if new != old:
                memory["prices"][symbol] = new
                _write_memory(memory)
        return [
            {"kind": "memory", "date": x["date"], "from": x["from"], "factor": x["factor"]}
            for x in memory["changes"] if x["symbol"] == symbol
        ]


def _iso(day):
    return (FIRST_DAY + timedelta(days=day)).isoformat()


def _read_memory():
    content = Shared.memory("spin_offs")
    return {"prices": dict(content.get("prices") or {}), **{key: list(content.get(key) or []) for key in MEMORY_LISTS}}


def _write_memory(memory):
    Shared.memory("spin_offs").update(memory)
    Shared.save_memory()


# ---- US filings ----
def _spins_from_sec(term, first):
    contact = Shared.SEC_CONTACT.strip()
    if not contact:
        return []
    address = "https://efts.sec.gov/LATEST/search-index?" + urlencode(
        {"q": '"separation from %s"' % term, "forms": "10-12B"})
    for attempt in range(3):
        try:
            answer = json.loads(Shared.download(address, headers={"User-Agent": "Opulesco " + contact}))
            break
        except HTTPError as error:  # this search fails now and then
            if error.code < 500 or attempt == 2:
                raise
            time.sleep(1)
    companies = {}
    for hit in answer["hits"]["hits"]:
        filing = hit["_source"]
        # A filing comes up to a year before the spin-off
        if filing["file_date"] < (first - timedelta(days=365)).isoformat():
            continue
        company = re.sub(r"\s*\(CIK.*", "", filing["display_names"][0]).replace("  ", " ")
        number, name = hit["_id"].split(":", 1)
        document = "https://www.sec.gov/Archives/edgar/data/%d/%s/%s" % (
            int(filing["ciks"][0]), number.replace("-", ""), name)
        known = companies.get(company)
        # The first filing tells the date, the last one has the final numbers
        latest = max([(filing["file_date"], document)] + ([known["latest"]] if known else []))
        if known:
            known["latest"] = latest
        if not known or filing["file_date"] < known["date"]:
            companies[company] = {
                "kind": "filing", "date": filing["file_date"], "title": company, "latest": latest,
                "url": "https://www.sec.gov/cgi-bin/browse-edgar?" + urlencode(
                    {"action": "getcompany", "CIK": filing["ciks"][0], "type": "10-12B"})}
    for one in companies.values():
        one["document"] = one.pop("latest")[1]
    return list(companies.values())


# ---- News ----
def _spins_from_news(term, first):
    found, problem = {}, None
    for words, place in (
        ('intitle:"%s" (intitle:"spin-off" OR intitle:spinoff OR intitle:"spin off" OR intitle:demerger)',
         {"hl": "en-US", "gl": "US", "ceid": "US:en"}),
        ('intitle:"%s" (intitle:Abspaltung OR intitle:"Spin-off" OR intitle:abspalten)',
         {"hl": "de", "gl": "DE", "ceid": "DE:de"}),
    ):
        query = urlencode({"q": words % term + " after:%s" % first, **place})
        try:
            root = ElementTree.fromstring(Shared.download("https://news.google.com/rss/search?" + query))
        except (OSError, ElementTree.ParseError) as error:
            problem = error
            continue
        for item in root.iter("item"):
            source = (item.findtext("source") or "").strip()
            title = " ".join((item.findtext("title") or "").split())
            if source and title.endswith(" - " + source):
                title = title[: -len(source) - 3]
            url = item.findtext("link") or ""
            if not url.startswith("https://") or not is_about(term, title):
                continue
            try:
                published = parsedate_to_datetime(item.findtext("pubDate")).date().isoformat()
            except (TypeError, ValueError):
                continue
            found.setdefault(_plain(title)[:60], {
                "kind": "news", "date": published, "title": title[:300], "url": url, "source": source,
                "strong": bool(REAL_PLAN.search(title))})
    if problem and not found:
        raise problem
    return sorted(found.values(), key=lambda one: one["date"], reverse=True)[:40]


def is_about(term, title):
    return _plain(term) in _plain(title) and bool(SPIN_WORDS.search(title)) and not OTHER_MEANING.search(title)


def _plain(text):
    text = unicodedata.normalize("NFD", text).encode("ascii", "ignore").decode("ascii").lower()
    return re.sub(r"[^a-z0-9]+", "", text)
