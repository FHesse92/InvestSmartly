"""Estimates how much the business of one company matches that of another.

compare(company, base)   returns {"percent": 85, "both": [...], "partly": [...], "partly_company": [...],
                         "only_base": [...], "only_company": [...], "origin": "Estimated by ..."}
                         or, if both are the same company, {"areas": [...], "origin": ...}

1. Each company is described with the fixed list of business areas in Business_Categories.py:
   - from the revenue in its reports, if Business_Areas.py finds it.
   - otherwise Yahoo's industry names the main business, and the AI on this computer adds the other
     areas and their size. It can only choose from the list.
2. The percentage is calculated without the AI: the part of the two businesses that overlaps.
   Large areas count more than small ones. Areas of the same group, such as cars and vans, count half.
   It is the same whichever of the two companies comes first.

If Yahoo's industry names the main business of two companies and it is the same, they match by at least 50%.
Wikipedia describes the companies to the AI. Answers are kept in Business_Matches.json.
"""
import json
import time
from pathlib import Path

import Business_Areas
import Business_Categories
import Company_Descriptions
import Local_AI

SAVED_FILE = Path(__file__).with_name("Business_Matches.json")
KEEP_SECONDS = 90 * 86400
MAX_AREAS = 6
WEIGHTS = {"main": 6, "medium": 2, "small": 1}  # how much an area counts
SECOND_WEIGHT = 3  # for a "main" area that doesn't fit Yahoo's industry
METHOD = "6 "  # raise this number after changing the method: older answers are then left out

INSTRUCTIONS = """You describe the business of a company for an investor.
Choose the business areas it earns its money with today, 1 to 6 of the list below. Fewer is better.
"size" is the part of its revenue: "main" for the largest, "medium" for about 10 to 30%, "small" for less.
Rules:
- Choose what it sells to customers. What it only makes or uses for its own products doesn't count.
- Car makers usually also earn money with "Vehicle financing and leasing".
- Leave out sold and former businesses, and everything you aren't sure about.
- Use the text and what you know for certain.
Reply in JSON.

List:
""" + "\n".join("; ".join(group) for group in Business_Categories.GROUPS)

_saved = {}  # "6 areas ALV.DE" -> {"time": ..., "value": ...}


def compare(company, base):
    areas_base, origin_base = _get_areas(base)
    if company["symbol"] == base["symbol"]:
        return {"areas": [name for name in areas_base if name != "Other"], "origin": _origin([origin_base])}
    areas, origin = _get_areas(company)
    both = [name for name in areas_base if name in areas and Business_Categories.are_same(name, name)]

    def split(own, others):
        """The areas that only one company has: those with a similar area at the other, and the rest."""
        alone = [name for name in own if name not in both]
        similar = [name for name in alone if any(Business_Categories.are_similar(name, other) for other in others)]
        return similar, [name for name in alone if name not in similar and name != "Other"]
    partly, only_base = split(areas_base, areas)
    partly_company, only_company = split(areas, areas_base)
    return {
        "percent": _overlap(areas_base, areas), "both": both, "partly": partly, "partly_company": partly_company,
        "only_base": only_base, "only_company": only_company, "origin": _origin([origin_base, origin]),
    }


def _get_areas(company):
    """({"Cars": 73, "Motorcycles": 2}, where they come from): the areas and their weights, the largest first."""
    company = dict(company, industry=company.get("industry") or Business_Areas.look_up_industry(company["symbol"]))
    areas = Business_Areas.get_shares(Business_Areas.get_areas(company))
    if areas:
        return areas, "reports"
    key = "areas " + company["symbol"]
    areas = _load(key)
    if not areas:
        text, from_wikipedia = _describe(company)
        area = {"type": "object", "required": ["name", "size"], "properties": {
            "name": {"type": "string", "enum": Business_Categories.CATEGORIES},
            "size": {"type": "string", "enum": list(WEIGHTS)}}}
        answer = Local_AI.ask(INSTRUCTIONS, text, {
            "type": "object", "required": ["areas"],
            "properties": {"areas": {"type": "array", "items": area, "minItems": 1, "maxItems": MAX_AREAS}},
        }, max_words=250)
        weights = _weigh(answer.get("areas"), Business_Categories.main_areas(company["industry"]))
        if not weights:
            raise Local_AI.AIError("The AI couldn't name the business areas of %s." % company["name"])
        areas = [weights, "wikipedia" if from_wikipedia else "memory"]
        _save(key, areas)
    return areas


def _weigh(answer, expected):
    """Turn the answer of the AI into weights. expected = the main business according to Yahoo's industry."""
    sizes = {}
    for one in answer if isinstance(answer, list) else []:
        if isinstance(one, dict) and one.get("name") in Business_Categories.CATEGORIES and one.get("size") in WEIGHTS:
            sizes.setdefault(one["name"], one["size"])
    weights = {name: WEIGHTS[size] for name, size in sizes.items()}
    if expected:
        # An industry can stand for two areas, such as aircraft and defence. A company may have only one of them.
        named = [name for name in expected if name in sizes] or expected
        sure = [name for name in named if sizes.get(name) == "main"] or named
        first = {name: WEIGHTS["main"] if name in sure else SECOND_WEIGHT for name in named}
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
    same = [(a, b) for a, b in pairs if Business_Categories.are_same(a, b)]
    # The largest common parts first. What is used up can't count twice.
    similar = sorted((pair for pair in pairs if Business_Categories.are_similar(*pair)),
                     key=lambda pair: (-min(left_a[pair[0]], left_b[pair[1]]), sorted(pair)))
    total = 0
    for a, b in same + similar:
        common = min(left_a[a], left_b[b])
        left_a[a] -= common
        left_b[b] -= common
        total += common if Business_Categories.are_same(a, b) else common / 2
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
    profile = Company_Descriptions.get_profile(company)
    text = "Company: " + str(company["name"])[:100]
    if company.get("industry"):
        text += "\nIndustry: " + str(company["industry"])[:80]
    return text + ("\nText: " + profile if profile else ""), bool(profile)


def _load(key):
    if not _saved:
        try:
            with open(SAVED_FILE, encoding="utf-8") as file:
                _saved.update((name, entry) for name, entry in json.load(file).items() if name.startswith(METHOD))
        except (OSError, ValueError, TypeError, AttributeError):
            pass  # the file is only a memory: without it, the AI is asked again
    entry = _saved.get(METHOD + key)
    return entry["value"] if entry and time.time() - entry["time"] < KEEP_SECONDS else None


def _save(key, value):
    _saved[METHOD + key] = {"time": time.time(), "value": value}
    try:
        with open(SAVED_FILE, "w", encoding="utf-8") as file:
            json.dump(dict(_saved), file, ensure_ascii=False)
    except OSError:
        pass
