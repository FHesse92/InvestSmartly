"""Company accounts from the SEC, the US regulator. They come straight from the companies' filings.

The SEC has all companies listed in the USA, including many from other countries, such as HSBC or
Shell. Other companies are missing. It wants to know who is calling, so this only works if the
Windows environment variable SEC_CONTACT holds your email address. It is sent only to sec.gov.

get_annual(symbol, name, currency)   {item: {date: value}} with the same names as in Yahoo_Finance
cross_check(symbol, name)            compares Yahoo's numbers with the filings
get_areas(symbol, name)              revenue by business area and by product, from the latest annual report
"""
import gzip
import json
import math
import re
import threading
import xml.etree.ElementTree as ElementTree
from datetime import date
from itertools import combinations
from urllib.error import HTTPError
from urllib.request import Request, urlopen

import News_Search
import Yahoo_Finance

TIMEOUT_SECONDS = 20
COMPANIES_URL = "https://www.sec.gov/files/company_tickers.json"
FACTS_URL = "https://data.sec.gov/api/xbrl/companyfacts/CIK%010d.json"
FOLDER_URL = "https://www.sec.gov/Archives/edgar/data/%d/%s/"
PAGE_URL = "https://www.sec.gov/cgi-bin/browse-edgar?action=getcompany&CIK=%010d&type=%s"

# Yahoo's item: its names in US accounts and in international accounts (IFRS), and the sign Yahoo uses
ITEMS = {
    "OperatingRevenue": (["Revenues", "RevenueFromContractWithCustomerExcludingAssessedTax",
                          "RevenueFromContractWithCustomerIncludingAssessedTax", "SalesRevenueNet"], ["Revenue"], 1),
    "OperatingIncome": (["OperatingIncomeLoss"], ["ProfitLossFromOperatingActivities"], 1),
    "PretaxIncome": (["IncomeLossFromContinuingOperationsBeforeIncomeTaxesExtraordinaryItemsNoncontrollingInterest",
                      "IncomeLossFromContinuingOperationsBeforeIncomeTaxesMinorityInterestAndIncomeLossFromEquity"
                      "MethodInvestments"], ["ProfitLossBeforeTax"], 1),
    "InterestExpense": (["InterestExpense", "InterestExpenseNonoperating", "InterestExpenseDebt"],
                        ["InterestExpense", "FinanceCosts"], 1),
    "NetIncomeCommonStockholders": (
        ["NetIncomeLossAvailableToCommonStockholdersBasic", "NetIncomeLoss"],
        ["ProfitLossAttributableToOrdinaryEquityHoldersOfParentEntity", "ProfitLossAttributableToOwnersOfParent"], 1),
    "ReconciledDepreciation": (["DepreciationDepletionAndAmortization", "DepreciationAmortizationAndAccretionNet",
                                "DepreciationAndAmortization"], ["DepreciationAndAmortisationExpense"], 1),
    "CashDividendsPaid": (["PaymentsOfDividendsCommonStock", "PaymentsOfDividends"],
                          ["DividendsPaidClassifiedAsFinancingActivities"], -1),
    "RepurchaseOfCapitalStock": (["PaymentsForRepurchaseOfCommonStock"], ["PaymentsToAcquireOrRedeemEntitysShares"], -1),
    "StockholdersEquity": (["StockholdersEquity"], ["EquityAttributableToOwnersOfParent", "Equity"], 1),
    "TotalAssets": (["Assets"], ["Assets"], 1),
    "CashAndCashEquivalents": (["CashAndCashEquivalentsAtCarryingValue"], ["CashAndCashEquivalents"], 1),
    # Free cash flow is the first minus the second
    "from operations": (["NetCashProvidedByUsedInOperatingActivities"], ["CashFlowsFromUsedInOperatingActivities"], 1),
    "investments": (["PaymentsToAcquirePropertyPlantAndEquipment", "PaymentsToAcquireProductiveAssets"],
                    ["PurchaseOfPropertyPlantAndEquipmentClassifiedAsInvestingActivities"], 1),
}
CHECKED = (
    ("OperatingRevenue", "Revenue"), ("PretaxIncome", "Profit before tax"),
    ("NetIncomeCommonStockholders", "Profit"), ("StockholdersEquity", "Equity"), ("TotalAssets", "Total assets"),
    ("CashDividendsPaid", "Dividends paid"), ("FreeCashFlow", "Free cash flow"),
)
YEARS_CHECKED = 2

# How a report marks that an amount belongs to one part of the company: US accounts and IFRS
PARTS = re.compile(r"Segment|Product|Brand|Therap|Franchise|Division|Business", re.I)  # areas and products
PLACES = {"StatementGeographicalAxis", "GeographicalAreasAxis"}
SEGMENTS = {"StatementBusinessSegmentsAxis", "SegmentsAxis"}
OUTSIDE = re.compile(r"^(External|Unaffiliated)Customers?Member$", re.I)  # without sales inside the company
MORE_REVENUE = ["RegulatedAndUnregulatedOperatingRevenue", "ElectricUtilityRevenue", "RealEstateRevenueNet",
                "OperatingLeaseLeaseIncome", "OilAndGasRevenue", "HealthCareOrganizationRevenue", "PremiumsEarnedNet",
                "RevenuesExcludingInterestAndDividends"]  # other names for revenue in some industries
SAYS_NOTHING = re.compile(  # names that tell nothing about the business
    r"product and service,? other|(net |total )?(products?|services?|goods)( and (products?|services?|other))*( sales| revenues?)?$|(all |total )?other\b.*|"
    r"(products?|services?),? other$|corporate.*|collaborati.*|royalt.*|alliance.*|licen[cs].*|reportable.*|operating.*|"
    r"total.*|excluding.*|.*eliminations?.*|(single|one) .*segment|segments?$", re.I)
WHOLE_SEGMENT = {"ConsolidationItemsAxis", "SegmentConsolidationItemsAxis"}  # before sales between the segments
REGION = re.compile(r"america|europe|emea|asia|pacific|international|domestic|africa|middle east|china|japan|india|"
                    r"united states|canada|germany|kingdom|world|overseas|north|latin|foreign", re.I)
XBRL, DIMENSIONS = "{http://www.xbrl.org/2003/instance}", "{http://xbrl.org/2006/xbrldi}"
LINK, XLINK = "{http://www.xbrl.org/2003/linkbase}", "{http://www.w3.org/1999/xlink}"
MOST_PARTS, MOST_PRODUCTS = 7, 60
SAME, CLOSE = 0.01, 0.05  # allowed differences

_cache = {}
_lock = threading.Lock()


class ReportError(Exception):
    """A problem in words that can be shown to the user."""


def get_annual(symbol, name, currency):
    """Return the yearly numbers, or {} if the SEC doesn't have the company or can't be reached."""
    try:
        choices = _choices(symbol, name, currency)[0]
    except ReportError:
        return {}
    return {item: {day: values[0] for day, values in days.items()} for item, days in choices.items()}


def cross_check(symbol, name):
    """Return {"state": "checked" or "missing", "rows": [...], "url": ...} for the last two years."""
    accounts = Yahoo_Finance.get_financials(symbol)
    choices, number = _choices(symbol, name, accounts["currency"])
    rows = []
    for item, title in CHECKED:
        yahoo, official = accounts["annual"].get(item, {}), choices.get(item, {})
        for day in sorted(yahoo)[-YEARS_CHECKED:]:
            same_day = next((d for d in official if abs((_date(d) - _date(day)).days) <= 7), None)
            if not same_day:
                continue
            # A filing can name several kinds of revenue or profit. The one Yahoo chose counts.
            value = min(official[same_day], key=lambda v: abs(v - yahoo[day]))
            gap = abs(value - yahoo[day]) / max(abs(value), abs(yahoo[day]), 1)
            rows.append({"title": title, "date": day, "yahoo": yahoo[day], "official": value, "gap": gap,
                         "result": "same" if gap <= SAME else "close" if gap <= CLOSE else "different"})
    return {"state": "checked" if rows else "missing", "rows": rows, "currency": accounts["currency"],
            "url": PAGE_URL % (number, "10-K" if "." not in symbol else "20-F") if number else ""}


def get_areas(symbol, name):
    """Return {"areas": {name: amount}, "products": {name: amount}, "total": ..., "year": ...}, or None.

    A report can divide the revenue in several ways: by segment, by therapeutic area, by product or by region,
    and often in one table within another. The division that says most about the business is chosen.
    "products" are single products, if the report names them in addition.
    """
    number = _find_number(symbol, name)
    facts = _get(FACTS_URL % number) if number else None
    filing = _latest_report(facts.get("facts", {})) if facts else None
    if not filing:
        return None
    folder = FOLDER_URL % (number, filing.replace("-", ""))
    files = [entry["name"] for entry in (_get(folder + "index.json") or {}).get("directory", {}).get("item", [])]
    file = next((name for name in files if name.endswith("_htm.xml")), None)
    body = _load(folder + file) if file else None
    if not body:
        return None
    try:
        found = _read_areas(body)
    except (ElementTree.ParseError, ValueError):
        return None
    if found:
        file = next((name for name in files if name.endswith("_lab.xml")), None)
        names = _read_names(_load(folder + file)) if file else {}
        for part in ("areas", "products"):
            amounts = {}
            for member, amount in found[part].items():
                name = names.get(member) or _readable(member)
                amounts[name] = amounts.get(name, 0) + amount
            found[part] = amounts
    return found


def _latest_report(facts):
    """The number of the newest annual report."""
    names = [("us-gaap", tag) for tag in ITEMS["TotalAssets"][0]] + [("ifrs-full", tag) for tag in ITEMS["TotalAssets"][1]]
    entries = [entry for system, tag in names for unit in facts.get(system, {}).get(tag, {}).get("units", {}).values()
               for entry in unit if entry.get("form") in ("10-K", "20-F", "40-F")]
    return max(entries, key=lambda entry: entry.get("filed", ""))["accn"] if entries else None


def _read_areas(body):
    root = ElementTree.fromstring(body)
    parts = {}  # context -> (position in the report, last day, {axis: member})
    for position, context in enumerate(root.iter(XBRL + "context")):
        start, end = context.find(".//" + XBRL + "startDate"), context.find(".//" + XBRL + "endDate")
        if start is None or end is None or context.find(".//" + DIMENSIONS + "typedMember") is not None:
            continue
        if not 340 <= (_date(end.text.strip()) - _date(start.text.strip())).days <= 385:
            continue
        members = {m.get("dimension").split(":")[-1]: m.text.strip().split(":")[-1]
                   for m in context.iter(DIMENSIONS + "explicitMember")}
        for axis in WHOLE_SEGMENT:
            if members.get(axis) == "OperatingSegmentsMember":
                del members[axis]
        for axis in [axis for axis, member in members.items() if OUTSIDE.match(member)]:
            del members[axis]
            members["Outside"] = "OutsideMember"
        if all(axis in PLACES or axis == "Outside" or PARTS.search(axis) for axis in members):
            parts[context.get("id")] = (position, end.text.strip(), members)

    tags = ITEMS["OperatingRevenue"][0] + ["RevenuesNetOfInterestExpense"] + ITEMS["OperatingRevenue"][1] + MORE_REVENUE
    facts = []  # (tag, position, last day, members, amount)
    for fact in root:
        tag = fact.tag.split("}")[-1]
        if tag in tags and fact.get("contextRef") in parts and (fact.text or "").strip():
            position, end, members = parts[fact.get("contextRef")]
            facts.append((tag, position, end, members, float(fact.text)))
    totals = [(end, amount) for _, _, end, members, amount in facts if not members and amount > 0]
    if not totals:
        return None
    last_day = max(end for end, _ in totals)
    totals = [amount for end, amount in totals if end == last_day]
    total = max(totals)

    tables = _find_tables([fact for fact in facts if fact[2] == last_day])
    # Discounts for customers can stand as a negative amount beside the kinds of revenue
    before_discounts = [(axis, {name: amount for name, amount in members.items() if amount > 0}) for axis, members in tables
                        if min(members.values()) < 0
                        and any(abs(sum(members.values()) / total - 1) < 0.005 for total in totals)]
    tables = [(axis, {name: amount for name, amount in members.items() if amount > 0}) for axis, members in tables]
    # If one segment is nearly the whole company, a table may only divide that segment
    totals += [amount for axis, members in tables if axis in SEGMENTS for amount in members.values()
               if 0.9 * total <= amount < total]
    choices = []
    for axis, members in tables:
        areas = _divide(members, totals, total, 1.1 if axis in SEGMENTS else 1.005)
        if areas:
            choices.append((_quality(areas, total), axis, areas, ""))
    for axis, members in before_discounts:
        if len(members) > 1:
            choices.append((_quality(members, sum(members.values())), axis, members,
                            "Before discounts and other payments to customers."))
    if not any(choice[0] > 0.1 for choice in choices):  # second best: tables that don't match the total
        for axis, members in tables:
            whole = sum(members.values())
            if len(members) < 2:
                continue
            if axis in SEGMENTS:
                areas = _divide(members, totals, total, 1.7)
                if areas and sum(areas.values()) > total * 1.1:
                    choices.append((_quality(areas, sum(areas.values())), axis, areas,
                                    "Including sales between the segments."))
            if 0.5 <= whole / total < 0.97:
                areas = {**members, "OtherMember": members.get("OtherMember", 0) + total - whole}
                choices.append((_quality(areas, total), axis, areas, "Other is what the report doesn't divide."))
    if not choices:
        return None
    quality, axis, areas, note = max(choices, key=lambda choice: choice[0])
    total = max(total, sum(areas.values()))
    regions = _are_regions(areas)
    products = {} if regions else _find_products(tables, areas, total)
    return {"areas": areas, "products": products, "total": total, "year": last_day[:4],
            "kind": "region" if regions else "business" if axis in SEGMENTS else "product",
            "measure": "revenue, from the annual report filed with the SEC",
            "note": note if quality > 0.1 else "The report names no business areas."}


def _find_tables(facts):
    """[(axis, {member: amount})]: every way in which the report divides the revenue, in the order of the report."""
    tables = {}  # (tag, axis, other axes) -> {member: {members of the other axes: (position, amount)}}
    for tag, position, _, members, amount in facts:
        for axis in members:
            if axis not in PLACES and axis != "Outside":
                others = tuple(sorted((name, member) for name, member in members.items() if name != axis))
                table = tables.setdefault((tag, axis, tuple(name for name, _ in others)), {})
                table.setdefault(members[axis], {}).setdefault(others, (position, amount))
    result = []
    for (_, axis, _), table in tables.items():
        rows = []
        for member, cells in table.items():
            places = {value for others in cells for name, value in others if name in PLACES}
            if {"US", "NonUsMember"} <= places:  # leave out single countries beside these two
                cells = {others: cell for others, cell in cells.items()
                         if any(name in PLACES and value in ("US", "NonUsMember") for name, value in others)}
            rows.append((min(position for position, _ in cells.values()), member,
                         sum(amount for _, amount in cells.values())))
        result.append((axis, {member: amount for _, member, amount in sorted(rows) if amount}))
    return result


def _divide(members, totals, revenue, most):
    """Return the areas that together make up one of the totals, as few as possible, otherwise None.

    most = how far the sum may lie above the total, because segments can sell to each other.
    """
    def complete(areas):
        rest = revenue - sum(areas.values())
        return {**areas, "OtherMember": areas.get("OtherMember", 0) + rest} if rest > revenue * 0.005 else areas
    telling = {name: amount for name, amount in members.items() if name not in ("ProductMember", "ServiceMember")}
    for rows in ([telling] if len(telling) >= 2 else []) + [members]:
        tops = [_without_parts(list(rows.items())),
                _without_parts(list(rows.items())[::-1])]  # the sum stands below or above its parts
        for areas in tops + [rows]:
            areas = dict(areas)
            if len(areas) < 2:
                continue
            whole = sum(areas.values())
            for total in totals:
                if 0.97 <= whole / total <= most:
                    return complete(areas)
            if len(areas) > 25:
                continue
            for left_out in (1, 2):  # another table can use the same marks, for example for licence income
                for names in combinations(areas, left_out):
                    rest = whole - sum(areas[name] for name in names)
                    if len(areas) - left_out >= 2 and any(abs(rest / total - 1) < 0.0005 for total in totals):
                        return complete({name: amount for name, amount in areas.items() if name not in names})
    return None


def _without_parts(rows):
    """Leave out the parts of a sum: an amount that equals the sum of the rows directly before it."""
    unit = next(unit for unit in (1e6, 1e5, 1e3, 1) if all(amount % unit == 0 for _, amount in rows) or unit == 1)
    kept = []
    for member, amount in rows:
        total = 0
        for count, (_, part) in enumerate(reversed(kept), 1):
            total += part
            if count >= 2 and abs(total - amount) <= unit * (count + 1):  # every amount is rounded
                del kept[-count:]
                break
        kept.append((member, amount))
    return kept


def _quality(areas, total):
    """How much a division says about the business: many clear parts are better than one large or vague one."""
    if _are_regions(areas):
        return 0
    largest = sorted((amount for name, amount in areas.items() if not SAYS_NOTHING.match(_readable(name))),
                     reverse=True)[:MOST_PARTS]
    clear = sum(largest)
    if not clear:
        return 0.1
    parts = math.exp(-sum(amount / clear * math.log(amount / clear) for amount in largest))
    return parts * min(1, clear / total) ** 2


def _are_regions(areas):
    return sum(bool(REGION.search(_readable(name))) for name in areas) * 2 >= len(areas)


def _find_products(tables, areas, total):
    """The single products, if they aren't shown as areas already."""
    products = {}
    for axis, members in tables:
        if axis in SEGMENTS or "Product" not in axis or len(members) < 5:
            continue
        rows = list(members.items())
        sums = {name for order in (rows, rows[::-1]) for name in _sums(order)}
        for name, amount in rows:
            if (name not in areas and name not in sums and amount < total / 2
                    and not SAYS_NOTHING.match(_readable(name)) and not REGION.search(_readable(name))):
                products[name] = max(amount, products.get(name, 0))
    largest = sorted(products.items(), key=lambda entry: -entry[1])[:MOST_PRODUCTS]
    return {name: amount for name, amount in largest if amount >= total * 0.002}


def _sums(rows):
    """The rows that are the sum of the rows before them."""
    found = set()
    for end in range(2, len(rows)):
        if len(_without_parts(rows[:end + 1])) <= len(_without_parts(rows[:end])) - 1:
            found.add(rows[end][0])
    return found


def _read_names(body):
    """The names of the areas and products as the company writes them: {"MounjaroMember": "Mounjaro"}"""
    names = {}
    try:
        root = ElementTree.fromstring(body or b"")
    except ElementTree.ParseError:
        return names
    for link in root.iter(LINK + "labelLink"):
        members = {loc.get(XLINK + "label"): loc.get(XLINK + "href", "").split("_")[-1] for loc in link.iter(LINK + "loc")}
        labels = {label.get(XLINK + "label"): label.text for label in link.iter(LINK + "label")
                  if (label.get(XLINK + "role") or "").endswith("/label") and label.text}
        for arc in link.iter(LINK + "labelArc"):
            member, text = members.get(arc.get(XLINK + "from")), labels.get(arc.get(XLINK + "to"))
            if member and text:
                text = " ".join(re.sub(r"\s*\[(Member|Domain)\]\s*$", "", text).split())
                names[member] = text.capitalize() if text.isupper() and len(text) > 5 else text
    return names


def _readable(member):
    """CommercialHVACSegmentMember becomes Commercial HVAC."""
    name = re.sub(r"(?:Reportable|Operating)?(?:Segments?)?(?:Member)?$", "", member) or member
    words = re.sub(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])", " ", name).split()
    small = {"And", "Of", "The", "For", "In"}
    words = {"Product": ["Products"], "Service": ["Services"]}.get(" ".join(words), words)
    return " ".join(word.lower() if (i and word in small) else word for i, word in enumerate(words))


def _choices(symbol, name, currency):
    """Return {item: {date: [value, other possible value, ...]}} and the company's number at the SEC."""
    number = _find_number(symbol, name)
    if not number:
        return {}, None
    facts = _get(FACTS_URL % number)
    facts = facts.get("facts", {}) if facts else {}
    result = {}
    for item, (us_names, ifrs_names, sign) in ITEMS.items():
        for system, names in (("us-gaap", us_names), ("ifrs-full", ifrs_names)):
            for tag in names:
                entries = facts.get(system, {}).get(tag, {}).get("units", {}).get(currency, [])
                for day, value in _yearly(entries).items():
                    values = result.setdefault(item, {}).setdefault(day, [])
                    if sign * value not in values:
                        values.append(sign * value)
    earned, spent = result.pop("from operations", {}), result.pop("investments", {})
    result["FreeCashFlow"] = {day: [earned[day][0] - value for value in spent[day]] for day in earned if day in spent}
    return result, number


def _yearly(entries):
    """Keep whole years and balances from annual reports. A later report corrects an earlier one."""
    found = {}
    for entry in sorted(entries, key=lambda e: e.get("filed", "")):
        if not str(entry.get("form", "")).startswith(("10-K", "20-F", "40-F")):
            continue
        if entry.get("start") and not 340 <= (_date(entry["end"]) - _date(entry["start"])).days <= 385:
            continue
        found[entry["end"]] = entry["val"]
    return found


def _find_number(symbol, name):
    companies = _get(COMPANIES_URL).values()
    if "." not in symbol:
        return next((c["cik_str"] for c in companies if c["ticker"] == symbol), None)
    wanted = Yahoo_Finance.key_words(name)
    numbers = {c["cik_str"] for c in companies if Yahoo_Finance.key_words(c["title"]) == wanted}
    return numbers.pop() if len(numbers) == 1 else None  # unclear: rather none than the wrong company


def _get(url):
    """Load JSON from the SEC and remember it. None if the SEC has no accounts for the company."""
    if url not in _cache:
        body = _load(url)
        try:
            _cache[url] = json.loads(body) if body else None
        except ValueError:
            raise ReportError("The SEC couldn't be reached.")
    return _cache[url]


def _load(url):
    """Load a file from the SEC. None if it doesn't exist."""
    contact = News_Search.SEC_CONTACT.strip()
    if not contact:
        raise ReportError("no contact")
    request = Request(url, headers={"User-Agent": "Opulesco " + contact, "Accept-Encoding": "gzip"})
    with _lock:  # one at a time, as the SEC asks programs to be gentle
        try:
            with urlopen(request, timeout=TIMEOUT_SECONDS) as response:
                body = response.read()
            return gzip.decompress(body) if body[:2] == b"\x1f\x8b" else body
        except HTTPError as error:
            if error.code != 404:
                raise ReportError("The SEC answered with error %d." % error.code)
            return None
        except (OSError, EOFError):
            raise ReportError("The SEC couldn't be reached.")


def _date(text):
    return date.fromisoformat(text)
