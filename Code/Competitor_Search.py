"""Finds competitors with the AI on this computer.

find_competitors(request, company)   e.g. "Find competitor companies to Trane"

The AI only suggests names. Each one is then looked up on Yahoo Finance, and
names without a listed share (private or invented companies) are left out.
"""
from concurrent.futures import ThreadPoolExecutor

import Local_AI
import Yahoo_Finance

INSTRUCTIONS = """You help an investor find listed companies to compare.
Answer the request with up to 12 companies, the closest matches first.
Rules:
- For competitors, name companies that sell the same kind of products or services.
- Only companies whose own shares trade on a stock exchange today, from any country.
- No private companies, no subsidiaries, and not the company asked about.
- "name" is the full company name, "ticker" its symbol on its home stock exchange.
- Only name companies you are sure about. Fewer is better than wrong.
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


def find_competitors(request, company=""):
    """Return listed companies that answer the request.

    request   what the user typed
    company   the company currently shown, for requests like "find its rivals"
    """
    if not request.strip():
        raise SearchError("Type what you are looking for first.")

    suggestions = _ask_ai(request.strip()[:300], company[:100])
    with ThreadPoolExecutor(max_workers=4) as pool:
        listed = list(pool.map(lambda s: Yahoo_Finance.find_company(s["name"], s["ticker"]), suggestions))

    found = {match["symbol"]: match for match in listed if match}
    not_listed = [s["name"] for s, match in zip(suggestions, listed) if not match]
    return {"companies": list(found.values()), "not_listed": not_listed}


def _ask_ai(request, company):
    """Return the AI's suggestions as a list of names and tickers."""
    question = "Request: " + request
    if company:
        question += "\nCompany currently shown: " + company
    answer = Local_AI.ask(INSTRUCTIONS, question, ANSWER_FORMAT)
    try:
        return [
            {"name": c["name"].strip(), "ticker": c["ticker"].strip()}
            for c in answer["companies"] if c["name"].strip()
        ]
    except (KeyError, TypeError, AttributeError):
        raise Local_AI.AIError("The AI gave an unusable answer. Try again or word it differently.")
