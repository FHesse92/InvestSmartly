"""Tells how the revenue of a company is spread over its business areas, for the pie charts and the comparison.

get_areas(company)   {"areas": [{"name", "share", "parts": [{"name", "share"}]}], "year": ..., "from": ..., "note": ...}
                     The areas are broad ("Cancer medicines"), their parts specific ("Tagrisso").
                     Without figures, the list is empty and "problem" says why.
                     If one broad area is nearly everything, the pie shows its parts, and "broad" names the area.
get_shares(found)    {"Cars": 73.2, ...}: the same in the words of Business_Categories.py, {} if too little is known

company = {"symbol": ..., "name": ..., "industry": ...}

The figures always come from the company itself:
1. Business_Areas.json comes with the program: from annual reports and results, each with its source.
2. Companies listed in the USA: read from their annual report at the regulator SEC by Official_Reports.py.
   It also replaces the figures from step 1 once a newer report should be out.
Area_Groups.py sorts what the report names into the broad areas. No figure is estimated.
"""
import json
import re
import threading
from datetime import date
from pathlib import Path

import Area_Groups
import Business_Categories
import Company_Descriptions
import Index_Members
import Official_Reports
import Yahoo_Finance

SUPPLIED_FILE = Path(__file__).with_name("Business_Areas.json")
SHARED_NAMES = {"merck"}  # there are two companies with this name
MOST_AREAS = 9  # the smallest ones become "Other"
MOST_PARTS = 3
NEARLY_ALL = 85  # percent. Then a pie of the broad areas would show little
ENOUGH = 70  # percent of the revenue that must be sorted

_cache = {}
_locks = {}
_lock = threading.Lock()


def get_areas(company):
    symbol = company["symbol"]
    with _lock:
        own = _locks.setdefault(symbol, threading.Lock())
    with own:  # the pie chart and the comparison can ask at the same time
        if symbol not in _cache:
            result = _find(company)
            if result.pop("again", False):
                return {**result, "retry": True}  # not remembered, so it is tried again
            _cache[symbol] = result
        return _cache[symbol]


def get_shares(found):
    """Unsorted revenue ("Other") is left out: it says nothing about the business."""
    shares, sorted_part = {}, 0
    for area, share in found.get("broad_shares", {}).items():
        names = found.get("counts_as", {}).get(area, [area])
        names = [name for name in names if name in Business_Categories.CATEGORIES]
        for name in names:  # an area with two categories is divided evenly
            shares[name] = shares.get(name, 0) + share / len(names)
        sorted_part += share if names else 0
    return shares if sorted_part >= ENOUGH else {}


def _find(company):
    supplied = _supplied(company)
    if supplied and date.today() < date(int(supplied["year"][-4:]) + 2, 3, 1):
        return _as_shares(supplied)
    try:
        report = Official_Reports.get_areas(company["symbol"], company["name"])
    except Official_Reports.ReportError as error:
        return _as_shares(supplied) if supplied else {"areas": [], "problem": str(error), "again": True}
    if supplied and not (report and report["year"] > supplied["year"][-4:] and report["kind"] != "region"):
        return _as_shares(supplied)
    if not report:
        return {"areas": [], "problem": "no figures"}
    return _as_shares(_sort(company, report))


def _supplied(company):
    """The stored figures, by symbol or, for the listing on another exchange, by name."""
    try:
        with open(SUPPLIED_FILE, encoding="utf-8") as file:
            stored = json.load(file)
    except (OSError, ValueError):
        return None
    if company["symbol"] in stored:
        return stored[company["symbol"]]
    name = Index_Members.plain_name(company["symbol"], company["name"])
    if name in SHARED_NAMES:
        return None
    return next((entry for entry in stored.values()
                 if name in [Index_Members.plain_name("", known) for known in [entry["name"], *entry.get("also", [])]]), None)


def _sort(company, report):
    """Turn {"Mounjaro": 23, ...} into {"Diabetes and obesity medicines": {"Mounjaro": 23, ...}, ...}."""
    company = dict(company, industry=company.get("industry") or look_up_industry(company["symbol"]))
    areas, products, total = report["areas"], report["products"], report["total"]
    if report["kind"] == "region":
        return {**report, "areas": {name: {"": amount} for name, amount in areas.items()}}

    def is_clear(name):
        return name != "Other" and not Official_Reports.SAYS_NOTHING.match(name)
    names = sorted(filter(is_clear, areas), key=lambda name: -areas[name])
    if not names:  # only products and services: say at least what is meant
        clearer = {}
        for name, amount in areas.items():
            meaning = ("Equipment and other products" if re.match(r"(net )?(products?|goods)\b", name, re.I) else
                       "Service and repairs" if re.match(r"(net )?services?\b", name, re.I) else name)
            clearer.setdefault(meaning, {})[""] = clearer.get(meaning, {}).get("", 0) + amount
        return {**report, "areas": clearer, "note": "The report doesn't divide the revenue by business area."}
    fields, complete = Area_Groups.sort(company, names, Company_Descriptions.get_profile(company)[:600])
    known = Area_Groups.sort(company, list(products), ask=False)[0]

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
            if not fields[name] and not Area_Groups.makes_medicines(company):
                grouped[name] = {"": areas[name]}
                open_part -= areas[name]
    if open_part > total * 0.005:
        grouped["Other"] = {"": open_part}
    clear = {}
    for area, inside in grouped.items():
        for name, amount in inside.items():
            plain = Area_Groups.in_plain_words(company, name)
            clear.setdefault(area, {})[plain] = clear.get(area, {}).get(plain, 0) + amount
    grouped = clear
    result = {**report, "areas": grouped}
    if not complete:
        result["again"] = True
        result["note"] = "Not all names in the report could be sorted into broad areas. Start Ollama for that."
        if Area_Groups.makes_medicines(company) and not sorted_part:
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
