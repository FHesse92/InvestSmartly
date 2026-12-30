"""Estimates how much the business of one company matches that of another.

compare(company, base)   returns {"percent": 70, "both": [...], "partly": [...],
                         "only_base": [...], "only_company": [...], "from_wikipedia": True}

1. The AI on this computer names the main business areas of the base company.
2. For each of these areas it says whether the other company has it as a major
   business, as a smaller one, or not at all. It also names other main areas.
3. The percentage is calculated here, not by the AI:
   major = 1 point, smaller = half a point, divided by all areas of both companies.

Wikipedia describes the companies to the AI. Answers are kept in Business_Matches.json.
"""
import json
import time
from pathlib import Path

import Company_Descriptions
import Local_AI

SAVED_FILE = Path(__file__).with_name("Business_Matches.json")
KEEP_SECONDS = 90 * 86400
MAX_AREAS = 6
MAX_OTHERS = 3

AREAS_INSTRUCTIONS = """You describe the business of a company for an investor.
Name its 3 to 6 main business areas today: what it sells, not where or how.
Rules:
- Each area has 1 to 4 words, such as "Life insurance" or "Commercial air conditioning".
- The areas must not overlap. Leave out small, sold or former businesses.
- Use the text and what you know for certain.
Reply in JSON."""

MATCH_INSTRUCTIONS = """You compare the business of a company with a list of business areas.
For each area say how important it is for the company today:
- "major": one of its main businesses
- "small": it does this, but only as a smaller part
- "none": it doesn't do this
"other" lists up to 3 further main businesses of the company that fit none of the areas, in 1 to 4 words each.
Leave "other" empty if the areas already cover its main businesses.
Leave out sold and former businesses. Use the text and what you know for certain.
Reply in JSON."""

_saved = {}  # "areas ALV.DE" or "match ALV.DE G.MI" -> {"time": ..., "value": ...}


def compare(company, base):
    key = "match %s %s" % (base["symbol"], company["symbol"])
    result = _load(key)
    if not result:
        areas = _get_areas(base)
        result = _match(company, areas)
        _save(key, result)
    return result


def _get_areas(base):
    key = "areas " + base["symbol"]
    areas = _load(key)
    if not areas:
        answer = Local_AI.ask(AREAS_INSTRUCTIONS, _describe(base)[0], {
            "type": "object", "required": ["areas"],
            "properties": {"areas": {"type": "array", "items": {"type": "string"},
                                     "minItems": 1, "maxItems": MAX_AREAS}}}, max_words=150)
        areas = _clean(answer.get("areas"))[:MAX_AREAS]
        if not areas:
            raise Local_AI.AIError("The AI couldn't name the business areas of %s." % base["name"])
        _save(key, areas)
    return areas


def _match(company, areas):
    text, from_wikipedia = _describe(company)
    choice = {"type": "string", "enum": ["major", "small", "none"]}
    # The areas come first: the AI then reads them only once for all companies
    answer = Local_AI.ask(MATCH_INSTRUCTIONS, "Business areas: " + "; ".join(areas) + "\n\n" + text, {
        "type": "object", "required": areas + ["other"],
        "properties": {**{area: choice for area in areas},
                       "other": {"type": "array", "items": {"type": "string"}, "maxItems": MAX_OTHERS}},
    }, max_words=200)
    rated = {level: [area for area in areas if answer.get(area) == level] for level in ("major", "small")}
    known = {area.lower() for area in areas}
    others = [name for name in _clean(answer.get("other")) if name.lower() not in known][:MAX_OTHERS]
    points = len(rated["major"]) + len(rated["small"]) / 2
    percent = 100 * points / (len(areas) + len(others))
    return {
        "percent": int(5 * round(percent / 5)),  # more exact numbers would look too certain
        "both": rated["major"], "partly": rated["small"],
        "only_base": [area for area in areas if area not in rated["major"] + rated["small"]],
        "only_company": others, "from_wikipedia": from_wikipedia,
    }


def _describe(company):
    profile = Company_Descriptions.get_profile(company)
    text = "Company: " + str(company["name"])[:100]
    if company.get("industry"):
        text += "\nIndustry: " + str(company["industry"])[:80]
    return text + ("\nText: " + profile if profile else ""), bool(profile)


def _clean(names):
    """Tidy up a list of names and leave out repetitions and empty words like "other"."""
    names = [" ".join(name.split())[:50] for name in names or [] if isinstance(name, str)]
    unique = {name.lower(): name[:1].upper() + name[1:] for name in reversed(names)
              if name and name.lower() not in ("other", "none", "n/a")}
    return list(unique.values())[::-1]


def _load(key):
    if not _saved:
        try:
            with open(SAVED_FILE, encoding="utf-8") as file:
                _saved.update(json.load(file))
        except (OSError, ValueError, TypeError):
            pass  # the file is only a memory: without it, the AI is asked again
    entry = _saved.get(key)
    return entry["value"] if entry and time.time() - entry["time"] < KEEP_SECONDS else None


def _save(key, value):
    _saved[key] = {"time": time.time(), "value": value}
    try:
        with open(SAVED_FILE, "w", encoding="utf-8") as file:
            json.dump(dict(_saved), file, ensure_ascii=False)
    except OSError:
        pass
