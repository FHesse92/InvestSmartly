"""Finds companies of the same industry in the large stock market indexes, without any AI.

find_same_industry(symbol, name, industry, place)   returns listed companies, the closest matches first
find_topic(patterns, sectors, place)                returns the companies of an industry, a country or both

1. The member lists of the STOXX Europe 600, S&P 500 and Nikkei 225 (from Wikipedia) name a broad
   group for each company, such as "Insurance". GROUPS says which of them fit an industry.
2. Yahoo names the exact industry of each candidate. Only the same industry or the same family
   stays, for example "Insurance—Life" for "Insurance—Diversified".
"""
import re
from concurrent.futures import ThreadPoolExecutor

import Index_Members
import Yahoo_Finance

WORKERS = 10

# Yahoo's industry | groups in Europe | in the USA | in Japan (the first fitting line counts)
GROUPS = [line.split(" # ") for line in """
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

LISTS = ("STOXX Europe 600", "S&P 500", "Nikkei 225")  # for the whole world
MOST_WITHOUT_INDUSTRY = 250  # "companies from Germany" works, "companies from Europe" would be too many

# Yahoo's names of the industries, to find the fitting line in GROUPS
INDUSTRIES = [name.strip() for name in """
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

    place   a country or region from Smart_Search.py, or None for the whole world
    """
    if not industry:
        own = Yahoo_Finance.get_company(symbol)
        industry = own["industry"] if own else ""
    result = {"companies": [], "industry": industry, "unchecked": 0}
    if not industry or not _groups(industry):
        return result

    candidates = [c for c in _candidates([industry], place) if c["symbol"] != symbol]
    details, result["unchecked"] = _details(candidates)
    own_name, seen, ranked = Index_Members.plain_name(symbol, name), set(), []
    for company in details:
        its_name = Index_Members.plain_name(company["symbol"], company["name"])
        if company["industry"] == industry:
            rank = 0
        elif _family(company["industry"]) == _family(industry):
            rank = 1
        else:
            continue
        if its_name == own_name or its_name in seen:  # the same company, or a second kind of share
            continue
        seen.add(its_name)
        ranked.append((rank, _region(company["symbol"]) != _region(symbol), company))
    ranked.sort(key=lambda entry: entry[:2])
    result["companies"] = [company for _, _, company in ranked]
    return result


def find_topic(patterns, sectors, place=None):
    """Return companies whose industry at Yahoo fits one of the patterns. Without patterns, every industry fits.

    sectors   the matching sectors in the Canadian and the Australian list
    """
    wanted = re.compile("|".join(patterns) or ".", re.I)
    industries = [name for name in INDUSTRIES if wanted.search(name)]
    candidates = _candidates(industries, place, "|".join(sectors))
    if not patterns and len(candidates) > MOST_WITHOUT_INDUSTRY:
        return {"companies": [], "unchecked": 0}
    details, unchecked = _details(candidates)
    companies = {}
    for company in details:
        if wanted.search(company["industry"].replace("\u2014", " - ")) or wanted.search(company["industry"]):
            companies.setdefault(Index_Members.plain_name(company["symbol"], company["name"]), company)
    return {"companies": list(companies.values()), "unchecked": unchecked}


def _groups(industry):
    return next((line[1:] for line in GROUPS if re.search(line[0], industry, re.I)), None)


def _candidates(industries, place, sectors=""):
    """The members of the lists whose group fits the industries and that belong to the place."""
    groups = list(filter(None, map(_groups, industries)))
    patterns = {name: "|".join(line[i] for line in groups) for i, name in enumerate(LISTS)}
    patterns.update(dict.fromkeys(("S&P/TSX Composite", "S&P/ASX 200"), sectors))
    found = {}
    for index in place["lists"] if place else LISTS:
        pattern = patterns.get(index, "")
        for company in Index_Members.get_companies(index):
            if place and company.get("country") and company["country"] not in place["countries"]:
                continue
            if re.search(pattern, company["group"], re.I):
                found.setdefault(company["symbol"], company)
    return list(found.values())


def _details(candidates):
    """Return what Yahoo knows about the companies, and for how many it didn't answer."""
    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        details = list(pool.map(_look_up, candidates))
    Yahoo_Finance.save_known_companies()
    return [c for c in details if isinstance(c, dict)], sum(1 for c in details if c == "failed")


def _look_up(candidate):
    try:
        return Yahoo_Finance.get_company(candidate["symbol"])
    except Yahoo_Finance.YahooError:
        return "failed"


def _family(industry):
    """Insurance—Life and Insurance—Diversified belong to one family."""
    return re.split(r"\s*[—–-]\s*", industry)[0].strip().lower()


def _region(symbol):
    ending = symbol.rpartition(".")[2] if "." in symbol else ""
    return "Europe" if ending in Index_Members.EXCHANGES else ending
