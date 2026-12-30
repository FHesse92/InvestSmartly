"""Solvency and combined ratios of insurers. Yahoo doesn't have them, and no free data service does.

get_figures(symbol)    {"solvency": {...} or None, "combined": {...} or None, "note": ..., "own": True/False}

Insurance_Figures.json     comes with the program: taken from company reports, each with its source
My_Insurance_Figures.json  optional, same layout: your own figures, which come first
"""
import json
from datetime import date
from pathlib import Path

SUPPLIED_FILE = Path(__file__).with_name("Insurance_Figures.json")
OWN_FILE = Path(__file__).with_name("My_Insurance_Figures.json")
OLD_AFTER_DAYS = 200


def get_figures(symbol):
    supplied, own = _read(SUPPLIED_FILE).get(symbol) or {}, _read(OWN_FILE).get(symbol) or {}
    result = {name: own.get(name) or supplied.get(name) for name in ("solvency", "combined")}
    result["note"] = "" if own.get("solvency") else supplied.get("note", "")
    result["own"] = bool(own)
    if result["solvency"]:
        age = (date.today() - date.fromisoformat(result["solvency"]["date"])).days
        result["solvency"] = dict(result["solvency"], old=age > OLD_AFTER_DAYS)
    return result


def _read(path):
    try:
        with open(path, encoding="utf-8") as file:
            content = json.load(file)
        return content if isinstance(content, dict) else {}
    except (OSError, ValueError):
        return {}
