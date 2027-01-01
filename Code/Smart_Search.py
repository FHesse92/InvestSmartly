"""Understands what is typed into the search field and finds the companies meant.

find(request, company)   returns {"kind": ..., "companies": [...], ...}
place_of(request)        returns the country or region named in a request, or None

"names"  the request is a company name:             "Allianz"
"list"   competitors, an industry, a country or
         several names:                             "competitors of Trane", "German car makers",
                                                    "BMW, Audi and Volvo"
"ai"     anything else, for the AI to answer:       "companies that profit from an ageing population"

The first two need no AI. Industries and countries are looked up in the index lists.
"""
import re

import Competitor_Search
import Index_Members
import Market_Size
import Same_Industry
import Yahoo_Finance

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
    request = Competitor_Search.checked(request)
    plain = START.sub("", _tidy(request), count=1).strip(" .?!\"'") or request
    result = {"kind": "ai", "companies": [], "title": "", "unchecked": 0, "total": 0, "missing": []}

    asked = _competitors_of(plain, company)
    if asked:
        target, place = asked
        found = Same_Industry.find_same_industry(target["symbol"], target["name"], target.get("industry", ""), place)
        if found["companies"]:
            title = "Competitors of %s%s, all from the same industry (%s)" % (
                target["name"], _in(place), found["industry"])
            result.update(_with_sizes(found, target), kind="list", title=title)
        return result
    if any(pattern.search(plain) for pattern in PATTERNS):
        return result  # competitors with a condition that the lists don't know

    topics, place, rest = _read(plain)
    short = len(plain.split()) <= LONGEST_NAME
    if (topics or place) and not rest:
        names = _names(plain, exact=True) if short and len(plain.split()) > 1 and not GENERIC.search(plain) else []
        if names:
            return dict(result, kind="names", companies=names)
        found = Same_Industry.find_topic([t[1] for t in topics], [t[2] for t in topics], place)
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
    return _read(request)[1]


def is_in(company, place):
    """Tell by the stock exchange whether a company belongs to a country or region."""
    symbol = company["symbol"]
    return (symbol.rpartition(".")[2] if "." in symbol else "US") in place["endings"]


def _tidy(request):
    request = re.sub(r"\bU\.S\.A?\.?", "USA", request)
    return re.sub(r"\bIT\b", "information technology", request)


def _in(place):
    return " from " + place["name"] if place else ""


def _read(text):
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
            raise Competitor_Search.SearchError("Whose competitors? Add the name, for example: competitors of Trane")
        return company, place
    if company.get("symbol"):
        shown, asked = (Index_Members.plain_name(s, n) for s, n in ((company["symbol"], company["name"]), ("", name)))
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
    companies, size = Market_Size.add_sizes(found["companies"], target["symbol"] if target else "")
    answer = {"unchecked": found.get("unchecked", 0), "total": len(companies)}
    if target:
        answer["base"] = dict(target, size=size)
    elif not keep_order:
        companies.sort(key=lambda company: -(company.get("size") or 0))
        companies = companies[:LONGEST_LIST]
    answer["companies"] = companies
    return answer
