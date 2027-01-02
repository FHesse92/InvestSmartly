"""Opulesco: search for companies, compare prices and accounts.

Run this file to start the program. It opens the GUI in your browser.
Needs Python 3.8 or newer and an internet connection. Free questions in the
search field and the explanations also need Ollama; Shared.py explains the setup.

Main.py             starts the program and connects the GUI to the scripts below
Shared.py           what several scripts need: the AI on this computer, news, index members, files
Yahoo_Finance.py    all calls to Yahoo Finance
Company_Search.py   the left side: search, descriptions, pie charts and matching businesses

One script for each tab:
Share_Price.py      the key dates of a period and the news behind them
Compare_Growth.py   the index that the companies are compared with
Risk.py             fluctuation, largest falls and common movement
Fundamentals.py     key figures such as the P/E ratio, and the questions to the AI
Scenarios.py        prices for the user's own assumptions
Portfolio.py        keeps the portfolios and looks for spin-offs

GUI.html            what you see in the browser
Portfolio.js        the Portfolio tab in the browser, with splits, spin-offs and taxes
Company_Data.json   business areas and insurers' figures from company reports
Opulesco.svg, .ico  the icon in the program, and for a Windows shortcut
"""
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import Company_Search
import Compare_Growth
import Fundamentals
import Portfolio
import Risk
import Scenarios
import Share_Price
import Shared
import Yahoo_Finance

FOLDER = Path(__file__).resolve().parent
HOST = "127.0.0.1"  # reachable from this computer only
OTHER_FILES = {"/Opulesco.svg": "image/svg+xml", "/Opulesco.ico": "image/x-icon",
               "/Portfolio.js": "text/javascript; charset=utf-8"}
MOST_BYTES = 5_000_000  # in what the GUI sends to be saved
PORTS = range(8765, 8785)  # the first free one is used


def explain_day(args):
    """Turn the GUI's text values into numbers and ask for an explanation."""
    market_change = args.get("market_change")
    return Share_Price.explain_day(
        args["symbol"], args["name"], args["date"], float(args["change"]),
        args.get("market", ""), float(market_change) if market_change else None)


def answer_question(args):
    """Hand a question about the key figures to the AI."""
    return Fundamentals.answer_question(
        args.get("question", ""), json.loads(args.get("companies", "[]")),
        args.get("background", ""), json.loads(args.get("history", "[]")))


def refresh(args):
    """Forget Yahoo's answers, so that everything is asked again."""
    Yahoo_Finance.forget()
    Portfolio.forget_spin_offs()
    return {}


def stop_ai(args):
    """Stop the AI's work on a request, named by the GUI when it was sent."""
    if args.get("job"):
        Shared.stop_job(args["job"])
    return {}


# What the GUI can ask for: address -> function that returns the answer
DATA_REQUESTS = {
    "/api/history": lambda args: Yahoo_Finance.get_price_history(args.get("symbol", "")),
    "/api/fundamentals": lambda args: Fundamentals.get_fundamentals(
        args.get("symbol", ""), args.get("industry", ""), args.get("name", "")),
    "/api/interpretation": lambda args: Fundamentals.interpret(json.loads(args.get("companies", "[]"))),
    "/api/question": answer_question,
    "/api/stop": stop_ai,
    "/api/indexes": lambda args: Compare_Growth.choose_indexes(json.loads(args.get("companies", "[]"))),
    "/api/risk": lambda args: Risk.calculate(
        json.loads(args["items"]), float(args["start"]), float(args["end"]), bool(args.get("euro"))),
    "/api/scenario_start": lambda args: Scenarios.get_start(
        args["symbol"], args.get("name", ""), args.get("industry", ""), bool(args.get("euro"))),
    "/api/scenario": lambda args: Scenarios.calculate(json.loads(args["request"])),
    "/api/index_members": lambda args: Shared.find_members(
        args.get("index", ""), json.loads(args.get("companies", "[]"))),
    "/api/exchange_rate": lambda args: Yahoo_Finance.get_euro_rate(args.get("currency", "")),
    "/api/search": lambda args: Yahoo_Finance.search_companies(args.get("q", "")),
    "/api/securities": lambda args: Yahoo_Finance.search_companies(args.get("q", ""), funds=True),
    "/api/profile": lambda args: Yahoo_Finance.get_profile(args.get("symbol", ""), args.get("name", "")),
    "/api/splits": lambda args: Yahoo_Finance.get_splits(args.get("symbol", "")),
    "/api/refresh": refresh,
    "/api/spin_offs_own": lambda args: Portfolio.own_spins(),
    "/api/spin_offs": lambda args: Portfolio.check_spin_offs(
        args["symbol"], args["name"], args.get("other", ""), args["since"]),
    "/api/portfolios": lambda args: Portfolio.load(),
    "/api/descriptions": lambda args: Company_Search.describe(json.loads(args.get("companies", "[]"))),
    "/api/find": lambda args: Company_Search.find(
        args.get("request", ""), json.loads(args.get("company", "{}"))),
    "/api/competitors_ai": lambda args: Company_Search.ask_ai_for_companies(
        args.get("request", ""), args.get("company", ""), json.loads(args.get("known", "[]")),
        args.get("base", "")),
    "/api/cross_check": lambda args: Fundamentals.cross_check(args["symbol"], args.get("name", "")),
    "/api/business_match": lambda args: Company_Search.compare_businesses(
        json.loads(args.get("company", "{}")), json.loads(args.get("base", "{}"))),
    "/api/business_areas": lambda args: Company_Search.get_areas(
        {"symbol": args["symbol"], "name": args.get("name", ""), "industry": args.get("industry", "")}),
    "/api/key_dates": lambda args: Share_Price.find_key_dates(
        args.get("symbols", "").split(","), args.get("start", ""), args.get("end", ""),
        json.loads(args.get("names", "{}"))),
    "/api/explain_day": explain_day,
    "/api/price_drivers": lambda args: Share_Price.calculate_drivers(
        json.loads(args.get("companies", "[]")), args.get("start", ""), args.get("end", "")),
    "/api/connect": lambda args: Share_Price.connect_news(
        json.loads(args.get("companies", "[]")), args.get("start", ""), args.get("end", "")),
}

# Problems that are shown to the user in plain words
KNOWN_PROBLEMS = (
    Fundamentals.ReportError, Yahoo_Finance.YahooError, Company_Search.SearchError,
    Shared.AIError, Share_Price.PeriodError, Portfolio.PortfolioError,
    Fundamentals.InterpretationError, Share_Price.ConnectionProblem)


class RequestHandler(BaseHTTPRequestHandler):
    """Answers the browser: sends the GUI page and the data it asks for."""

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in (HOST, "localhost"):  # ignore requests from other websites
            return self.send_json(403, {"error": "Not allowed"})

        url = urlsplit(self.path)
        if url.path == "/":
            return self.send(200, (FOLDER / "GUI.html").read_bytes(), "text/html; charset=utf-8")
        if url.path in OTHER_FILES:
            return self.send(200, (FOLDER / url.path[1:]).read_bytes(), OTHER_FILES[url.path])
        if url.path not in DATA_REQUESTS:
            return self.send_json(404, {"error": "Not found"})
        args = dict(parse_qsl(url.query))
        if url.path != "/api/stop":
            Shared.start_job(args.get("job", ""))
        try:
            self.send_json(200, DATA_REQUESTS[url.path](args))
        except KNOWN_PROBLEMS as error:
            self.send_json(502, {"error": str(error)})
        except (KeyError, ValueError):
            self.send_json(400, {"error": "Something in this request was missing or unreadable."})

    def do_POST(self):
        """Save the portfolios. Only the GUI itself may do that, not another website open in the browser."""
        host = self.headers.get("Host") or ""
        if (host.split(":")[0] not in (HOST, "localhost") or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"):
            return self.send_json(403, {"error": "Not allowed"})
        if self.path not in ("/api/portfolios", "/api/spin_offs_checked", "/api/spin_offs_own"):
            return self.send_json(404, {"error": "Not found"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if not 0 < length <= MOST_BYTES:
                return self.send_json(413, {"error": "That is too much to save at once."})
            content = json.loads(self.rfile.read(length))
            if self.path == "/api/spin_offs_checked":
                return self.send_json(200, Portfolio.mark_checked(list(content["keys"])))
            if self.path == "/api/spin_offs_own":
                return self.send_json(200, Portfolio.change_spins(content))
            self.send_json(200, Portfolio.save(content))
        except Portfolio.PortfolioError as error:
            self.send_json(409, {"error": str(error)})
        except OSError as error:
            self.send_json(409, {"error": "Not saved (%s)." % error.strerror})
        except (KeyError, ValueError, TypeError, AttributeError):
            self.send_json(400, {"error": "Something in this request was missing or unreadable."})

    def send_json(self, status, content):
        self.send(status, json.dumps(content).encode("utf-8"), "application/json")

    def send(self, status, body, content_type):
        try:
            self.send_response(status)
            self.send_header("Content-Type", content_type)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            self.end_headers()
            self.wfile.write(body)
        except ConnectionError:
            pass  # the browser tab was closed or reloaded

    def log_message(self, *args):
        pass  # keep the program window quiet


class Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = False


def start_server():
    """Start on the first free port."""
    for port in PORTS:
        try:
            return Server((HOST, port), RequestHandler)
        except OSError:
            continue
    raise SystemExit("No free port found. Restart the computer and try again.")


def main():
    for name in ("GUI.html", "Portfolio.js", "Company_Data.json", "Opulesco.svg", "Opulesco.ico"):
        if not (FOLDER / name).exists():
            input(name + " is missing. Keep all files in the same folder. Press Enter to close.")
            return

    server = start_server()
    address = "http://%s:%d/" % (HOST, server.server_port)
    print("Opulesco is running at", address)
    print("Keep this window open while you use it. Close it to stop.")
    threading.Timer(0.5, webbrowser.open, [address]).start()
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("Stopped.")
    finally:
        server.server_close()


if __name__ == "__main__":
    main()
