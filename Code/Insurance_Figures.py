"""Solvency and combined ratios of insurers. Yahoo doesn't have them, and no free data service does.

get_figures(symbol)    {"solvency": {...} or None, "combined": {...} or None, "note": ..., "own": True/False}
save_figures(entry)    stores figures typed in by the user

Insurance_Figures.json     comes with the program: taken from company reports, each with its source
My_Insurance_Figures.json  typed in by the user; these come first and survive an update of the program
"""
import json
import re
from datetime import date
from pathlib import Path

SUPPLIED_FILE = Path(__file__).with_name("Insurance_Figures.json")
OWN_FILE = Path(__file__).with_name("My_Insurance_Figures.json")
OLD_AFTER_DAYS = 200
RULES = ("Solvency II", "Swiss Solvency Test", "Other")


class InsuranceError(Exception):
    """A problem in words that can be shown to the user."""


def get_figures(symbol):
    supplied, own = _read(SUPPLIED_FILE).get(symbol) or {}, _read(OWN_FILE).get(symbol) or {}
    result = {name: own.get(name) or supplied.get(name) for name in ("solvency", "combined")}
    result["note"] = "" if own.get("solvency") else supplied.get("note", "")
    result["own"] = bool(own)
    if result["solvency"]:
        age = (date.today() - date.fromisoformat(result["solvency"]["date"])).days
        result["solvency"] = dict(result["solvency"], old=age > OLD_AFTER_DAYS)
    return result


def save_figures(entry):
    """Store one insurer's figures. A field left empty keeps the value supplied with the program."""
    symbol = str(entry.get("symbol", ""))
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise InsuranceError("Choose an insurer first.")
    source = str(entry.get("source", "")).strip()[:500]
    if source and not re.match(r"https?://", source):
        raise InsuranceError("The link must start with https://")

    figures = {}
    solvency = _number(entry.get("solvency"), 20, 1000, "The solvency ratio")
    if solvency is not None:
        try:
            day = date.fromisoformat(str(entry.get("date", "")))
        except ValueError:
            raise InsuranceError("Add the date the solvency ratio is from.")
        if day > date.today():
            raise InsuranceError("The date is in the future.")
        rule = entry.get("rule") if entry.get("rule") in RULES else RULES[0]
        figures["solvency"] = {"value": solvency, "rule": rule, "date": day.isoformat(), "source": source}
    combined = _number(entry.get("combined"), 20, 300, "The combined ratio")
    if combined is not None:
        period = " ".join(str(entry.get("period", "")).split())[:60]
        if not period:
            raise InsuranceError("Add the period of the combined ratio, such as 2026.")
        figures["combined"] = {"value": combined, "period": period, "business": "", "source": source}

    # A value the user left as it was keeps its source, and still follows updates of the program
    saved = _read(OWN_FILE)
    before, shown = saved.pop(symbol, None) or {}, get_figures(symbol)
    for name, when in (("solvency", "date"), ("combined", "period")):
        old, new = shown[name], figures.get(name)
        if old and new and (old["value"], old[when]) == (new["value"], new[when]) and (
                name == "combined" or old["rule"] == new["rule"]):
            del figures[name]
            if name in before:
                figures[name] = before[name]
    if figures:
        saved[symbol] = figures
    try:
        with open(OWN_FILE, "w", encoding="utf-8") as file:
            json.dump(saved, file, indent=2, ensure_ascii=False)
    except OSError:
        raise InsuranceError("The file My_Insurance_Figures.json couldn't be written.")
    return get_figures(symbol)


def _number(text, low, high, name):
    text = str(text or "").replace(",", ".").replace("%", "").strip()
    if not text:
        return None
    try:
        value = float(text)
    except ValueError:
        raise InsuranceError(name + " must be a number.")
    if not low <= value <= high:
        raise InsuranceError("%s should be between %d and %d." % (name, low, high))
    return value


def _read(path):
    try:
        with open(path, encoding="utf-8") as file:
            content = json.load(file)
        return content if isinstance(content, dict) else {}
    except (OSError, ValueError):
        return {}
