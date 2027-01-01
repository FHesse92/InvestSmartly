"""Finds out which companies belong to a stock market index, from the member lists in Wikipedia.

find_largest(company)            returns the largest index that contains the company, "" if there is none
get_companies(index)             returns all members as [{"symbol", "name", "group", "country"}]
find_members(index, companies)   returns {"in": [symbols], "out": [symbols], "date": ..., "problem": ...}

companies = [{"symbol": ..., "name": ...}, ...]

Companies are recognised by their stock symbol, otherwise by their name. A company that
can't be checked with certainty appears neither in "in" nor in "out".
"""
import json
import re
import time
import unicodedata
from datetime import date
from urllib.parse import urlencode
from urllib.request import Request, urlopen

import News_Search

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"
TIMEOUT_SECONDS = 8
REST_SECONDS = 60  # after a failure, so that the chart doesn't wait again and again

# Name of the index: Wikipedia page, number of members
PAGES = {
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
HOME = {ending: index for index, endings in HOME_ENDINGS.items() for ending in endings}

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
MONTHS = "January|February|March|April|May|June|July|August|September|October|November|December"

# What exchanges add to a name: the kind of share, or its nominal value such as "DK-,10"
SHARE_KIND = re.compile(
    r"[\s.,]+(?:(?:dk|sk|nk|eo|dl|sf|ls|yn|hd)\s*-?[\d.,]+|(?:nam|namen|inh|vz|regs?|shs?|on)\.?(?:\s*[ab])?|(?:class|cl\.?) [a-c]"
    r"|(?:(?:un)?sponsored|spon\.?|unsp\.?)?\s*(?:adr|ads|gdr)s?)[\s.]*$", re.I)

_cache = {}  # (index, today) -> (rows, date of the list)
_failed = {}  # index -> time of the last failed attempt


def find_largest(company):
    """Return (index, sure): the largest known index that contains the company, "" if there is none.

    "sure" is False if a list couldn't be read, so that there may be another or a larger one.
    """
    ending = _ending(company)
    home = HOME.get(ending)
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


def get_companies(index):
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
    if index not in PAGES:
        return result
    try:
        rows, result["date"] = _member_list(index)
    except (OSError, ValueError, KeyError, TypeError):
        result["problem"] = "The member list in Wikipedia can't be reached right now."
        return result

    complete = len(rows) >= 0.8 * PAGES[index][1]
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
    return _key(company["symbol"].partition(".")[0]) in row["symbols"]


def _is_elsewhere(company, index):
    """Two companies can share a name, such as Merck in Germany and Merck in the USA.
    So a company that is in the main index of its own region isn't looked for in another region."""
    ending = _ending(company)
    main = "STOXX Europe 600" if ending in EXCHANGES else HOME.get(ending)
    if main not in PAGES or main == index or HOME.get(ending) == index:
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
    if key not in _cache:
        if time.time() < _failed.get(index, 0) + REST_SECONDS:
            raise OSError("The list couldn't be reached a moment ago.")
        address = WIKIPEDIA_URL + "?" + urlencode({
            "action": "parse", "format": "json", "formatversion": 2, "redirects": 1, "prop": "wikitext",
            "page": PAGES[index][0]})
        request = Request(address, headers={"User-Agent": News_Search.PROGRAM_NAME})
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as reply:
                text = json.loads(reply.read())["parse"]["wikitext"]
        except OSError:
            _failed[index] = time.time()
            raise
        _cache[key] = _read_list(text)
    return _cache[key]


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
            symbols.add(_key(candidate))
            symbols.add(_key(re.sub(r"\.[A-Z]{1,2}$", "", candidate)))  # ADS.DE -> ADS
    names = {plain_name("", name) for link in links[:2] for name in link if name}
    return {"symbols": symbols, "names": names, "text": line}


def _key(symbol):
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
    name = unicodedata.normalize("NFKD", News_Search.search_term(symbol, name))
    return re.sub(r"[^a-z0-9]", "", name.encode("ascii", "ignore").decode().lower())


def _newest_date(text):
    """The latest date mentioned above the list, such as '22 September 2025'."""
    found = []
    for year, month, day in re.findall(r"\b(20\d\d)[|-](\d\d?)(?:[|-](\d\d?))?\b", text):
        found.append((int(year), int(month), int(day or 0)))
    for pattern in (r"(?P<d>\d\d?) (?P<m>%s) (?P<y>20\d\d)", r"(?P<m>%s) (?P<d>\d\d?), (?P<y>20\d\d)",
                    r"(?P<m>%s) (?P<y>20\d\d)"):
        for match in re.finditer(pattern % MONTHS, text):
            parts = match.groupdict()
            month = MONTHS.split("|").index(parts["m"]) + 1
            found.append((int(parts["y"]), month, int(parts.get("d") or 0)))
    today = date.today()
    found = [d for d in found if 1 <= d[1] <= 12 and d <= (today.year, today.month, today.day)]
    if not found:
        return ""
    year, month, _ = max(found)
    return "%s %d" % (MONTHS.split("|")[month - 1], year)
