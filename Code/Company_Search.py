"""The left side of the window, "Select companies". It is the same on every tab.

find                    understands what is typed into the search field
ask_ai_for_companies    suggestions of the AI, for everything that can't be looked up
describe                one-line descriptions from Wikipedia
get_areas               revenue by business area, for the pie charts
compare_businesses      how much the business of a company matches that of another

Each part below explains how it works.
"""
import json
import re
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date
from urllib.parse import quote, unquote, urlencode
from urllib.request import Request, urlopen

import Fundamentals
import Shared
import Yahoo_Finance

# ========== What is typed into the search field =================================================================
# Understands what is typed into the search field and finds the companies meant.
#
# find(request, company)   returns {"kind": ..., "companies": [...], ...}
# place_of(request)        returns the country or region named in a request, or None
#
# "names"  the request is a company name:             "Allianz"
# "list"   competitors, an industry, a country or
#          several names:                             "competitors of Trane", "German car makers",
#                                                     "BMW, Audi and Volvo"
# "ai"     anything else, for the AI to answer:       "companies that profit from an ageing population"
#
# The first two need no AI. Industries and countries are looked up in the index lists.

LONGEST_LIST = 40  # only the largest companies are shown
FEW = 3  # with fewer companies, the AI is asked for more
LONGEST_NAME = 6  # words

# ---- Competitors ----
COMPETITORS = r"(?:competitors?|competition|rivals?|peers?|konkurrent(?:en)?|wettbewerber|konkurrenz)"
FIRMS = r"(?:companies|company|firms?|businesses|stocks|shares|unternehmen|firmen|aktien)"
PATTERNS = (
    re.compile(COMPETITORS + r"\b(?:\s+" + FIRMS + r")?\s+(?:to|of|for|von|zu|f\u00fcr)\s+(?P<name>.+)", re.I),
    re.compile(r"\b(?:similar|comparable|\u00e4hnlich\w*)\b(?:\s+" + FIRMS + r")?\s+(?:to|zu|wie)\s+(?P<name>.+)", re.I),
    re.compile(r"\b(?:compet\w*\s+(?:with|against)|alternatives?\s+to|" + FIRMS + r"\s+(?:like|wie))\s+(?P<name>.+)", re.I),
    re.compile(r"^(?P<name>.*?)(?:['\u2019]s?)?\s*\b" + COMPETITORS + r"(?:\s+" + FIRMS + r")?$", re.I),
)
THIS_COMPANY = re.compile(r"^(?:|it|its|their|them|this|this company|the company|me|my|all|the)$", re.I)
CONDITION = re.compile(r"\s(?:in|from|with|without|that|which|who|under|over|but|only|or|aus|mit)\s", re.I)

# ---- Words that don't change what is searched ----
START = re.compile(
    r"^(?:please\s+|can you\s+|could you\s+|i (?:want|need|would like)(?: to)?\s+|i'm looking for\s+|bitte\s+)*"
    r"(?:(?:search|look|looking)(?:\s+for)?|find|show|list|give|get|see|name|suche(?:\s+nach)?|finde|zeige?|what are|which are|who are|"
    r"which|what|who|welche|wer)?\s+(?:me\s+|us\s+|mir\s+)?(?:some\s+|all\s+|the\s+|a list of\s+|alle\s+)*", re.I)
FILLERS = set("""a an the of in from for and or to is are be with by on at all any some me us my its it
    company companies firm firms business businesses corporation corporations group groups stock stocks share shares
    listed public publicly traded quoted industry industries sector sectors field branch market markets area space
    maker makers manufacturer manufacturers producer producers provider providers supplier suppliers operator operators
    seller sellers chain chains brand brands player players giant giants name names based headquartered located
    operating active working largest biggest big large major leading top main important best known famous
    there do does exist can could you i we our your please want need which what who that have has other more good
    gibt es in welche welcher
    der die das den dem des aus im von und oder mit unternehmen firmen firma aktien branche industrie sektor
    hersteller gr\u00f6\u00dften gro\u00dfe grosse alle""".split())
GENERIC = re.compile(r"\b(?:" + FIRMS + r"|industr\w+|sectors?|makers?|manufacturers?|producers?|hersteller|branche|"
                     r"largest|biggest|leading|top|in|from|aus)\b", re.I)

# ---- Industries ----
# words in the request | Yahoo's industries | sectors in the Canadian and Australian lists
# The first fitting line counts and its words are taken out, so special meanings stand before general ones.
TOPICS = [tuple(part.strip() for part in line.split(" # ")) for line in r"""
re-?insur\w* # ^insurance.*reinsurance # Financ
health insur\w*|health plans? # ^healthcare plans # Health|Financ
insurance brokers? # ^insurance brokers # Financ
life insur\w* # ^insurance.*life # Financ
(?:car |auto |property )?insur(?:ance|er|ers)|versicher\w* # ^insurance(?! brokers) # Financ
invest\w* bank\w* # ^capital markets # Financ
(?:asset|wealth|fund) manage\w*|asset managers? # ^asset management # Financ
stock exchanges?|exchange operators? # ^financial data # Financ
payments?|credit cards? # ^credit services # Financ|Tech
banks?|banking|banken # ^banks # Financ
financials?|financial services|finance # ^(?:banks|insurance|asset manag|capital markets|financial|credit) # Financ
(?:car|auto|automotive|vehicle) (?:parts|components|suppl\w*)|autozulieferer # ^auto parts # Discretionary
car dealers?|auto dealers? # ^auto.*dealer # Discretionary
(?:electric )?(?:car|auto|automobile|vehicle) ?(?:makers?|manufacturers?|brands?|companies|producers?)|auto(?:maker|bauer)s?|autohersteller # ^auto manufacturers # Discretionary
automotive|automobiles?|autos?|autoindustrie|cars? # ^auto (?:manufacturers|parts) # Discretionary
semiconductors?|(?:computer )?(?:micro)?chips?|chip ?makers?|halbleiter # ^semiconductor # Tech
it services|information technology|consulting # ^(?:information technology|consulting) # Tech|Industr
video ?games?|gaming # ^electronic gaming # Commun
social media|internet # ^internet content # Commun
online (?:retail\w*|shops?|shopping)|e-?commerce # ^internet retail # Discretionary
software # ^software # Tech
technology|tech # ^(?:software|semiconductor|information technology|internet content|computer|consumer electronics|communication equip|electronic comp) # Tech|Commun
medical (?:devices?|technology|equipment|instruments?)|med ?tech|medizintechnik # ^medical (?:devices|instruments) # Health
bio ?tech\w* # ^biotechnology # Health
pharma\w*|drug ?(?:makers?|companies|manufacturers?)|drugs?|medicines? # ^drug manufacturers # Health
hospitals? # ^medical care # Health
health ?care|health|gesundheit\w* # ^(?:drug|biotech|medical|health|diagnostic|pharmaceutical) # Health
solar\w* # ^solar # .
renewables?|renewable (?:energy|power)|wind (?:power|energy) # renewable|^solar # Energy|Utilit|Tech
utilit\w*|electricity|power (?:companies|suppliers?|producers?)|versorger|stromversorger # ^utilities # Utilit|Energy
oil and gas|oil & gas|oil|petroleum|natural gas|gas # ^oil # Energy|Utilit
coal # coal # Energy|Material
uranium|nuclear # ^uranium # Energy
energy|energie # ^(?:oil|utilities|solar|uranium) # Energy|Utilit
gold(?: min\w+)? # ^gold # Material
silver(?: min\w+)? # ^silver|^other precious # Material
copper(?: min\w+)? # ^copper # Material
mining|miners?|bergbau # ^(?:gold|silver|copper|other industrial metals|other precious|coking coal|uranium|thermal coal) # Material|Energy
steel\w*|stahl # ^steel # Material
alumini?um # ^aluminum # Material
metals? # ^(?:steel|aluminum|copper|other industrial metals|metal) # Material
chemicals?|chemistry|chemie # ^(?:chemicals|specialty chemicals) # Material
fertili[sz]ers? # ^agricultural inputs # Material
paper|forest\w*|timber # ^(?:paper|lumber) # Material
packaging # ^packaging # Material|Discretionary
air ?condition\w*|heating|hvac|cooling|building products? # ^building products # Industr
building materials?|cement # ^building materials # Material|Industr
home ?builders?|house ?builders? # ^residential construction # Discretionary
construction|bauunternehmen|infrastructure # ^(?:engineering & construction|infrastructure) # Industr
real estate|property|properties|immobilien|reits? # ^(?:reit|real estate) # Real Estate
telecom\w*|mobile (?:phone|network)\w*|phone companies # ^telecom # Commun
brewer\w*|breweries|beer # brewers # Staples
wines?|spirits|distiller\w* # wineries # Staples
soft drinks? # non-alcoholic # Staples
beverages?|drinks? # ^beverages # Staples
tobacco|cigarettes? # ^tobacco # Staples
chocolate|sweets|confection\w* # ^confectioners # Staples
food|lebensmittel # ^(?:packaged foods|confectioners|farm products) # Staples
cosmetics?|beauty|household(?: products?| goods)? # ^household # Staples
supermarkets?|grocer\w*|food retail\w* # ^(?:grocery|discount) # Staples
luxury(?: goods)?|luxus\w* # ^luxury # Discretionary
shoes?|sneakers?|footwear # ^footwear # Discretionary
sportswear|sporting goods # ^(?:footwear|leisure|apparel manuf) # Discretionary
fashion|clothing|clothes|apparel|mode # ^(?:apparel|luxury|footwear|textile) # Discretionary
retail\w*|einzelhandel # retail|^(?:department|discount|grocery|home improvement) # Discretionary|Staples
restaurants?|fast food # ^restaurants # Discretionary
hotels? # ^lodging # Discretionary
casinos?|gambling|betting # ^(?:gambling|resorts) # Discretionary
airlines?|fluggesellschaften # ^airlines # Industr
airports?|flugh\u00e4fen # ^airports # Industr
travel|tourism # ^(?:travel|lodging|airlines|resorts) # Discretionary|Industr
railways?|railroads?|rail # ^railroads # Industr
trucks?|heavy machinery # ^farm & heavy # Industr
trucking # ^trucking # Industr
shipping|marine # ^marine # Industr
logistics?|freight|parcels?|logistik # ^(?:integrated freight|trucking) # Industr
aerospace and defen[cs]e|aerospace|defen[cs]e|arms|weapons|aircraft|r\u00fcstung\w* # ^aerospace # Industr
waste|recycling # ^waste # Industr
machinery|mechanical engineering|industrials?|robot\w*|automation|maschinenbau # ^(?:specialty industrial|farm & heavy|electrical equipment|industrial|tools|conglomerates) # Industr
media|entertainment|streaming|films?|movies? # ^(?:entertainment|broadcasting|publishing) # Commun
advertis\w* # ^advertising # Commun
education # ^education # Discretionary
water # regulated water # Utilit
""".strip().splitlines()]
TOPICS = [(re.compile(r"\b(?:" + words + r")\b", re.I), pattern, sectors) for words, pattern, sectors in TOPICS]

# ---- Countries and regions ----
# words | name | endings of the symbols | lists | country in the STOXX list
COUNTRIES = [tuple(part.strip() for part in line.split("#")) for line in r"""
german\w*|deutschland|deutscher?|deutschen # Germany # DE # STOXX Europe 600, MDAX # Germany
french|france|frankreich # France # PA # STOXX Europe 600 # France
united kingdom|uk|british|britain|great britain|english|england # United Kingdom # L # STOXX Europe 600 # United Kingdom
swiss|switzerland|schweiz\w* # Switzerland # SW # STOXX Europe 600 # Switzerland
italian|italy|italien # Italy # MI # STOXX Europe 600 # Italy
spanish|spain|spanien # Spain # MC # STOXX Europe 600 # Spain
dutch|netherlands|holland|niederlande # Netherlands # AS # STOXX Europe 600 # Netherlands
belgian|belgium|belgien # Belgium # BR # STOXX Europe 600 # Belgium
austrian?|\u00f6sterreich\w* # Austria # VI # STOXX Europe 600 # Austria
swedish|sweden|schweden # Sweden # ST # STOXX Europe 600 # Sweden
danish|denmark|d\u00e4nemark # Denmark # CO # STOXX Europe 600 # Denmark
norwegian|norway|norwegen # Norway # OL # STOXX Europe 600 # Norway
finnish|finland|finnland # Finland # HE # STOXX Europe 600 # Finland
irish|ireland|irland # Ireland # IR L # STOXX Europe 600 # Ireland
portuguese|portugal # Portugal # LS # STOXX Europe 600 # Portugal
polish|poland|polen # Poland # WA # STOXX Europe 600 # Poland
greek|greece|griechenland # Greece # AT # STOXX Europe 600 # Greece
united states|usa|us|american?|amerikanische\w* # USA # US # S&P 500 #
canadian|canada|kanada # Canada # TO V NE # S&P/TSX Composite #
japanese|japan # Japan # T # Nikkei 225 #
australian?|australien # Australia # AX # S&P/ASX 200 #
indian?|indien # India # NS BO # Nifty 50 #
chinese|china|hong ?kong # China and Hong Kong # HK SS SZ # Hang Seng #
south korean?|korean?|s\u00fcdkorea # South Korea # KS KQ # #
taiwan\w* # Taiwan # TW TWO # #
brazil\w*|brasilien # Brazil # SA # #
mexican|mexico # Mexico # MX # #
singapore\w* # Singapore # SI # #
south africa\w* # South Africa # JO # #
new zealand # New Zealand # NZ # #
israeli?|israel # Israel # TA # #
""".strip().splitlines()]
COUNTRIES = [
    {"words": words, "name": name, "endings": set(endings.split()),
     "lists": [entry.strip() for entry in lists.split(",") if entry.strip()], "countries": {country} if country else set()}
    for words, name, endings, lists, country in COUNTRIES]
REGIONS = {
    "Europe": (r"europ\w*", {c["name"] for c in COUNTRIES if c["countries"]}),
    "Scandinavia": (r"scandinavian?|nordics?|skandinavi\w*", {"Sweden", "Denmark", "Norway", "Finland"}),
    "North America": (r"north american?|nordamerika", {"USA", "Canada"}),
    "Asia Pacific": (r"asia[- ]pacific", {"Japan", "China and Hong Kong", "India", "Australia", "South Korea", "Taiwan", "Singapore", "New Zealand"}),
    "Asia": (r"asian?|asien|asiatische\w*", {"Japan", "China and Hong Kong", "India", "South Korea", "Taiwan", "Singapore"}),
}


def _region(name, words, members):
    parts = [c for c in COUNTRIES if c["name"] in members]
    return {"words": words, "name": name, "endings": set().union(*(c["endings"] for c in parts)),
            "lists": list(dict.fromkeys(entry for c in parts for entry in c["lists"] if entry != "MDAX")),
            "countries": set().union(*(c["countries"] for c in parts))}


PLACES = [_region(name, *entry) for name, entry in REGIONS.items()] + COUNTRIES


def find(request, company):
    """Return the companies meant by a request.

    request   what the user typed
    company   the first selected company, {"symbol": ..., "name": ..., "industry": ...} or {}
    """
    request = checked(request)
    plain = START.sub("", _tidy(request), count=1).strip(" .?!\"'") or request
    result = {"kind": "ai", "companies": [], "title": "", "unchecked": 0, "total": 0, "missing": []}

    asked = _competitors_of(plain, company)
    if asked:
        target, place = asked
        found = find_same_industry(target["symbol"], target["name"], target.get("industry", ""), place)
        if found["companies"]:
            title = "Competitors of %s%s, all from the same industry (%s)" % (
                target["name"], _in(place), found["industry"])
            result.update(_with_sizes(found, target), kind="list", title=title)
        return result
    if any(pattern.search(plain) for pattern in PATTERNS):
        return result  # competitors with a condition that the lists don't know

    topics, place, rest = _read_request(plain)
    short = len(plain.split()) <= LONGEST_NAME
    if (topics or place) and not rest:
        names = _names(plain, exact=True) if short and len(plain.split()) > 1 and not GENERIC.search(plain) else []
        if names:
            return dict(result, kind="names", companies=names)
        found = find_topic([t[1] for t in topics], [t[2] for t in topics], place)
        if found["companies"]:
            what = " and ".join(t[0] for t in topics)
            title = "\u201c%s\u201d%s" % (what, _in(place)) if what else place["name"]
            result.update(_with_sizes(found), kind="list", title=title)
        return result

    names = _names(plain) if short else []
    if names:
        return dict(result, kind="names", companies=names)
    several = [part.strip(" .") for part in re.split(r"\s*[,;/&+]\s*|\s+(?:and|und|vs\.?|versus|or|oder)\s+", plain)]
    several = [part for part in several if part]
    if 2 <= len(several) <= 12 and all(len(part.split()) <= 4 for part in several):
        matches = [(part, Yahoo_Finance.find_company(part)) for part in several]
        listed = {match["symbol"]: match for _, match in matches if match}
        if len(listed) >= 2:
            missing = [part for part, match in matches if not match]
            result.update(_with_sizes({"companies": list(listed.values())}, keep_order=True),
                          kind="list", title="Your companies", named=True, missing=missing)
    return result


def place_of(request):
    """The country or region named in a request, or None."""
    request = _tidy(request)
    if any(pattern.search(request) for pattern in PATTERNS):
        return _take_place(request)[1]  # "companies like Bank of America" isn't about a country
    return _read_request(request)[1]


def is_in(company, place):
    """Tell by the stock exchange whether a company belongs to a country or region."""
    symbol = company["symbol"]
    return (symbol.rpartition(".")[2] if "." in symbol else "US") in place["endings"]


def _tidy(request):
    request = re.sub(r"\bU\.S\.A?\.?", "USA", request)
    return re.sub(r"\bIT\b", "information technology", request)


def _in(place):
    return " from " + place["name"] if place else ""


def _read_request(text):
    """Return the industries, the place and the words that weren't understood."""
    place, topics = None, []
    for entry in PLACES:
        text, count = re.subn(r"\b(?:" + entry["words"] + r")\b", " ", text, flags=re.I)
        if count and place:
            place = _region(place["name"] + " and " + entry["name"], "", set())
            both = [p for p in PLACES if p["name"] in place["name"].split(" and ")]
            for key in ("endings", "countries"):
                place[key] = set().union(*(p[key] for p in both))
            place["lists"] = list(dict.fromkeys(name for p in both for name in p["lists"]))
        elif count:
            place = entry
    for words, pattern, sectors in TOPICS:
        match = words.search(text)
        if match:
            topics.append((match.group().lower(), pattern, sectors))
            text = words.sub(" ", text)
    rest = [word for word in re.findall(r"[^\W_]+", text.lower()) if word not in FILLERS]
    return topics, place, rest


def _take_place(text):
    """Take the place out of a request for competitors: "rivals of Allianz in Asia", "European rivals of Allianz".

    Return the rest of the text, the place, and whether there was more than one.
    """
    place, count = None, 0
    for entry in PLACES:
        text, found = re.subn(
            r"\s+(?:(?:based\s+)?(?:in|from)|aus)\s+(?:the\s+)?(?:%s)\b|\b(?:%s)\s+(?=%s\b|similar\b|%s\b)"
            % (entry["words"], entry["words"], COMPETITORS, FIRMS), " ", text, flags=re.I)
        if found:
            place, count = entry, count + 1
    return text, place, count > 1


def _competitors_of(text, company):
    """Return (company, place) if competitors are wanted and the lists can find them, otherwise None."""
    text, place, several = _take_place(text)
    if several:
        return None
    text = text.strip()
    match = next(filter(None, (pattern.search(text) for pattern in PATTERNS)), None)
    if not match:
        return None
    name = match.group("name").strip(" .?!\"'")
    if THIS_COMPANY.match(name):
        if not company.get("symbol"):
            raise SearchError("Whose competitors? Add the name, for example: competitors of Trane")
        return company, place
    if company.get("symbol"):
        shown, asked = (Shared.plain_name(s, n) for s, n in ((company["symbol"], company["name"]), ("", name)))
        if asked and (asked == shown or name.lower() == company["name"].lower()):
            return company, place
    if CONDITION.search(" " + name + " "):
        return None
    target = Yahoo_Finance.find_company(name)
    return (target, place) if target else None


def _names(text, exact=False):
    """Companies whose name fits the text. exact: the text must be the whole name."""
    found = Yahoo_Finance.search_companies(text)
    fitting = Yahoo_Finance.with_name(text, found)
    if exact:
        words = Yahoo_Finance.key_words(text)
        fitting = [match for match in fitting if Yahoo_Finance.key_words(match["name"]) == words]
    return found if fitting else []


def _with_sizes(found, target=None, keep_order=False):
    """Add market values. Without a company to compare with, the largest come first."""
    companies, size = add_sizes(found["companies"], target["symbol"] if target else "")
    answer = {"unchecked": found.get("unchecked", 0), "total": len(companies)}
    if target:
        answer["base"] = dict(target, size=size)
    elif not keep_order:
        companies.sort(key=lambda company: -(company.get("size") or 0))
        companies = companies[:LONGEST_LIST]
    answer["companies"] = companies
    return answer


# ========== Suggestions of the AI ===============================================================================
# Asks the AI on this computer for companies that fit a request.
#
# ask_ai_for_companies(request, company, known, base)   for everything that find() can't look up itself
#
# The AI only suggests names. Each one is then looked up on Yahoo Finance, and
# names without a listed share (private or invented companies) are left out.

COMPETITOR_INSTRUCTIONS = """You help an investor find listed companies to compare.
Answer the request with up to 12 companies, the closest matches first.
Rules:
- Follow every condition in the request, such as country, industry or product.
- If the request is only a company name, maybe misspelled, name that company.
- For competitors, name companies that sell the same kind of products or services.
- Only companies whose own shares trade on a stock exchange today, from any country.
- No private companies, no subsidiaries. For competitors, leave out the company asked about.
- "name" is the full company name, "ticker" its symbol on its home stock exchange.
- Only name companies you are sure about. Fewer is better than wrong.
- If companies are listed as already found, name others.
Reply in JSON."""

# The form the AI's answer must have
COMPETITOR_FORMAT = {
    "type": "object",
    "properties": {
        "companies": {
            "type": "array",
            "maxItems": 12,
            "items": {
                "type": "object",
                "properties": {"name": {"type": "string"}, "ticker": {"type": "string"}},
                "required": ["name", "ticker"],
            },
        }
    },
    "required": ["companies"],
}


class SearchError(Exception):
    """A problem with the search, in words that can be shown to the user."""


def ask_ai_for_companies(request, company="", known=(), base=""):
    """Return listed companies that the AI suggests.

    known   names that were already found
    base    symbol of the company whose market value the others are compared with
    """
    suggestions = _ask_for_names(checked(request), company[:100], known)
    with ThreadPoolExecutor(max_workers=4) as pool:
        listed = list(pool.map(lambda s: Yahoo_Finance.find_company(s["name"], s["ticker"]), suggestions))

    found = {match["symbol"]: match for match in listed if match}
    not_listed = [s["name"] for s, match in zip(suggestions, listed) if not match]
    place, elsewhere = place_of(request), []
    if place:  # a small AI often mixes up countries, so the stock exchange decides
        elsewhere = [match["name"] for match in found.values() if not is_in(match, place)]
        found = {symbol: match for symbol, match in found.items() if is_in(match, place)}
    companies, size = add_sizes(list(found.values()), base)
    return {"companies": companies, "not_listed": not_listed, "elsewhere": elsewhere,
            "place": place["name"] if place else "", "base_size": size}


def checked(request):
    if not request.strip():
        raise SearchError("Type what you are looking for first.")
    return " ".join(request.split())[:300]


def _ask_for_names(request, company, known):
    """Return the AI's suggestions as a list of names and tickers."""
    question = "Request: " + request
    if company:
        question += "\nCompany currently shown: " + company
    if known:
        question += "\nAlready found: " + ", ".join(str(name)[:60] for name in known[:40])
    answer = Shared.ask_ai(COMPETITOR_INSTRUCTIONS, question, COMPETITOR_FORMAT)
    try:
        return [
            {"name": c["name"].strip(), "ticker": c["ticker"].strip()}
            for c in answer["companies"] if c["name"].strip()
        ]
    except (KeyError, TypeError, AttributeError):
        raise Shared.AIError("The AI gave an unusable answer. Try again or word it differently.")


# ========== Companies of the same industry ======================================================================
# Finds companies of the same industry in the large stock market indexes, without any AI.
#
# find_same_industry(symbol, name, industry, place)   returns listed companies, the closest matches first
# find_topic(patterns, sectors, place)                returns the companies of an industry, a country or both
#
# 1. The member lists of the STOXX Europe 600, S&P 500 and Nikkei 225 (from Wikipedia) name a broad
#    group for each company, such as "Insurance". INDEX_GROUPS says which of them fit an industry.
# 2. Yahoo names the exact industry of each candidate. Only the same industry or the same family
#    stays, for example "Insurance—Life" for "Insurance—Diversified".

WORKERS = 10

# Yahoo's industry | groups in Europe | in the USA | in Japan (the first fitting line counts)
INDEX_GROUPS = [line.split(" # ") for line in """
insurance # insurance # insurance|multi-sector # insurance
bank|mortgage # banks # banks|mortgage # banking
credit services # financial|industrial # payment|consumer finance # financial
asset management|capital markets|financial|shell comp # financial # asset manage|investment bank|exchanges|financ # securities|financial
auto.*dealer # retail|automob # automotive retail # retail
auto|recreational vehicle # automob # automo|motorcycle # automotive|rubber
building|engineering & construction|infrastructure # construction|industrial # building|construction # construction|glass|machinery
aerospace # industrial # aerospace # shipbuilding|machinery
semiconductor # technology # semiconductor # electric mach|precision
software|information technology|internet content|gaming # technology|media # software|it consult|internet|interactive|data process # services|communications
computer|electronic|communication equip|scientific|solar|consumer elec # technology|industrial # technology hard|electronic|communications equip|semiconductor # electric mach|precision
drug|biotech|medical|health|diagnostic|pharmaceutical retail # healthcare|personal care # pharma|biotech|health|life sci|managed|drug retail # pharma|precision
oil|coal|uranium # energy # oil|gas|coal # petroleum|mining
utilit # utilit # utilit|electric|power|water # electric power|gas
reit|real estate # real estate # reit|real estate # real estate
telecom # telecom # telecom|wireless|integrated # communications
chemical|agricultural inputs # chemicals # chemical|gases|fertili # chemicals
steel|alumin|copper|gold|silver|metal|mining|paper|lumber # basic|industrial # steel|alumin|copper|gold|metal|paper # steel|metals|pulp|mining
packaging # industrial|basic # packag|container # glass|other manu|pulp
beverage|tobacco|packaged food|confection|farm products # food # brew|drink|distill|tobacco|food|agricultural prod # foods|fishery
household|grocery|discount|food distrib # personal care|consumer|retail # household|personal care|food|merchandise # chemicals|retail|foods
retail|department|home improvement # retail|consumer # retail # retail
luxury|apparel|footwear|furnish|residential|leisure|personal serv|education # consumer # apparel|footwear|homebuild|furnish|appliance|leisure # textiles|other manu|electric mach
restaurant|lodging|resort|gambling|travel|airline|airport # travel|industrial # restaurant|hotel|casino|airline|airport # air transport|services
entertainment|broadcast|advertis|publish # media|travel # movie|broadcast|advertis|publish|cable|interactive # services
railroad|truck|freight|marine|rental # industrial # rail|cargo|freight|air freight|trading # railway|land|marine
staffing|consult|security|business|waste|distribution # industrial # human|consult|support|environment|trading|security # services|trading
machinery|equipment|tools|conglomerate|fabrication|pollution # industrial|construction # machinery|electrical|conglomerate|building # machinery|electric mach|shipbuilding
""".strip().splitlines()]

INDEX_LISTS = ("STOXX Europe 600", "S&P 500", "Nikkei 225")  # for the whole world
MOST_WITHOUT_INDUSTRY = 250  # "companies from Germany" works, "companies from Europe" would be too many

# Yahoo's names of the industries, to find the fitting line in GROUPS
YAHOO_INDUSTRIES = [name.strip() for name in """
Insurance - Life; Insurance - Property & Casualty; Insurance - Diversified; Insurance - Reinsurance; Insurance - Specialty;
Insurance Brokers; Banks - Diversified; Banks - Regional; Mortgage Finance; Credit Services; Asset Management; Capital Markets;
Financial Data & Stock Exchanges; Financial Conglomerates; Auto Manufacturers; Auto Parts; Auto & Truck Dealerships;
Recreational Vehicles; Building Products & Equipment; Building Materials; Engineering & Construction;
Infrastructure Operations; Residential Construction; Aerospace & Defense; Semiconductors;
Semiconductor Equipment & Materials; Software - Application; Software - Infrastructure; Information Technology Services;
Internet Content & Information; Internet Retail; Electronic Gaming & Multimedia; Computer Hardware; Consumer Electronics;
Communication Equipment; Electronic Components; Scientific & Technical Instruments; Solar; Drug Manufacturers - General;
Drug Manufacturers - Specialty & Generic; Biotechnology; Medical Devices; Medical Instruments & Supplies;
Medical Care Facilities; Medical Distribution; Healthcare Plans; Health Information Services; Diagnostics & Research;
Pharmaceutical Retailers; Oil & Gas Integrated; Oil & Gas E&P; Oil & Gas Midstream; Oil & Gas Refining & Marketing;
Oil & Gas Equipment & Services; Thermal Coal; Coking Coal; Uranium; Utilities - Regulated Electric;
Utilities - Regulated Gas; Utilities - Regulated Water; Utilities - Diversified; Utilities - Renewable;
REIT - Diversified; Real Estate Services; Real Estate - Development; Telecom Services; Chemicals; Specialty Chemicals;
Agricultural Inputs; Steel; Aluminum; Copper; Gold; Silver; Other Precious Metals & Mining;
Other Industrial Metals & Mining; Paper & Paper Products; Lumber & Wood Production; Packaging & Containers;
Beverages - Brewers; Beverages - Wineries & Distilleries; Beverages - Non-Alcoholic; Tobacco; Packaged Foods;
Confectioners; Farm Products; Household & Personal Products; Grocery Stores; Discount Stores; Food Distribution;
Specialty Retail; Apparel Retail; Department Stores; Home Improvement Retail; Luxury Goods; Apparel Manufacturing;
Footwear & Accessories; Furnishings, Fixtures & Appliances; Leisure; Personal Services; Education & Training Services;
Textile Manufacturing; Restaurants; Lodging; Resorts & Casinos; Gambling; Travel Services; Airlines;
Airports & Air Services; Entertainment; Broadcasting; Publishing; Advertising Agencies; Railroads; Trucking;
Integrated Freight & Logistics; Marine Shipping; Rental & Leasing Services; Staffing & Employment Services;
Consulting Services; Specialty Business Services; Security & Protection Services; Waste Management;
Industrial Distribution; Specialty Industrial Machinery; Farm & Heavy Construction Machinery;
Electrical Equipment & Parts; Tools & Accessories; Metal Fabrication; Pollution & Treatment Controls; Conglomerates
""".replace("\n", " ").split(";")]


def find_same_industry(symbol, name, industry="", place=None):
    """Return {"companies": [...], "industry": ..., "unchecked": number of companies Yahoo didn't answer for}.

    place   a country or region from Company_Search.py, or None for the whole world
    """
    if not industry:
        own = Yahoo_Finance.get_company(symbol)
        industry = own["industry"] if own else ""
    result = {"companies": [], "industry": industry, "unchecked": 0}
    if not industry or not _index_groups(industry):
        return result

    candidates = [c for c in _candidates([industry], place) if c["symbol"] != symbol]
    details, result["unchecked"] = _details(candidates)
    own_name, seen, ranked = Shared.plain_name(symbol, name), set(), []
    for company in details:
        its_name = Shared.plain_name(company["symbol"], company["name"])
        if company["industry"] == industry:
            rank = 0
        elif _family(company["industry"]) == _family(industry):
            rank = 1
        else:
            continue
        if its_name == own_name or its_name in seen:  # the same company, or a second kind of share
            continue
        seen.add(its_name)
        ranked.append((rank, _region_of(company["symbol"]) != _region_of(symbol), company))
    ranked.sort(key=lambda entry: entry[:2])
    result["companies"] = [company for _, _, company in ranked]
    return result


def find_topic(patterns, sectors, place=None):
    """Return companies whose industry at Yahoo fits one of the patterns. Without patterns, every industry fits.

    sectors   the matching sectors in the Canadian and the Australian list
    """
    wanted = re.compile("|".join(patterns) or ".", re.I)
    industries = [name for name in YAHOO_INDUSTRIES if wanted.search(name)]
    candidates = _candidates(industries, place, "|".join(sectors))
    if not patterns and len(candidates) > MOST_WITHOUT_INDUSTRY:
        return {"companies": [], "unchecked": 0}
    details, unchecked = _details(candidates)
    companies = {}
    for company in details:
        if wanted.search(company["industry"].replace("\u2014", " - ")) or wanted.search(company["industry"]):
            companies.setdefault(Shared.plain_name(company["symbol"], company["name"]), company)
    return {"companies": list(companies.values()), "unchecked": unchecked}


def _index_groups(industry):
    return next((line[1:] for line in INDEX_GROUPS if re.search(line[0], industry, re.I)), None)


def _candidates(industries, place, sectors=""):
    """The members of the lists whose group fits the industries and that belong to the place."""
    groups = list(filter(None, map(_index_groups, industries)))
    patterns = {name: "|".join(line[i] for line in groups) for i, name in enumerate(INDEX_LISTS)}
    patterns.update(dict.fromkeys(("S&P/TSX Composite", "S&P/ASX 200"), sectors))
    found = {}
    for index in place["lists"] if place else INDEX_LISTS:
        pattern = patterns.get(index, "")
        for company in Shared.get_index_companies(index):
            if place and company.get("country") and company["country"] not in place["countries"]:
                continue
            if re.search(pattern, company["group"], re.I):
                found.setdefault(company["symbol"], company)
    return list(found.values())


def _details(candidates):
    """Return what Yahoo knows about the companies, and for how many it didn't answer."""
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        details = list(pool.map(_look_up_industry, candidates))
    Yahoo_Finance.save_known_companies()
    return [c for c in details if isinstance(c, dict)], sum(1 for c in details if c == "failed")


def _look_up_industry(candidate):
    try:
        return Yahoo_Finance.get_company(candidate["symbol"])
    except Yahoo_Finance.YahooError:
        return "failed"


def _family(industry):
    """Insurance—Life and Insurance—Diversified belong to one family."""
    return re.split(r"\s*[—–-]\s*", industry)[0].strip().lower()


def _region_of(symbol):
    ending = symbol.rpartition(".")[2] if "." in symbol else ""
    return "Europe" if ending in Shared.EXCHANGES else ending


# ========== Market value ========================================================================================
# Adds the market value of companies: share price x number of shares, in euros.
#
# add_sizes(companies, base)   base is the symbol of the company to compare with, or ""
#                              returns the companies with "size", and the size of the base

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


# ========== Descriptions from Wikipedia =========================================================================
# Finds a one-line description of companies in Wikipedia.
#
# describe(companies)   returns {symbol: {"text": description, "url": Wikipedia page}},
#                       with None if there is no certain match
# get_business_text(company)  returns a longer text about the business, "" if there is none
#
# companies = [{"symbol": ..., "name": ...}, ...]
#
# An article only counts if its title is the company's name and Wikipedia
# describes it as a business. So "Apple" the fruit is never shown.

WIKIPEDIA_URL = "https://en.wikipedia.org/w/api.php"
PAGE_URL = "https://en.wikipedia.org/wiki/"
WIKIPEDIA_TIMEOUT_SECONDS = 8
MAX_DESCRIPTIONS = 20  # Wikipedia shortens at most 20 articles at once
MAX_LETTERS = 180

BUSINESS_WORDS = re.compile(
    r"\b(compan(y|ies)|corporation|conglomerate|manufacturer|producer|supplier|service provider|retailer|"
    r"bank|banking|institution|insurer|reinsurer|airline|automaker|brewer|brewery|distributor|operator|developer|publisher|"
    r"firm|business|group|utility|contractor|trust|brokerage|enterprise|subsidiary)\b", re.I)

PROFILE_LETTERS = 1200
PRODUCT_WORDS = re.compile(r"^[ \t]*\|[ \t]*(products|services|divisions)[ \t]*=(.*?)(?=^[ \t]*\|[ \t]*\w+[ \t]*=|^\}\}|\Z)",
                      re.M | re.S | re.I)

_descriptions = {}  # symbol -> description and page, or None if there is none


def describe(companies):
    """Return short descriptions. If Wikipedia can't be reached, the new companies are missing."""
    companies = companies[:MAX_DESCRIPTIONS]
    new = [company for company in companies if company["symbol"] not in _descriptions]
    if new:
        try:
            _look_up_article(new)
        except (OSError, ValueError, KeyError, TypeError):
            pass  # descriptions are an extra: the search works without them
    return {c["symbol"]: _descriptions[c["symbol"]] for c in companies if c["symbol"] in _descriptions}


def get_business_text(company):
    """The products named in Wikipedia's fact box, and the introduction of the article."""
    found = describe([company]).get(company["symbol"])
    if not found:
        return ""
    title = unquote(found["url"][len(PAGE_URL):]).replace("_", " ")
    try:
        page = _ask_wikipedia([title], prop="extracts|revisions", exintro=1, explaintext=1,
                    rvprop="content", rvslots="main", rvsection=0).get(title, {})
        box = page["revisions"][0]["slots"]["main"]["content"] if page.get("revisions") else ""
    except (OSError, ValueError, KeyError, TypeError):
        return found["text"]
    lines = [name.capitalize() + ": " + _plain_list(text) for name, text in PRODUCT_WORDS.findall(box) if _plain_list(text)]
    return "\n".join(lines + [" ".join(page.get("extract", "").split())])[:PROFILE_LETTERS]


def _plain_list(text):
    """{{ubl|[[Life insurance]]|[[Mortgage loan]]s}} becomes Life insurance, Mortgage loans."""
    text = re.sub(r"<!--.*?-->|<ref[^>/]*/>|<ref.*?</ref>", "", text, flags=re.S)
    text = re.sub(r"\[\[(?:[^\[\]|]*\|)?([^\[\]]*)\]\]", r"\1", text)
    text = re.sub(r"\{\{\s*[\w ]+|\}\}|<[^>]*>", "|", text)
    return ", ".join(part.strip() for part in re.split(r"[|*\n]", text) if re.search(r"\w", part) and "=" not in part)


def _look_up_article(companies):
    titles = {company["symbol"]: _possible_titles(company) for company in companies}
    every = list(dict.fromkeys(title for some in titles.values() for title in some))
    pages = {}
    for i in range(0, len(every), 50):  # Wikipedia accepts 50 titles at once
        pages.update(_ask_wikipedia(every[i:i + 50], prop="description|pageprops", ppprop="disambiguation"))

    chosen = {}
    for symbol, some in titles.items():
        matches = [pages[title] for title in some if title in pages]
        chosen[symbol] = next((page["title"] for page in matches if _is_business(page)), None)
    articles = list(dict.fromkeys(title for title in chosen.values() if title))
    texts = _ask_wikipedia(articles, prop="extracts|description", exintro=1, explaintext=1, exsentences=2,
                 exlimit=20) if articles else {}
    for symbol, title in chosen.items():
        _descriptions[symbol] = {
            "text": _shorten(texts[title]),
            "url": PAGE_URL + quote(title.replace(" ", "_"), safe="()_,.-"),
        } if title in texts else None


def _possible_titles(company):
    """Names under which the article may be found, the most exact first."""
    name = " ".join(re.sub(r"[|#<>\[\]{}]", " ", str(company["name"])).split())
    without_dots = re.sub(r"\b(?:[A-Za-z]\.){2,}", lambda form: form.group().replace(".", ""), name)  # S.A. -> SA
    without_dots = re.sub(r"\s+A/S$|,?\s+Société\b.*$", "", without_dots)
    short = Shared.search_term(company["symbol"], without_dots)
    return [t for t in dict.fromkeys((name, " ".join(name.replace(",", " ").split()), short, short + " (company)")) if t]


def _is_business(page):
    return "disambiguation" not in page.get("pageprops", {}) and bool(BUSINESS_WORDS.search(page.get("description", "")))


def _ask_wikipedia(titles, **options):
    """Return {asked title: page}, following Wikipedia's redirects."""
    address = WIKIPEDIA_URL + "?" + urlencode({
        "action": "query", "format": "json", "formatversion": 2, "redirects": 1,
        "titles": "|".join(titles), **options})
    with urlopen(Request(address, headers={"User-Agent": Shared.PROGRAM_NAME}), timeout=WIKIPEDIA_TIMEOUT_SECONDS) as reply:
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


# ========== The fixed list of business areas ====================================================================
# One fixed list of business areas, so that all companies are described in the same words.
#
# CATEGORIES            all business areas; those of one group (one line of AREA_GROUPS) are similar businesses
# are_same(a, b)        True if both are the same kind of business
# are_similar(a, b)     True if two different areas belong to the same group
# main_areas(industry)  the areas that an industry of Yahoo stands for, such as ["Cars"] for "Auto Manufacturers"
#
# To change the comparison, change the lists here: move an area to another line or add a new one.

AREA_GROUPS = [line.split("; ") for line in """
Cars; Vans; Trucks and buses; Motorcycles
Farm and construction machines; Mining machines
Car parts and tyres
Car dealers and used cars
Vehicle financing and leasing; Consumer loans and credit cards; Mortgages; Equipment rental and leasing
Retail banking; Business banking
Investment banking and trading; Stock exchanges and financial data
Asset management; Wealth management
Payment services
Life and health insurance; Medical insurance; Property and casualty insurance; Specialty insurance; Insurance brokerage
Property and casualty reinsurance; Life and health reinsurance
Aircraft and engines; Defence; Space
Trains and rail technology; Ships
Industrial machinery; Industrial automation; Tools; Pumps, valves and compressors
Air conditioning and heating; Refrigeration
Lifts and escalators; Building technology and security
Electrical equipment and power grids; Power plants and turbines; Solar and wind equipment; Batteries
Medical devices; Medical imaging; Laboratory equipment and diagnostics; Medical supplies
Diabetes and obesity medicines; Heart and kidney medicines; Cancer medicines; Immunology and respiratory medicines; Neuroscience medicines; Eye medicines; HIV and infection medicines; Vaccines; Rare and blood disease medicines; Bone medicines; Generic medicines; Other medicines
Over-the-counter medicines and vitamins; Cosmetics and personal care; Household products
Hospitals and care; Medicine wholesale; Pharmacies; Contract research and manufacturing for medicines
Animal health
Processors and AI chips; Memory chips; Analogue and power chips; Wireless and network chips; Chip manufacturing for others
Semiconductor production equipment
Electronic components
Smartphones; Computers and servers; Consumer electronics; Household appliances; Printers and office equipment
Network and telecom equipment
Business software; Cybersecurity; IT services and consulting; Cloud computing
Video games; Films, television and streaming; Music; Books, newspapers and information services
Online advertising and search; Social media; Advertising agencies
Online shops and marketplaces; Department stores and general retail; Fashion shops; Home and DIY shops; Specialist shops
Food and grocery shops; Food wholesale
Mobile and fixed-line networks; Cable and satellite; Telecom towers and data centres
Clothing and shoes; Sportswear; Luxury goods; Watches and jewellery; Glasses and lenses
Packaged food; Dairy products and baby food; Sweets and snacks; Meat and fish; Pet food; Coffee and tea
Beer; Wine and spirits; Soft drinks and water
Tobacco and nicotine
Restaurants; Catering
Hotels; Cruises and travel; Travel booking; Casinos and betting; Theme parks and leisure
Airlines; Airports
Parcels and freight forwarding; Shipping; Railways; Road haulage; Ports and toll roads
Oil and gas production; Oil refining and fuel stations; Oilfield services; Gas pipelines and storage
Electricity generation; Electricity and gas networks; Energy supply to customers; Renewable energy
Water supply; Waste management
Basic chemicals; Specialty chemicals; Plastics; Paints and coatings; Industrial gases
Fertilisers; Seeds and crop protection; Farm products
Steel; Aluminium; Copper and other metals; Iron ore; Coal; Uranium
Gold and silver mining; Diamonds
Cement and building materials; Building products
Construction and engineering; Home building
Paper and wood; Packaging
Homes for rent; Offices and shops for rent; Warehouses for rent; Property services
Staffing and human resources; Business consulting; Security services; Testing and inspection; Cleaning and facility services
Schools and education
Furniture; Toys; Sports and leisure goods
""".strip().splitlines()]
CATEGORIES = [area for group in AREA_GROUPS for area in group]
_GROUP_OF_AREA = {area: number for number, group in enumerate(AREA_GROUPS) for area in group}

# Yahoo's industry | the areas it stands for (the first fitting line counts).
# Industries that are too broad are left out on purpose, and the AI decides alone. In "Specialty Industrial
# Machinery", for example, there are makers of lifts as well as of robots.
AREAS_OF_INDUSTRY = [line.split(" | ") for line in """
auto manufacturers | Cars
auto parts | Car parts and tyres
auto & truck dealerships | Car dealers and used cars
recreational vehicles | Sports and leisure goods
farm & heavy construction | Farm and construction machines
insurance.*life | Life and health insurance
insurance.*property | Property and casualty insurance
insurance.*reinsurance | Property and casualty reinsurance
insurance.*special | Specialty insurance
insurance.*broker | Insurance brokerage
insurance.*diversified | Property and casualty insurance; Life and health insurance
healthcare plans | Medical insurance
banks | Retail banking; Business banking
mortgage finance | Mortgages
credit services | Consumer loans and credit cards
asset management | Asset management
capital markets | Investment banking and trading
financial data | Stock exchanges and financial data
aerospace | Aircraft and engines; Defence
tools & accessories | Tools
building materials | Cement and building materials
engineering & construction | Construction and engineering
residential construction | Home building
rental & leasing | Equipment rental and leasing
airlines | Airlines
airports | Airports
railroads | Railways
trucking | Road haulage
marine shipping | Shipping
integrated freight | Parcels and freight forwarding
waste management | Waste management
pollution | Waste management
consulting services | Business consulting
staffing | Staffing and human resources
security & protection | Security services
food distribution | Food wholesale
business equipment | Printers and office equipment
medical devices | Medical devices
medical care | Hospitals and care
medical distribution | Medicine wholesale
diagnostics | Laboratory equipment and diagnostics
pharmaceutical retail | Pharmacies
semiconductor equipment | Semiconductor production equipment
semiconductors | Processors and AI chips; Memory chips; Analogue and power chips; Wireless and network chips; Chip manufacturing for others
electronic components | Electronic components
computer hardware | Computers and servers
communication equipment | Network and telecom equipment
scientific & technical | Laboratory equipment and diagnostics
software | Business software
information technology services | IT services and consulting
solar | Solar and wind equipment
gaming & multimedia | Video games
electronic gaming | Video games
broadcasting | Films, television and streaming
publishing | Books, newspapers and information services
advertising | Advertising agencies
telecom | Mobile and fixed-line networks
internet retail | Online shops and marketplaces
department stores | Department stores and general retail
discount stores | Department stores and general retail
apparel retail | Fashion shops
home improvement | Home and DIY shops
specialty retail | Specialist shops
grocery | Food and grocery shops
apparel manufacturing | Clothing and shoes
footwear | Clothing and shoes
luxury goods | Luxury goods
packaging | Packaging
confectioners | Sweets and snacks
farm products | Farm products
brewers | Beer
wineries | Wine and spirits
non-alcoholic | Soft drinks and water
tobacco | Tobacco and nicotine
restaurants | Restaurants
lodging | Hotels
resorts & casinos | Casinos and betting
gambling | Casinos and betting
travel services | Travel booking
leisure | Sports and leisure goods
education | Schools and education
oil & gas integrated | Oil and gas production; Oil refining and fuel stations
oil & gas e&p | Oil and gas production
oil & gas drilling | Oilfield services
oil & gas equipment | Oilfield services
oil & gas refining | Oil refining and fuel stations
oil & gas midstream | Gas pipelines and storage
thermal coal | Coal
coking coal | Coal
uranium | Uranium
utilities.*renewable | Renewable energy
utilities.*water | Water supply
utilities.*gas | Electricity and gas networks
utilities.*electric | Electricity generation; Electricity and gas networks
utilities | Electricity generation; Energy supply to customers
agricultural inputs | Fertilisers
steel | Steel
aluminum | Aluminium
copper | Copper and other metals
gold | Gold and silver mining
silver | Gold and silver mining
other industrial metals | Copper and other metals
paper & paper | Paper and wood
lumber | Paper and wood
reit.*residential | Homes for rent
reit.*industrial | Warehouses for rent
reit.*mortgage | Mortgages
reit | Offices and shops for rent
real estate services | Property services
real estate | Property services
""".strip().splitlines()]


def are_same(a, b):
    """Two areas called "Other medicines" needn't have anything in common."""
    return a == b and not a.startswith("Other")


def are_similar(a, b):
    return a in _GROUP_OF_AREA and _GROUP_OF_AREA[a] == _GROUP_OF_AREA.get(b) and not are_same(a, b)


def main_areas(industry):
    name = re.sub(r"\s*[\u2014\u2013]\s*", " - ", str(industry or ""))
    return next((areas.split("; ") for pattern, areas in AREAS_OF_INDUSTRY if re.search(pattern, name, re.I)), [])


# ========== Sorting products into business areas ================================================================
# Sorts what a company reports, such as medicines or product lines, into broad business areas.
#
# sort_areas(company, names, text)   returns {name: broad area, or "" if none fits}, and whether everything could be asked
#
# The broad areas are those of the fixed list above. Well-known medicines and the usual names of
# medical fields are recognised with the lists below. Suppliers, such as makers of chips or car parts,
# often name their areas by where the product is used ("Data center", "Automotive"). They still sell chips
# or car parts, so they are sorted by their industry. For everything else, the AI on this computer chooses
# an area from the fixed list. If its answers leave out the main business of the company's industry, they
# are not used. It never changes the figures. Its answers are kept in the memory, see Shared.py.

MOST_NAMES = 30  # the largest ones, for one question to the AI

SORTING_INSTRUCTIONS = """A company reports its revenue by business area or product.
Say for each name which entry of the list fits best, by what customers buy.
Rules:
- Sort by what this company sells, not by where it is used or who buys it. Chips for data centres, cars or phones
  are chips, not computers, cars or smartphones.
- Use the text and what you know about the company and its products.
- Answer "none" if the name covers several unrelated businesses or if no entry fits.
Reply in JSON.

List:
""" + "\n".join("; ".join(group) for group in AREA_GROUPS)

# Medicines by what they are mainly used for
MEDICINES = {
    "Diabetes and obesity medicines": """mounjaro zepbound trulicity jardiance humalog humulin basaglar glyxambi trajenta
        ozempic wegovy rybelsus victoza saxenda levemir tresiba novorapid novolog lantus toujeo admelog apidra soliqua tzield
        farxiga forxiga onglyza xigduo bydureon januvia janumet steglatro invokana""",
    "Heart and kidney medicines": """eliquis xarelto repatha praluent entresto leqvio diovan crestor brilinta lokelma seloken
        plavix lovenox aprovel multaq vyndaqel vyndamax amvuttra vascepa lipitor norvasc aranesp epogen parsabiv sensipar opsumit
        opsynvi uptravi winrevair adempas verquvo kerendia camzyos corlanor nexletol nexlizet lasix coreg inspra tekturna
        letairis tracleer procrit eprex mircera jynarque samsca activase tnkase""",
    "Cancer medicines": """keytruda opdivo yervoy opdualag revlimid pomalyst imbruvica venclexta darzalex carvykti tecvayli talvey
        erleada zytiga rybrevant lazcluze balversa tagrisso imfinzi imjudo lynparza calquence enhertu datroway truqap zoladex
        ibrance xtandi padcev adcetris tukysa tivdak lorbrena inlyta bosulif braftovi mektovi talzenna orgovyx elrexfio aromasin
        verzenio jaypirca cyramza erbitux retevmo alimta tyvyt kisqali pluvicto scemblix tafinlar mekinist jakavi piqray votrient
        tasigna gleevec glivec kymriah lutathera tecentriq perjeta phesgo kadcyla herceptin avastin alecensa polivy columvi
        lunsumio gazyva rituxan mabthera xgeva kyprolis blincyto vectibix lumakras imdelltra abraxane sprycel reblozyl abecma
        breyanzi krazati trodelvy yescarta tecartus lenvima welireg cabometyx jevtana sarclisa mozobil zejula jemperli blenrep
        ojjaara neulasta nubeqa xofigo stivarga elahere epkinly brukinsa libtayo gilotrif monjuvi pemazyre fasturtec""",
    "Immunology and respiratory medicines": """humira skyrizi rinvoq stelara tremfya simponi remicade enbrel otezla tezspire cosentyx
        ilaris xolair dupixent kevzara taltz olumiant omvoh ebglyss orencia sotyktu zeposia actemra roactemra xeljanz cibinqo
        inflectra remsima litfulo eucrisa entyvio cimzia bimzelx benlysta nucala trelegy breo relvar anoro seretide advair ventolin
        symbicort fasenra breztri pulmicort airsupra saphnelo spiriva ofev esbriet zenpep lebrikizumab wezlana amjevita
        rezurock thymoglobulin""",
    "Neuroscience medicines": """vraylar botox qulipta ubrelvy nurtec ocrevus evrysdi enspryng kesimpta zolgensma aimovig mayzent gilenya
        tysabri tecfidera vumerity plegridy avonex spinraza leqembi kisunla emgality cymbalta zyprexa invega risperdal spravato
        concerta caplyta aubagio austedo ajovy copaxone lyrica cobenfy ingrezza xenazine duodopa vyalev topamax zoloft vyvanse
        latuda abilify rexulti briumvi vyvgart ultomiris* skyclarys qalsody""",
    "Eye medicines": "eylea vabysmo lucentis beovu susvimo restasis lumigan alphagan ozurdex xiidra izervay syfovre",
    "HIV and infection medicines": """biktarvy genvoya descovy odefsey truvada stribild symtuza complera yeztugo sunlenca veklury epclusa
        harvoni vemlidy ambisome dovato tivicay triumeq juluca cabenuva apretude rukobia isentress pifeltro delstrigo prezista
        prezcobix edurant paxlovid lagevrio prevymis mavyret zavicefta sulperazon cresemba zithromax vfend xofluza tamiflu dificid
        bridion* baxdela""",
    "Vaccines": """prevnar prevenar comirnaty abrysvo fsme nimenrix trumenba gardasil proquad varivax vaxneuvance capvaxive rotateq
        pneumovax shingrix arexvy bexsero menveo boostrix infanrix cervarix beyfortus synagis flumist spikevax mresvia fluzone
        zostavax enflonsia""",
    "Rare and blood disease medicines": """tepezza nplate krystexxa uplizna tavneos soliris ultomiris strensiq koselugo hemlibra altuviiio
        eloctate alprolix fabrazyme cerezyme cerdelga myozyme lumizyme nexviazyme nexviadyme aldurazyme cablivi xenpozyme ayvakit
        ayvakyt promacta revolade fabhalta tegsedi onpattro givlaari trikafta kaftrio alyftrek symdeko kalydeco casgevy
        takhzyro advate adynovate vonvendi crysvita voxzogo vimizim naglazyme palynziq genotropin oxbryta ngenla""",
    "Bone medicines": "prolia evenity forteo actonel fosamax",
}
_MEDICINE = {word: area for area, words in MEDICINES.items() for word in words.split() if not word.endswith("*")}

# How companies name medical fields. Only used for makers of medicines.
FIELDS = [(re.compile(pattern, re.I), area) for pattern, area in (
    (r"vaccin", "Vaccines"), (r"biosimilar|generic", "Generic medicines"),
    (r"oncolog|cancer|tumou?r", "Cancer medicines"), (r"cardiometab|diabet|obes|insulin|glp-?1", "Diabetes and obesity medicines"),
    (r"cardio|heart|renal|kidney|pulmonary hypert", "Heart and kidney medicines"),
    (r"immunolog|inflamm|respirat|rheumat|dermat|asthma", "Immunology and respiratory medicines"),
    (r"neuro|psychiat|central nervous|\bcns\b|migraine", "Neuroscience medicines"),
    (r"ophthalm|eye", "Eye medicines"), (r"infect|\bhiv|virolog|hepatitis|antiviral", "HIV and infection medicines"),
    (r"rare|h(a)?emophil|h(a)?ematolog|blood", "Rare and blood disease medicines"), (r"\bbone\b|osteopor", "Bone medicines"),
)]
DEVICES = re.compile(r"surg|orthop|vision|device|medtech", re.I)
MEDICINE_MAKER = re.compile(r"drug manufacturers|biotech|pharma", re.I)
# These names of units say who buys, not what is sold
VAGUE = re.compile(r"(primary|specialty|special|hospital) care|(established|mature|older|key|core|innovative|specialty|general|"
                   r"growth|legacy) (products?|medicines?|brands?|portfolio)|pharmaceuticals?|biopharma\w*|hospital", re.I)

# Suppliers (Yahoo's industry) sell one kind of product to many markets, unless the name says something else
SUPPLIERS = re.compile(r"semiconductor|electronic components|auto parts|medical devices|packaging", re.I)
SOMETHING_ELSE = re.compile(r"software|nutrition|pharma|medicine|vaccin|drug|diagnos|imaging|laborator|life science|consumer (health|products)|"
                            r"financ|insur|aerospace|defen[cs]e|solar|energy|chemical|tyre|tire", re.I)

# What kind of chips the large chip makers mainly sell. For others, the AI decides, but only between kinds of chips.
CHIP_MAKERS = [(re.compile(r"\b(%s)" % pattern, re.I), area) for pattern, area in (
    ("nvidia|advanced micro devices|amd\\b|intel\\b|arm holdings", "Processors and AI chips"),
    ("micron|sk hynix|sandisk|kioxia|nanya", "Memory chips"),
    ("texas instruments|analog devices|infineon|stmicro|nxp|on semi|microchip|monolithic power|renesas|rohm",
     "Analogue and power chips"),
    ("qualcomm|broadcom|marvell|skyworks|qorvo|mediatek|nordic semi|silicon lab|realtek", "Wireless and network chips"),
    ("taiwan semi|tsmc|globalfoundries|united micro|semiconductor manufacturing|tower semi", "Chip manufacturing for others"),
)]
# Names of areas that say themselves what kind of chips are meant
CHIP_KINDS = [(re.compile(pattern, re.I), area) for pattern, area in (
    (r"foundry", "Chip manufacturing for others"), (r"\b(dram|nand|memory|flash)\b", "Memory chips"),
    (r"^networking", "Wireless and network chips"), (r"^analog", "Analogue and power chips"),
)]

# Short names in the reports of chip makers, in plain words
CHIP_NAMES = [(re.compile(pattern, re.I), plain) for pattern, plain in (
    (r"compute", "Chips for AI and data centres"), (r"networking", "Network technology for data centres"),
    (r"data ?cent(er|re)( group| segment)?", "Chips for data centres"),
    (r"(data ?cent(er|re) and ai|dcai)( group)?", "Chips for data centres and AI"),
    (r"gaming", "Graphics chips for games"), (r"client and gaming", "Chips for PCs and games"),
    (r"client( computing)?( group)?", "Chips for PCs"), (r"embedded( processing)?", "Chips built into other devices"),
    (r"professional visualization", "Graphics chips for design and 3D"), (r"automotive", "Chips for cars"),
    (r"industrial", "Chips for industry"), (r"consumer", "Chips for consumer electronics"),
    (r"communications?", "Chips for communication networks"), (r"handsets?|smartphones?", "Chips for smartphones"),
    (r"iot|internet of things", "Chips for connected devices"), (r"analog", "Analogue chips (power, sensors, signals)"),
    (r"high performance computing", "Chips for computers and AI"), (r"oem and other", "Other chips"),
    (r"(intel )?foundry( services)?", "Making chips (foundry)"), (r"semiconductor solutions", "Chips"),
)]
SORTING_VERSION = "2 "  # raise this number after changing the rules: older answers are then left out



def sort_areas(company, names, text="", ask=True):
    """company = {"symbol", "name", "industry"}, names = the largest first. With ask=False, only the lists are used."""
    result = {name: _recognise(name) for name in names}
    is_maker = makes_medicines(company) or any(result.values())
    has_devices = any(DEVICES.search(name) for name in names)  # then "Cardiovascular" can mean heart valves, too
    if is_maker:
        for name in names:
            if has_devices and re.fullmatch(r"cardiovascular|cardiology", name.strip(), re.I):
                continue
            if not result[name] and not VAGUE.fullmatch(name.strip()):
                result[name] = next((area for pattern, area in FIELDS if pattern.search(name)), "")

    industry = company.get("industry") or ""
    main = main_areas(industry)
    makes_chips = _makes_chips(company)
    if SUPPLIERS.search(industry) and main:
        usual = (next((area for pattern, area in CHIP_MAKERS if pattern.search(str(company["name"]))), "")
                 if makes_chips else main[0])
        for name in names:
            if not result[name] and not SOMETHING_ELSE.search(name):
                kind = next((area for pattern, area in CHIP_KINDS if pattern.search(name)), "") if makes_chips else ""
                result[name] = kind or usual
            elif not result[name] and re.search("software", name, re.I):
                result[name] = "Business software"

    listed = {name for name in names if result[name]}  # sorted without the AI
    kept = _load_sorted(company["symbol"])
    unknown = []
    for name in names:
        if not result[name] and name in kept:
            result[name] = kept[name]
        elif not result[name] and not (is_maker and VAGUE.fullmatch(name.strip())):
            unknown.append(name)
    if not unknown or not ask:
        return _check_sorting(result, listed, main), True
    unknown = unknown[:MOST_NAMES]
    choices = main if makes_chips else CATEGORIES
    question = "Company: %s%s\n%s\nNames: %s" % (
        str(company["name"])[:100], " (%s)" % company["industry"][:80] if company.get("industry") else "",
        text, "; ".join(unknown))
    try:
        answer = Shared.ask_ai(SORTING_INSTRUCTIONS, question.strip(), {
            "type": "object", "required": unknown,
            "properties": {name: {"type": "string", "enum": choices + ["none"]} for name in unknown},
        }, max_words=60 + 12 * len(unknown))
    except Shared.AIError:
        return result, False
    found = {name: answer.get(name) if answer.get(name) in choices else "" for name in unknown}
    result.update(found)
    _save_sorted(company["symbol"], {**kept, **found})
    return _check_sorting(result, listed, main), True


def _check_sorting(result, listed, main):
    """If the AI left out the company's main business, it probably sorted by customers. Then its answers aren't used."""
    areas = set(filter(None, result.values()))
    if len(main) != 1 or not areas or any(area == main[0] or are_similar(area, main[0]) for area in areas):
        return result
    return {name: area if name in listed or not area else main[0] for name, area in result.items()}


def in_plain_words(company, name):
    """"Embedded" of a chip maker -> "Chips built into other devices". Other names stay as they are."""
    if not _makes_chips(company):
        return name
    return next((plain for pattern, plain in CHIP_NAMES if pattern.fullmatch(name.strip())), name)


def _makes_chips(company):
    return bool(re.match(r"semiconductors?$", (company.get("industry") or "").strip(), re.I))


def makes_medicines(company):
    return bool(MEDICINE_MAKER.search(company.get("industry") or ""))


def _recognise(name):
    """The use of a medicine. "Prevnar family" and "Braftovi/Mektovi" are recognised by their first known word."""
    return next((_MEDICINE[word] for word in re.findall(r"[a-z0-9]+", name.lower()) if word in _MEDICINE), "")


def _load_sorted(symbol):
    entry = Shared.memory("products").get(SORTING_VERSION + symbol)
    return entry if isinstance(entry, dict) else {}


def _save_sorted(symbol, entry):
    Shared.memory("products")[SORTING_VERSION + symbol] = entry
    _save()


def _save():
    try:
        Shared.save_memory()
    except OSError:
        pass  # without it, the AI is asked again next time


# ========== Revenue by business area, for the pie charts ========================================================
# Tells how the revenue of a company is spread over its business areas, for the pie charts and the comparison.
#
# get_areas(company)   {"areas": [{"name", "share", "parts": [{"name", "share"}]}], "year": ..., "from": ..., "note": ...}
#                      The areas are broad ("Cancer medicines"), their parts specific ("Tagrisso").
#                      Without figures, the list is empty and "problem" says why.
#                      If one broad area is nearly everything, the pie shows its parts, and "broad" names the area.
# get_shares(found)    {"Cars": 73.2, ...}: the same in the words of the fixed list, {} if too little is known
#
# company = {"symbol": ..., "name": ..., "industry": ...}
#
# The figures always come from the company itself:
# 1. Company_Data.json comes with the program: from annual reports and results, each with its source.
# 2. Companies listed in the USA: read from their annual report at the regulator SEC by Fundamentals.py.
#    It also replaces the figures from step 1 once a newer report should be out.
# sort_areas() sorts what the report names into the broad areas. No figure is estimated.

SHARED_NAMES = {"merck"}  # there are two companies with this name
MOST_AREAS = 9  # the smallest ones become "Other"
MOST_PARTS = 3
NEARLY_ALL = 85  # percent. Then a pie of the broad areas would show little
ENOUGH = 70  # percent of the revenue that must be sorted

_areas_cache = {}
_areas_locks = {}
_areas_lock = threading.Lock()


def get_areas(company):
    symbol = company["symbol"]
    with _areas_lock:
        own = _areas_locks.setdefault(symbol, threading.Lock())
    with own:  # the pie chart and the comparison can ask at the same time
        if symbol not in _areas_cache:
            result = _find_areas(company)
            if result.pop("again", False):
                return {**result, "retry": True}  # not remembered, so it is tried again
            _areas_cache[symbol] = result
        return _areas_cache[symbol]


def get_shares(found):
    """Unsorted revenue ("Other") is left out: it says nothing about the business."""
    shares, sorted_part = {}, 0
    for area, share in found.get("broad_shares", {}).items():
        names = found.get("counts_as", {}).get(area, [area])
        names = [name for name in names if name in CATEGORIES]
        for name in names:  # an area with two categories is divided evenly
            shares[name] = shares.get(name, 0) + share / len(names)
        sorted_part += share if names else 0
    return shares if sorted_part >= ENOUGH else {}


def _find_areas(company):
    supplied = _supplied_areas(company)
    if supplied and date.today() < date(int(supplied["year"][-4:]) + 2, 3, 1):
        return _as_shares(supplied)
    try:
        report = Fundamentals.get_report_areas(company["symbol"], company["name"])
    except Fundamentals.ReportError as error:
        return _as_shares(supplied) if supplied else {"areas": [], "problem": str(error), "again": True}
    if supplied and not (report and report["year"] > supplied["year"][-4:] and report["kind"] != "region"):
        return _as_shares(supplied)
    if not report:
        return {"areas": [], "problem": "no figures"}
    return _as_shares(_sort_parts(company, report))


def _supplied_areas(company):
    """The stored figures, by symbol or, for the listing on another exchange, by name."""
    stored = Shared.company_data("business_areas")
    if company["symbol"] in stored:
        return stored[company["symbol"]]
    name = Shared.plain_name(company["symbol"], company["name"])
    if name in SHARED_NAMES:
        return None
    return next((entry for entry in stored.values()
                 if name in [Shared.plain_name("", known) for known in [entry["name"], *entry.get("also", [])]]), None)


def _sort_parts(company, report):
    """Turn {"Mounjaro": 23, ...} into {"Diabetes and obesity medicines": {"Mounjaro": 23, ...}, ...}."""
    company = dict(company, industry=company.get("industry") or look_up_industry(company["symbol"]))
    areas, products, total = report["areas"], report["products"], report["total"]
    if report["kind"] == "region":
        return {**report, "areas": {name: {"": amount} for name, amount in areas.items()}}

    def is_clear(name):
        return name != "Other" and not Fundamentals.SAYS_NOTHING.match(name)
    names = sorted(filter(is_clear, areas), key=lambda name: -areas[name])
    if not names:  # only products and services: say at least what is meant
        clearer = {}
        for name, amount in areas.items():
            meaning = ("Equipment and other products" if re.match(r"(net )?(products?|goods)\b", name, re.I) else
                       "Service and repairs" if re.match(r"(net )?services?\b", name, re.I) else name)
            clearer.setdefault(meaning, {})[""] = clearer.get(meaning, {}).get("", 0) + amount
        return {**report, "areas": clearer, "note": "The report doesn't divide the revenue by business area."}
    fields, complete = sort_areas(company, names, get_business_text(company)[:600])
    known = sort_areas(company, list(products), ask=False)[0]

    grouped, open_part = {}, 0
    for name, amount in areas.items():
        if fields.get(name):
            grouped.setdefault(fields[name], {})[name] = amount
        else:
            open_part += amount
    # The products of each area. Areas such as "Primary care" say little, so their products are sorted one by one.
    others = {}
    for area in set(filter(None, known.values())):
        inside = {name: amount for name, amount in products.items() if known[name] == area}
        if area not in grouped:
            others[area] = inside
        elif not set(inside) & set(grouped[area]) and sum(inside.values()) <= sum(grouped[area].values()) * 1.01:
            grouped[area] = {**inside, "Other": max(0, sum(grouped[area].values()) - sum(inside.values()))}
    sorted_part = sum(sum(inside.values()) for inside in others.values())
    if 0 < sorted_part <= open_part * 1.01:
        grouped.update(others)
        open_part = max(0, open_part - sorted_part)
    else:
        # A clear name that fits no entry of the list stays as it is. A medicine nobody knows doesn't help.
        for name in names:
            if not fields[name] and not makes_medicines(company):
                grouped[name] = {"": areas[name]}
                open_part -= areas[name]
    if open_part > total * 0.005:
        grouped["Other"] = {"": open_part}
    clear = {}
    for area, inside in grouped.items():
        for name, amount in inside.items():
            plain = in_plain_words(company, name)
            clear.setdefault(area, {})[plain] = clear.get(area, {}).get(plain, 0) + amount
    grouped = clear
    result = {**report, "areas": grouped}
    if not complete:
        result["again"] = True
        result["note"] = "Not all names in the report could be sorted into broad areas. Start Ollama for that."
        if makes_medicines(company) and not sorted_part:
            for name in names:  # then the names in the report are better than nothing
                if not fields[name]:
                    grouped[name] = {"": areas[name]}
            grouped["Other"] = {"": max(0, total - sum(sum(v.values()) for k, v in grouped.items() if k != "Other"))}
    return result


def look_up_industry(symbol):
    try:
        return (Yahoo_Finance.get_company(symbol) or {}).get("industry") or ""
    except Yahoo_Finance.YahooError:
        return ""  # then the names in the report must be enough


def _as_shares(found):
    """Turn amounts into percentages, the largest first."""
    sums = {name: sum(parts.values()) for name, parts in found["areas"].items()}
    total = sum(sums.values())
    broad_shares = {name: 100 * amount / total for name, amount in sums.items()}
    broad, groups = "", found["areas"]
    main = max(sums, key=sums.get)
    named = {part: amount for part, amount in groups[main].items() if part and not _is_rest(part)}
    if main != "Other" and sums[main] >= total * NEARLY_ALL / 100 and len(named) > 1:
        broad = main
        rest = sums[main] - sum(named.values()) + sums.get("Other", 0)
        groups = {**{part: {"": amount} for part, amount in named.items()},
                  **{name: parts for name, parts in groups.items() if name not in (main, "Other")},
                  **({"Other": {"": rest}} if rest > total * 0.002 else {})}
        sums = {name: sum(parts.values()) for name, parts in groups.items()}
    order = sorted(sums, key=lambda name: (name == "Other", -sums[name]))
    shown = order if len(order) <= MOST_AREAS else order[:MOST_AREAS - 1]
    areas = []
    for name in shown:
        parts = sorted(((part, amount) for part, amount in groups[name].items()
                        if name != "Other" and part and not _is_rest(part)
                        and amount >= total * 0.005
                        and not (amount > sums[name] * 0.99 and _words(part) <= _words(name))), key=lambda entry: -entry[1])
        areas.append({"name": name, "share": 100 * sums[name] / total,
                      "parts": [{"name": part, "share": 100 * amount / total} for part, amount in parts[:MOST_PARTS]]})
    rest = sum(sums[name] for name in order[len(shown):])
    if rest:
        areas.append({"name": "Other", "share": 100 * rest / total, "parts": []})
    return {
        "areas": areas, "broad": broad, "broad_shares": broad_shares, "year": found["year"], "kind": found.get("kind", "business"), "note": found.get("note", ""),
        "from": found["measure"] + ("" if "SEC" in found["measure"] or "management" in found["measure"] else ", from the company's report"),
        "source": found.get("source", ""), "counts_as": found.get("counts_as", {}),
        "again": found.get("again", False),
    }


def _is_rest(part):
    return part.lower().startswith(("other", "all other"))


def _words(name):
    """The words of a name, to notice that "Neuroscience" says no more than "Neuroscience medicines"."""
    return {word.rstrip("s") for word in re.findall(r"\w+", name.lower())}


# ========== How much two businesses match =======================================================================
# Estimates how much the business of one company matches that of another.
#
# compare_businesses(company, base)   returns {"percent": 85, "both": [...], "partly": [...], "partly_company": [...],
#                          "only_base": [...], "only_company": [...], "origin": "Estimated by ..."}
#                          or, if both are the same company, {"areas": [...], "origin": ...}
#
# 1. Each company is described with the fixed list of business areas above:
#    - from the revenue in its reports, if get_areas() finds it.
#    - otherwise Yahoo's industry names the main business, and the AI on this computer adds the other
#      areas and their size. It can only choose from the list.
# 2. The percentage is calculated without the AI: the part of the two businesses that overlaps.
#    Large areas count more than small ones. Areas of the same group, such as cars and vans, count half.
#    It is the same whichever of the two companies comes first.
#
# If Yahoo's industry names the main business of two companies and it is the same, they match by at least 50%.
# Wikipedia describes the companies to the AI. Answers are kept in the memory, see Shared.py.

KEEP_MATCH_SECONDS = 90 * 86400
MAX_AREAS = 6
AREA_WEIGHTS = {"main": 6, "medium": 2, "small": 1}  # how much an area counts
SECOND_WEIGHT = 3  # for a "main" area that doesn't fit Yahoo's industry
MATCH_METHOD = "6 "  # raise this number after changing the method: older answers are then left out

MATCH_INSTRUCTIONS = """You describe the business of a company for an investor.
Choose the business areas it earns its money with today, 1 to 6 of the list below. Fewer is better.
"size" is the part of its revenue: "main" for the largest, "medium" for about 10 to 30%, "small" for less.
Rules:
- Choose what it sells to customers. What it only makes or uses for its own products doesn't count.
- Car makers usually also earn money with "Vehicle financing and leasing".
- Leave out sold and former businesses, and everything you aren't sure about.
- Use the text and what you know for certain.
Reply in JSON.

List:
""" + "\n".join("; ".join(group) for group in AREA_GROUPS)



def compare_businesses(company, base):
    areas_base, origin_base = _get_weighted_areas(base)
    if company["symbol"] == base["symbol"]:
        return {"areas": [name for name in areas_base if name != "Other"], "origin": _origin([origin_base])}
    areas, origin = _get_weighted_areas(company)
    both = [name for name in areas_base if name in areas and are_same(name, name)]

    def split(own, others):
        """The areas that only one company has: those with a similar area at the other, and the rest."""
        alone = [name for name in own if name not in both]
        similar = [name for name in alone if any(are_similar(name, other) for other in others)]
        return similar, [name for name in alone if name not in similar and name != "Other"]
    partly, only_base = split(areas_base, areas)
    partly_company, only_company = split(areas, areas_base)
    return {
        "percent": _overlap(areas_base, areas), "both": both, "partly": partly, "partly_company": partly_company,
        "only_base": only_base, "only_company": only_company, "origin": _origin([origin_base, origin]),
    }


def _get_weighted_areas(company):
    """({"Cars": 73, "Motorcycles": 2}, where they come from): the areas and their weights, the largest first."""
    company = dict(company, industry=company.get("industry") or look_up_industry(company["symbol"]))
    areas = get_shares(get_areas(company))
    if areas:
        return areas, "reports"
    key = "areas " + company["symbol"]
    areas = _load_areas(key)
    if not areas:
        text, from_wikipedia = _describe(company)
        area = {"type": "object", "required": ["name", "size"], "properties": {
            "name": {"type": "string", "enum": CATEGORIES},
            "size": {"type": "string", "enum": list(AREA_WEIGHTS)}}}
        answer = Shared.ask_ai(MATCH_INSTRUCTIONS, text, {
            "type": "object", "required": ["areas"],
            "properties": {"areas": {"type": "array", "items": area, "minItems": 1, "maxItems": MAX_AREAS}},
        }, max_words=250)
        weights = _weigh(answer.get("areas"), main_areas(company["industry"]))
        if not weights:
            raise Shared.AIError("The AI couldn't name the business areas of %s." % company["name"])
        areas = [weights, "wikipedia" if from_wikipedia else "memory"]
        _save_areas(key, areas)
    return areas


def _weigh(answer, expected):
    """Turn the answer of the AI into weights. expected = the main business according to Yahoo's industry."""
    sizes = {}
    for one in answer if isinstance(answer, list) else []:
        if isinstance(one, dict) and one.get("name") in CATEGORIES and one.get("size") in AREA_WEIGHTS:
            sizes.setdefault(one["name"], one["size"])
    weights = {name: AREA_WEIGHTS[size] for name, size in sizes.items()}
    if expected:
        # An industry can stand for two areas, such as aircraft and defence. A company may have only one of them.
        named = [name for name in expected if name in sizes] or expected
        sure = [name for name in named if sizes.get(name) == "main"] or named
        first = {name: AREA_WEIGHTS["main"] if name in sure else SECOND_WEIGHT for name in named}
        others = {name: min(weight, SECOND_WEIGHT) for name, weight in weights.items() if name not in first}
        # Together, the other areas never count more than the main business
        shrink = min(1, sum(first.values()) / (sum(others.values()) or 1))
        weights = {**first, **{name: weight * shrink for name, weight in others.items()}}
    return dict(sorted(weights.items(), key=lambda entry: -entry[1]))


def _overlap(areas_a, areas_b):
    """How much of the two businesses is the same, in percent."""
    left_a, left_b = ({name: weight / sum(areas.values()) for name, weight in areas.items()}
                      for areas in (areas_a, areas_b))
    pairs = [(a, b) for a in areas_a for b in areas_b]
    same = [(a, b) for a, b in pairs if are_same(a, b)]
    # The largest common parts first. What is used up can't count twice.
    similar = sorted((pair for pair in pairs if are_similar(*pair)),
                     key=lambda pair: (-min(left_a[pair[0]], left_b[pair[1]]), sorted(pair)))
    total = 0
    for a, b in same + similar:
        common = min(left_a[a], left_b[b])
        left_a[a] -= common
        left_b[b] -= common
        total += common if are_same(a, b) else common / 2
    return int(5 * round(100 * total / 5))  # more exact numbers would look too certain


def _origin(sources):
    """Say where the areas come from, in words for the user."""
    if set(sources) == {"reports"}:
        return "Based on the revenue in the company reports."
    text = "Estimated by the AI on your computer from "
    if "reports" in sources:
        text = "Based on the reported revenue of one company. The other was estimated by the AI on your computer from "
    if "memory" in sources:
        return text + "memory, because no Wikipedia article was found."
    return text + "Wikipedia."


def _describe(company):
    profile = get_business_text(company)
    text = "Company: " + str(company["name"])[:100]
    if company.get("industry"):
        text += "\nIndustry: " + str(company["industry"])[:80]
    return text + ("\nText: " + profile if profile else ""), bool(profile)


def _load_areas(key):
    entry = Shared.memory("matches").get(MATCH_METHOD + key)
    return entry["value"] if entry and time.time() - entry["time"] < KEEP_MATCH_SECONDS else None


def _save_areas(key, value):
    kept = Shared.memory("matches")
    for old in [name for name in kept if not name.startswith(MATCH_METHOD)]:
        del kept[old]  # from an earlier version, no longer comparable
    kept[MATCH_METHOD + key] = {"time": time.time(), "value": value}
    _save()
