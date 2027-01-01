"""Keeps the user's portfolios in a file on this computer.

load()          returns {"version": 3, "portfolios": [...], "folder": "C:\\Users\\...\\Opulesco"}
save(content)   checks everything and saves it; returns the same as load()

One portfolio: {"id", "name", "purchases": [{"id", "symbol", "name", "kind", "exchange", "industry",
"shares", "price", "date", "costs"}], "sales": [the same]}. Prices are in euros per share.
A purchase can also have "fixed": true: its number of shares already contains all later free shares and splits.

The file is My_Portfolios.json in the folder "Opulesco" of the user's home folder. It isn't among the
program files, so replacing those never deletes it. The state before the last change is kept as
My_Portfolios_before.json. Nothing of this leaves the computer: Yahoo only sees the symbols.
Values and curves are calculated in Portfolio.js. It also checks that nobody sells more shares than they own,
because free shares, splits and spin-offs count there, too (Share_Events.js).
"""
import json
import math
import os
import re
import threading
from datetime import date, timedelta
from pathlib import Path

FOLDER = Path.home() / "Opulesco"
FILE_NAME = "My_Portfolios.json"
COPY_NAME = "My_Portfolios_before.json"
MOST_PORTFOLIOS = 50
MOST_PURCHASES = 2000  # in one portfolio, and as many sales
TEXTS = {"name": 120, "kind": 20, "exchange": 40, "industry": 80}  # the longest text for each

_lock = threading.Lock()


class PortfolioError(Exception):
    """A problem in words that can be shown to the user."""


def load():
    with _lock:
        return _answer(_read())


def save(content):
    portfolios = _check(content)
    with _lock:
        now = _read()
        if content.get("version") != now["version"]:
            raise PortfolioError("The portfolios were changed in another window. Reload this page, then try again.")
        new = {"version": now["version"] + 1, "portfolios": portfolios}
        _write(new)
        return _answer(new)


def _answer(content):
    return {**content, "folder": str(FOLDER)}


def _read():
    path = FOLDER / FILE_NAME
    try:
        content = json.loads(path.read_text(encoding="utf-8"))
        return {"version": int(content["version"]), "portfolios": _check(content)}
    except FileNotFoundError:
        return {"version": 0, "portfolios": []}
    except OSError as error:
        raise PortfolioError("The file %s can't be opened (%s)." % (path, error.strerror))
    except (ValueError, KeyError, TypeError, AttributeError, PortfolioError):
        # Never start again with an empty list: the next change would then overwrite everything
        raise PortfolioError(
            "The file %s is damaged. The state before the last change is in %s. To go back to it, delete the first "
            "file and rename the second one to %s." % (path, COPY_NAME, FILE_NAME))


def _write(content):
    """Write a new file first and then swap it in, so that a crash can't leave half a file."""
    path, new = FOLDER / FILE_NAME, FOLDER / (FILE_NAME + ".new")
    try:
        FOLDER.mkdir(parents=True, exist_ok=True)
        with open(new, "w", encoding="utf-8") as file:
            json.dump(content, file, ensure_ascii=False, indent=1)
            file.flush()
            os.fsync(file.fileno())
        if path.exists():
            (FOLDER / COPY_NAME).write_bytes(path.read_bytes())
        os.replace(new, path)
    except OSError as error:
        raise PortfolioError("Not saved. The folder %s can't be written to (%s)." % (FOLDER, error.strerror))


def _check(content):
    """Return clean portfolios, or stop with a message."""
    portfolios = content.get("portfolios") if isinstance(content, dict) else None
    if not isinstance(portfolios, list) or len(portfolios) > MOST_PORTFOLIOS:
        raise PortfolioError("At most %d portfolios are possible." % MOST_PORTFOLIOS)
    clean = []
    for portfolio in portfolios:
        name = " ".join(str(portfolio["name"]).split())[:60]
        purchases = portfolio["purchases"]
        if not name:
            raise PortfolioError("A portfolio needs a name.")
        if any(name.lower() == other["name"].lower() for other in clean):
            raise PortfolioError("There is already a portfolio called %s." % name)
        if not isinstance(purchases, list) or len(purchases) > MOST_PURCHASES:
            raise PortfolioError("A portfolio can have at most %d purchases." % MOST_PURCHASES)
        sales = portfolio.get("sales") or []  # files from older versions have none
        if not isinstance(sales, list) or len(sales) > MOST_PURCHASES:
            raise PortfolioError("A portfolio can have at most %d sales." % MOST_PURCHASES)
        purchases = [_check_entry(one, "buy") for one in purchases]
        sales = [_check_entry(one, "sell") for one in sales]
        clean.append({"id": _id(portfolio), "name": name, "purchases": purchases, "sales": sales})
    return clean


def _check_entry(one, kind):
    """kind is "buy" or "sell"."""
    symbol = str(one["symbol"])
    if not re.fullmatch(r"[A-Za-z0-9.^=&-]{1,20}", symbol):
        raise PortfolioError("%s isn't a valid symbol." % symbol[:20])
    name = str(one.get("name") or symbol)
    clean = {"id": _id(one), "symbol": symbol}
    clean.update({key: str(one.get(key) or "")[:length] for key, length in TEXTS.items()})
    clean["name"] = name[:TEXTS["name"]]
    for key, words in (("shares", "number of shares"), ("price", kind + " price"), ("costs", "costs")):
        value = one.get(key) or 0
        if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value) \
                or not 0 <= value < 1e12 or (value == 0 and key != "costs"):
            raise PortfolioError("The %s of %s must be a number above 0." % (words, name[:40]))
        clean[key] = value
    try:
        day = date.fromisoformat(str(one["date"]))
    except ValueError:
        raise PortfolioError("The %s date of %s is missing or impossible." % (kind, name[:40]))
    if not date(1970, 1, 1) <= day <= date.today() + timedelta(days=1):  # another time zone can be a day ahead
        raise PortfolioError("The %s date of %s must be between 1970 and today." % (kind, name[:40]))
    clean["date"] = day.isoformat()
    if one.get("fixed") is True:
        clean["fixed"] = True
    return clean


def _id(entry):
    text = str(entry["id"])
    if not re.fullmatch(r"[A-Za-z0-9-]{1,40}", text):
        raise PortfolioError("An entry has no valid number.")
    return text
