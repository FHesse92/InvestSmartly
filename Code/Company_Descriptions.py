"""Finds a one-line description of companies in Wikipedia.

describe(companies)   returns {symbol: {"text": description, "url": Wikipedia page}},
                      with None if there is no certain match
get_profile(company)  returns a longer text about the business, "" if there is none

companies = [{"symbol": ..., "name": ...}, ...]

An article only counts if its title is the company's name and Wikipedia
describes it as a business. So "Apple" the fruit is never shown.
"""
import json
import re
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

import News_Search

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"
PAGE_URL = "https://en.wikipedia.org/wiki/"
TIMEOUT_SECONDS = 8
MAX_COMPANIES = 20  # Wikipedia shortens at most 20 articles at once
MAX_LETTERS = 180

BUSINESS = re.compile(
    r"\b(compan(y|ies)|corporation|conglomerate|manufacturer|producer|supplier|service provider|retailer|"
    r"bank|banking|institution|insurer|reinsurer|airline|automaker|brewer|brewery|distributor|operator|developer|publisher|"
    r"firm|business|group|utility|contractor|trust|brokerage|enterprise|subsidiary)\b", re.I)

PROFILE_LETTERS = 1200
PRODUCTS = re.compile(r"^[ \t]*\|[ \t]*(products|services|divisions)[ \t]*=(.*?)(?=^[ \t]*\|[ \t]*\w+[ \t]*=|^\}\}|\Z)",
                      re.M | re.S | re.I)

_cache = {}  # symbol -> description and page, or None if there is none


def describe(companies):
    """Return short descriptions. If Wikipedia can't be reached, the new companies are missing."""
    companies = companies[:MAX_COMPANIES]
    new = [company for company in companies if company["symbol"] not in _cache]
    if new:
        try:
            _look_up(new)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # descriptions are an extra: the search works without them
    return {c["symbol"]: _cache[c["symbol"]] for c in companies if c["symbol"] in _cache}


def get_profile(company):
    """The products named in Wikipedia's fact box, and the introduction of the article."""
    found = describe([company]).get(company["symbol"])
    if not found:
        return ""
    title = unquote(found["url"][len(PAGE_URL):]).replace("_", " ")
    try:
        page = _ask([title], prop="extracts|revisions", exintro=1, explaintext=1,
                    rvprop="content", rvslots="main", rvsection=0).get(title, {})
        box = page["revisions"][0]["slots"]["main"]["content"] if page.get("revisions") else ""
    except (OSError, ValueError, KeyError, TypeError):
        return found["text"]
    lines = [name.capitalize() + ": " + _plain_list(text) for name, text in PRODUCTS.findall(box) if _plain_list(text)]
    return "\n".join(lines + [" ".join(page.get("extract", "").split())])[:PROFILE_LETTERS]


def _plain_list(text):
    """{{ubl|[[Life insurance]]|[[Mortgage loan]]s}} becomes Life insurance, Mortgage loans."""
    text = re.sub(r"<!--.*?-->|<ref[^>/]*/>|<ref.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", text)
    text = re.sub(r"\{\{\s*[\w ]+|\}\}|<[^>]*>", "|", text)
    return ", ".join(part.strip() for part in re.split(r"[|*\n]", text) if re.search(r"\w", part) and "=" not in part)


def _look_up(companies):
    titles = {company["symbol"]: _possible_titles(company) for company in companies}
    every = list(dict.fromkeys(title for some in titles.values() for title in some))
    pages = {}
    for i in range(0, len(every), 50):  # Wikipedia accepts 50 titles at once
        pages.update(_ask(every[i:i + 50], prop="description|pageprops", ppprop="disambiguation"))

    chosen = {}
    for symbol, some in titles.items():
        matches = [pages[title] for title in some if title in pages]
        chosen[symbol] = next((page["title"] for page in matches if _is_business(page)), None)
    articles = list(dict.fromkeys(title for title in chosen.values() if title))
    texts = _ask(articles, prop="extracts|description", exintro=1, explaintext=1, exsentences=2,
                 exlimit=20) if articles else {}
    for symbol, title in chosen.items():
        _cache[symbol] = {
            "text": _shorten(texts[title]),
            "url": PAGE_URL + quote(title.replace(" ", "_"), safe="()_,.-"),
        } if title in texts else None


def _possible_titles(company):
    """Names under which the article may be found, the most exact first."""
    name = " ".join(re.sub(r"[|#<>\[\]{}]", " ", str(company["name"])).split())
    without_dots = re.sub(r"\b(?:[A-Za-z]\.){2,}", lambda form: form.group().replace(".", ""), name)  # S.A. -> SA
    without_dots = re.sub(r"\s+A/S$|,?\s+Société\b.*$", "", without_dots)
    short = News_Search.search_term(company["symbol"], without_dots)
    return [t for t in dict.fromkeys((name, " ".join(name.replace(",", " ").split()), short, short + " (company)")) if t]


def _is_business(page):
    return "disambiguation" not in page.get("pageprops", {}) and bool(BUSINESS.search(page.get("description", "")))


def _ask(titles, **options):
    """Return {asked title: page}, following Wikipedia's redirects."""
    address = WIKIPEDIA_URL + "?" + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
        "titles": "|".join(titles), **options})
    with urlopen(Request(address, headers={"User-Agent": News_Search.PROGRAM_NAME}), timeout=TIMEOUT_SECONDS) as reply:
        answer = json.loads(reply.read())["query"]
    pages = {page["title"]: page for page in answer.get("pages", []) if not page.get("missing")}
    leads_to = {step["from"]: step["to"] for key in ("normalized", "redirects") for step in answer.get(key, [])}
    found = {}
    for title in titles:
        target = title
        for _ in range(3):
            target = leads_to.get(target, target)
        if target in pages:
            found[title] = pages[target]
    return found


def _shorten(page):
    """Turn 'X plc (...) is a British oil company, based in ...' into 'British oil company, based in ...'."""
    text, before = page.get("extract", ""), None
    while text != before:  # brackets can stand inside brackets
        before, text = text, re.sub(r"\s*[(\[][^()\[\]]*[)\]]", "", text)
    text = " ".join(text.split())
    start = re.search(r"\b(?:is|was) (?:an? |the |one of )?", text)
    if start:
        text = text[start.end():]
        if start.group().endswith(("the ", "one of ")):
            text = start.group().split(" ", 1)[1] + text
        first, _, second = re.sub(r"(?<=[a-z0-9)]{2})\. (?=[A-Z])", "\n", text).partition("\n")
        text = first.rstrip(".")
        # "German multinational company" says too little: add the next sentence
        core = re.split(r",? (?:headquartered|based|founded|incorporated)\b", text)
        if len(core[0].split()) <= 4 and " that " not in text and second.startswith("It "):
            text = core[0] + ". " + second.rstrip(".")
    else:
        text = page.get("description", "")
    if len(text) > MAX_LETTERS:
        text = text[:MAX_LETTERS].rsplit(" ", 1)[0].rstrip(",;") + "…"
    return text[:1].upper() + text[1:]
