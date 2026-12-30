"""Lets the AI on this computer put a comparison of key figures into words.

interpret(companies)                              the overall interpretation
answer(question, companies, background, history)  answers a question about it

companies = [{"symbol": ..., "name": ..., "industry": ...}, ...]

A small AI is good with words but poor with numbers. So this file prepares the
facts first: every value, who is highest and lowest, and the trend. Afterwards
it checks the answer and leaves out sentences with numbers that aren't in the facts.
"""
import re

import Fundamentals
import Local_AI
import Yahoo_Finance

MAX_COMPANIES = 6

# key, name, unit, and which direction is usually better ("" = depends)
FIGURES = [
    ("pe", "P/E ratio", "x", "lower is cheaper"),
    ("ev_ebit", "EV/EBIT", "x", "lower is cheaper"),
    ("fcf_yield", "Free cash flow yield", "%", "higher is cheaper"),
    ("pb", "Price-to-book", "x", "lower is cheaper"),
    ("ptbv", "Price-to-tangible-book", "x", "lower is cheaper"),
    ("margin", "Operating margin", "%", "higher is better"),
    ("roic", "Return on invested capital", "%", "higher is better"),
    ("roe", "Return on equity", "%", "higher is better, but debt pushes it up"),
    ("revenue_growth", "Revenue growth per year", "%", "higher is better"),
    ("eps_growth", "Growth of profit per share per year", "%", "higher is better"),
    ("net_debt_ebitda", "Net debt / EBITDA", "x", "lower is safer, below 0 means net cash"),
    ("interest_cover", "Interest coverage", "x", "higher is safer"),
    ("debt_equity", "Debt-to-equity", "x", "lower is safer"),
    ("equity_ratio", "Equity ratio", "%", "higher is safer, but banks and insurers are always low"),
    ("dividend_yield", "Dividend yield", "%", "very high can be a warning"),
    ("payout", "Payout ratio", "%", "above 100% can't last"),
    ("total_yield", "Dividends plus buybacks as a share of the price", "%", "higher means more is returned"),
    ("shares", "Change in number of shares per year", "%", "below 0 means buybacks"),
]
TRENDS = ("margin", "roic", "roe", "pe")

INSTRUCTIONS = """You explain a comparison of company key figures to a private investor in plain English.
Use only the facts given. Every number you write must be copied from the facts.
Rules:
- "overview": three to five sentences. Say what differs most between the companies, and what
  the price seems to reflect. Connect the figures, for example a high P/E with high returns and growth.
- "companies": for each company one sentence on its main strength and one on its main weakness.
  Use the company names exactly as given. A weakness can be a high price.
- "check_next": two or three short questions the figures can't answer and that are worth looking into.
- If the companies are in different industries, say that this limits the comparison.
- Take the notes seriously. "loss", "not used" and "no data" are not good or bad scores.
- The past doesn't predict the future. Never advise to buy, sell or hold, and make no forecasts.
Reply in JSON."""

ANSWER_FORMAT = {
    "type": "object",
    "properties": {
        "overview": {"type": "string"},
        "companies": {
            "type": "array",
            "maxItems": MAX_COMPANIES,
            "items": {
                "type": "object",
                "properties": {key: {"type": "string"} for key in ("name", "strength", "weakness")},
                "required": ["name", "strength", "weakness"],
            },
        },
        "check_next": {"type": "array", "items": {"type": "string"}, "maxItems": 3},
    },
    "required": ["overview", "companies", "check_next"],
}

QUESTION_INSTRUCTIONS = """You are a patient teacher who helps a private investor understand company key figures.
Answer the question directly, in plain English and short sentences, in 80 to 200 words.
Rules:
- If the reader is confused by a figure, start with the idea in one sentence. Then give a simple
  everyday example with small round numbers, clearly introduced with "Imagine". Then apply it to the
  companies, using only their numbers from the facts.
- Don't just repeat the background text; explain it differently.
- Numbers about the companies must be copied from the facts. Never calculate or guess new ones.
- If the facts can't answer the question, say so, and say where to look, such as the annual report.
- Never advise to buy, sell or hold, and make no forecasts.
- Separate paragraphs with a line break. No headings, lists or tables.
Reply in JSON."""

QUESTION_FORMAT = {"type": "object", "properties": {"answer": {"type": "string"}}, "required": ["answer"]}

ADVICE = re.compile(r"\b(buy|sell|hold on to|recommend\w*|should invest|good investment|bad investment)\b", re.I)


class InterpretationError(Exception):
    """A problem in words that can be shown to the user."""


def interpret(companies):
    """Return the AI's checked interpretation."""
    facts, names = _facts(companies[:MAX_COMPANIES])
    answer = Local_AI.ask(INSTRUCTIONS, facts, ANSWER_FORMAT, max_words=600)
    removed = []

    def checked(text):
        return keep_correct(text, facts, removed)

    result = {"overview": checked(answer.get("overview")), "companies": [], "check_next": []}
    for entry in answer.get("companies") or []:
        name = next((n for n in names if n.lower() == str(entry.get("name", "")).strip().lower()), None)
        strength, weakness = checked(entry.get("strength")), checked(entry.get("weakness"))
        if name and (strength or weakness) and name not in [c["name"] for c in result["companies"]]:
            result["companies"].append({"name": name, "strength": strength, "weakness": weakness})
    result["check_next"] = [text for text in map(checked, answer.get("check_next") or []) if text]
    result["removed"] = len(removed)
    if not result["overview"] and not result["companies"]:
        raise InterpretationError("The AI's answer didn't match the figures, so it isn't shown. Try again.")
    return result


def keep_correct(text, facts, removed):
    """Leave out sentences with buying advice or numbers that aren't in the facts; collect them in removed."""
    allowed, good = _numbers(facts), []
    for sentence in re.split(r"(?<=[.!?])\s+", str(text or "").strip()):
        wrong = any(not _is_known(number, allowed) for number in _numbers(sentence))
        if sentence and (wrong or ADVICE.search(sentence)):
            removed.append(sentence)
        elif sentence:
            good.append(sentence)
    return " ".join(good)


def answer(question, companies, background="", history=()):
    """Answer a question about the comparison or about a key figure.

    background   the explanations and calculations of the figures asked about
    history      earlier questions and answers: [{"question": ..., "answer": ...}, ...]
    """
    question = str(question).strip()[:500]
    if not question:
        raise InterpretationError("Type a question first.")
    facts, names = _facts(companies[:MAX_COMPANIES])
    text = "FACTS\n" + facts
    if background:
        text += "\n\nBACKGROUND\n" + str(background)[:6000]
    for earlier in list(history)[-2:]:
        text += "\n\nEARLIER QUESTION: %s\nYOUR ANSWER: %s" % (
            str(earlier.get("question", ""))[:300], str(earlier.get("answer", ""))[:900])
    allowed = _numbers(text)
    reply = Local_AI.ask(QUESTION_INSTRUCTIONS, text + "\n\nQUESTION: " + question, QUESTION_FORMAT, max_words=600)

    # Invented numbers are fine in an example, but not in a sentence about one of the companies
    short_names = [name.split()[0].lower() for name in names]
    paragraphs, removed = [], 0
    for paragraph in str(reply.get("answer") or "").splitlines():
        good = []
        for sentence in re.split(r"(?<=[.!?])\s+", paragraph.strip()):
            about_company = any(re.search(r"\b%s\b" % re.escape(name), sentence.lower()) for name in short_names)
            wrong = about_company and any(not _is_known(number, allowed) for number in _numbers(sentence))
            if wrong or ADVICE.search(sentence):
                removed += 1
            elif sentence:
                good.append(sentence)
        if good:
            paragraphs.append(" ".join(good))
    if not paragraphs:
        raise InterpretationError("The AI gave no usable answer. Try asking in other words.")
    return {"answer": "\n".join(paragraphs), "removed": removed}


def _facts(companies):
    """Write all figures as text, one line per figure, with the highest and lowest named."""
    found = []
    for company in companies:
        try:
            data = Fundamentals.get_fundamentals(
                company["symbol"], company.get("industry", ""), company["name"])
        except Yahoo_Finance.YahooError:
            continue
        found.append((company["name"], company.get("industry", ""), data))
    if not found:
        raise InterpretationError("There are no company accounts to interpret.")

    lines = ["Companies:"]
    for name, industry, data in found:
        lines.append("- %s (industry: %s)" % (name, industry or "unknown"))
        lines += ["  Note: " + note for note in data["notes"]]

    lines.append("\nKey figures, last twelve months at today's share price:")
    for key, title, unit, meaning in FIGURES:
        values = [(name, data["now"].get(key)) for name, _, data in found]
        numbers = [value for _, value in values if isinstance(value, float)]
        parts = []
        for name, value in values:
            text = as_text(value, unit)
            if len(numbers) > 1 and isinstance(value, float):
                text += " (highest)" if value == max(numbers) else " (lowest)" if value == min(numbers) else ""
            parts.append(name + " " + text)
        if numbers:
            lines.append("- %s [%s]: %s" % (title, meaning, "; ".join(parts)))

    for name, _, data in found:
        reported = data.get("insurance") or {}
        solvency, combined = reported.get("solvency"), reported.get("combined")
        if solvency:
            lines.append("- %s, solvency ratio (%s) [above 100%% is required, higher is safer]: %s%% on %s" % (
                name, solvency["rule"], format(solvency["value"], "g"), solvency["date"]))
        if combined:
            lines.append("- %s, combined ratio %s [below 100%% is a profit, lower is better]: %s%%, %s" % (
                name, "(%s)" % combined["business"] if combined["business"] else "",
                format(combined["value"], "g"), combined["period"]))

    lines.append("\nTrend, end of financial year:")
    for key, title, unit, _ in FIGURES:
        for name, _, data in found if key in TRENDS else []:
            years = [(y["date"][:4], y[key]) for y in data["years"] if isinstance(y.get(key), float)]
            if len(years) > 1:
                lines.append("- %s, %s: %s in %s, %s in %s" % (
                    name, title, as_text(years[0][1], unit), years[0][0], as_text(years[-1][1], unit), years[-1][0]))
    return "\n".join(lines), [name for name, _, _ in found]


def as_text(value, unit):
    if not isinstance(value, float):
        return value or "no data"
    return "%.1f%%" % (value * 100) if unit == "%" else "%.1f" % value


def _numbers(text):
    """All numbers in a text as (number, unit), with unit "%", "money" or "".

    Signs are left out: 'fell 2.2%' and '-2.2%' mean the same.
    """
    text = re.sub(r"(?<=\d),(?=\d{3}\b)", "", text)  # 1,000 -> 1000
    found = re.findall(r"(?<![\w.])(\d+(?:\.\d+)?)\s*(%|percent\b|(?:m|b|tr)illion\b)?", text, re.I)
    return [(float(number), "%" if unit.lower() in ("%", "percent") else "money" if unit else "")
            for number, unit in found]


def _is_known(number, allowed):
    """Accept exact and rounded numbers from the facts, and small counts such as '2 companies'."""
    value, unit = number
    if unit == "" and value.is_integer() and (value <= 6 or value == 100):
        return True
    return any(
        unit == known_unit and (abs(value - known) < 0.051 or (value.is_integer() and abs(value - known) <= 0.5))
        for known, known_unit in allowed)
