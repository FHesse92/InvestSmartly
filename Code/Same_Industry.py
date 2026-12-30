"""Finds companies of the same industry in the large stock market indexes, without any AI.

find_same_industry(symbol, name, industry)   returns listed companies, the closest matches first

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

LISTS = ("STOXX Europe 600", "S&P 500", "Nikkei 225")


def find_same_industry(symbol, name, industry=""):
    """Return {"companies": [...], "industry": ..., "unchecked": number of companies Yahoo didn't answer for}."""
    if not industry:
        own = Yahoo_Finance.get_company(symbol)
        industry = own["industry"] if own else ""
    result = {"companies": [], "industry": industry, "unchecked": 0}
    groups = next((line[1:] for line in GROUPS if re.search(line[0], industry, re.I)), None)
    if not industry or not groups:
        return result

    candidates = []
    for index, pattern in zip(LISTS, groups):
        candidates += [c for c in Index_Members.get_companies(index) if re.search(pattern, c["group"], re.I)]
    candidates = [c for c in candidates if c["symbol"] != symbol]

    with ThreadPoolExecutor(max_workers=WORKERS) as pool:
        details = list(pool.map(_look_up, candidates))
    Yahoo_Finance.save_known_companies()
    result["unchecked"] = sum(1 for company in details if company == "failed")

    own_name, seen, ranked = Index_Members.plain_name(symbol, name), set(), []
    for company in details:
        if not isinstance(company, dict):
            continue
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
