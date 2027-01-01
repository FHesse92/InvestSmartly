"""Asks the AI on this computer for companies that fit a request.

ask_ai(request, company, known, base)   for everything that Smart_Search.py can't look up itself

The AI only suggests names. Each one is then looked up on Yahoo Finance, and
names without a listed share (private or invented companies) are left out.
"""
from concurrent.futures import ThreadPoolExecutor

import Local_AI
import Market_Size
import Smart_Search
import Yahoo_Finance

INSTRUCTIONS = """You help an investor find listed companies to compare.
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


class SearchError(Exception):
    """A problem with the search, in words that can be shown to the user."""


def ask_ai(request, company="", known=(), base=""):
    """Return listed companies that the AI suggests.

    known   names that were already found
    base    symbol of the company whose market value the others are compared with
    """
    suggestions = _ask_ai(checked(request), company[:100], known)
    with ThreadPoolExecutor(max_workers=4) as pool:
        listed = list(pool.map(lambda s: Yahoo_Finance.find_company(s["name"], s["ticker"]), suggestions))

    found = {match["symbol"]: match for match in listed if match}
    not_listed = [s["name"] for s, match in zip(suggestions, listed) if not match]
    place, elsewhere = Smart_Search.place_of(request), []
    if place:  # a small AI often mixes up countries, so the stock exchange decides
        elsewhere = [match["name"] for match in found.values() if not Smart_Search.is_in(match, place)]
        found = {symbol: match for symbol, match in found.items() if Smart_Search.is_in(match, place)}
    companies, size = Market_Size.add_sizes(list(found.values()), base)
    return {"companies": companies, "not_listed": not_listed, "elsewhere": elsewhere,
            "place": place["name"] if place else "", "base_size": size}


def checked(request):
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
