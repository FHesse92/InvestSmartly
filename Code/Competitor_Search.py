"""Finds competitors of a company.

find_competitors(request, company)   from the index lists, fast and without the AI
ask_ai(request, company, known, base)      with the AI on this computer, for everything else

The AI only suggests names. Each one is then looked up on Yahoo Finance, and
names without a listed share (private or invented companies) are left out.
"""
import re
from concurrent.futures import ThreadPoolExecutor

import Index_Members
import Local_AI
import Market_Size
import Same_Industry
import Yahoo_Finance

INSTRUCTIONS = """You help an investor find listed companies to compare.
Answer the request with up to 12 companies, the closest matches first.
Rules:
- For competitors, name companies that sell the same kind of products or services.
- Only companies whose own shares trade on a stock exchange today, from any country.
- No private companies, no subsidiaries, and not the company asked about.
- "name" is the full company name, "ticker" its symbol on its home stock exchange.
- Only name companies you are sure about. Fewer is better than wrong.
- If companies are listed as already found, name others.
Reply in JSON."""

# The form the AI's answer must have
ANSWER_FORMAT = {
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

# "Find competitor companies to Allianz", "rivals of BMW", "Allianz competitors", "find its rivals"
COMPETITORS = r"(?:competitors?|competition|rivals?|peers?|similar|konkurrent(?:en)?|wettbewerber|konkurrenz)"
PATTERNS = (
    re.compile(COMPETITORS + r"\b(?:\s+(?:companies|company|firms?|unternehmen))?\s+(?:to|of|for|von|zu)\s+(?P<name>.+)", re.I),
    re.compile(r"^(?:find|search|show|list|suche|finde)?\s*(?P<name>.*?)(?:'s?)?\s*" + COMPETITORS
               + r"(?:\s+(?:companies|firms?|unternehmen))?$", re.I),
)
THIS_COMPANY = re.compile(r"^(?:|it|its|their|them|this|this company|the company|me|all|the)$", re.I)
CONDITION = re.compile(r"\s(?:in|from|with|without|that|which|who|under|over|but|only|and|or|aus|mit)\s", re.I)


class SearchError(Exception):
    """A problem with the search, in words that can be shown to the user."""


def find_competitors(request, company):
    """Return companies of the same industry. "use_ai" is True if the lists can't answer the request.

    request   what the user typed
    company   the company currently shown: {"symbol": ..., "name": ..., "industry": ...} or {}
    """
    request = _checked(request)
    result = {"companies": [], "not_listed": [], "of": "", "industry": "", "unchecked": 0, "use_ai": True}
    target = _target(request, company)
    if not target:
        return result
    found = Same_Industry.find_same_industry(target["symbol"], target["name"], target.get("industry", ""))
    result.update(found, of=target["name"], use_ai=len(found["companies"]) < 3)
    if not result["use_ai"]:
        result["companies"], size = Market_Size.add_sizes(found["companies"], target["symbol"])
        result["base"] = {"symbol": target["symbol"], "name": target["name"], "size": size}
    return result


def _target(request, company):
    """The company whose competitors are wanted, or None if the request asks for something else."""
    match = next(filter(None, (pattern.search(request.strip(" .?!")) for pattern in PATTERNS)), None)
    if not match:
        return None
    name = match.group("name").strip(" .?!\"'")
    if THIS_COMPANY.match(name):
        return company if company.get("symbol") else None
    if company.get("symbol"):
        shown, asked = (Index_Members.plain_name(s, n) for s, n in ((company["symbol"], company["name"]), ("", name)))
        if asked and (asked == shown or name.lower() == company["name"].lower()):
            return company
    if CONDITION.search(" " + name + " "):
        return None  # "rivals of Allianz in Asia": the lists don't know such conditions
    return Yahoo_Finance.find_company(name)


def ask_ai(request, company="", known=(), base=""):
    """Return listed companies that the AI suggests.

    known   names that were already found
    base    symbol of the company whose market value the others are compared with
    """
    suggestions = _ask_ai(_checked(request), company[:100], known)
    with ThreadPoolExecutor(max_workers=4) as pool:
        listed = list(pool.map(lambda s: Yahoo_Finance.find_company(s["name"], s["ticker"]), suggestions))

    found = {match["symbol"]: match for match in listed if match}
    not_listed = [s["name"] for s, match in zip(suggestions, listed) if not match]
    companies, size = Market_Size.add_sizes(list(found.values()), base)
    return {"companies": companies, "not_listed": not_listed, "base_size": size}


def _checked(request):
    if not request.strip():
        raise SearchError("Type what you are looking for first.")
    return " ".join(request.split())[:300]


def _ask_ai(request, company, known):
    """Return the AI's suggestions as a list of names and tickers."""
    question = "Request: " + request
    if company:
        question += "\nCompany currently shown: " + company
    if known:
        question += "\nAlready found: " + ", ".join(str(name)[:60] for name in known[:40])
    answer = Local_AI.ask(INSTRUCTIONS, question, ANSWER_FORMAT)
    try:
        return [
            {"name": c["name"].strip(), "ticker": c["ticker"].strip()}
            for c in answer["companies"] if c["name"].strip()
        ]
    except (KeyError, TypeError, AttributeError):
        raise Local_AI.AIError("The AI gave an unusable answer. Try again or word it differently.")
