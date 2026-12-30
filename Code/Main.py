"""Opulesco: pick a company, search for competitors, compare prices and accounts.

Run this file to start the program. It opens the GUI in your browser.
Needs Python 3.8 or newer and an internet connection. The competitor search and
the explanations also need Ollama; Local_AI.py explains the setup.

Main.py                starts the program and connects the GUI to the data
Yahoo_Finance.py       all calls to Yahoo Finance
Fundamentals.py        calculates key figures such as the P/E ratio
Index_Members.py       finds out which companies belong to an index
Insurance_Figures.py   solvency and combined ratios of insurers, from company reports
Official_Reports.py    accounts from the US regulator SEC, to fill gaps and to check Yahoo
Interpretation.py      lets the AI put the key figures into words
Connection.py          connects the news of a period with the key figures
Company_Descriptions.py  finds a one-line description of companies in Wikipedia
Competitor_Search.py   finds competitors, from Same_Industry.py or with the AI
Same_Industry.py       finds companies of the same industry in the index lists
Market_Size.py         calculates the market value of companies
Business_Match.py      estimates with the AI how much two businesses match
Period_Analysis.py     finds and explains the key dates of a selected period
Market_Indexes.py      chooses the index the companies are compared with
News_Search.py         finds news articles
Local_AI.py            talks to the AI on this computer (Ollama)
GUI.html               what you see in the browser
Opulesco.svg, .ico     the icon in the program, and for a Windows shortcut
"""
import json
import threading
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import parse_qsl, urlsplit

import Business_Match
import Company_Descriptions
import Competitor_Search
import Connection
import Fundamentals
import Index_Members
import Insurance_Figures
import Interpretation
import Local_AI
import Market_Indexes
import Official_Reports
import Period_Analysis
import Yahoo_Finance

FOLDER = Path(__file__).resolve().parent
HOST = "127.0.0.1"  # reachable from this computer only
ICONS = {"/Opulesco.svg": "image/svg+xml", "/Opulesco.ico": "image/x-icon"}
PORTS = range(8765, 8785)  # the first free one is used


def explain_day(args):
    """Turn the GUI's text values into numbers and ask for an explanation."""
    market_change = args.get("market_change")
    return Period_Analysis.explain_day(
        args["symbol"], args["name"], args["date"], float(args["change"]),
        args.get("market", ""), float(market_change) if market_change else None)


def answer_question(args):
    """Hand a question about the key figures to the AI."""
    return Interpretation.answer(
        args.get("question", ""), json.loads(args.get("companies", "[]")),
        args.get("background", ""), json.loads(args.get("history", "[]")))


def stop_ai(args):
    """Stop the AI's work on a request, named by the GUI when it was sent."""
    if args.get("job"):
        Local_AI.stop_job(args["job"])
    return {}


# What the GUI can ask for: address -> function that returns the answer
DATA_REQUESTS = {
    "/api/history": lambda args: Yahoo_Finance.get_price_history(args.get("symbol", "")),
    "/api/fundamentals": lambda args: Fundamentals.get_fundamentals(
        args.get("symbol", ""), args.get("industry", ""), args.get("name", "")),
    "/api/interpretation": lambda args: Interpretation.interpret(json.loads(args.get("companies", "[]"))),
    "/api/question": answer_question,
    "/api/stop": stop_ai,
    "/api/indexes": lambda args: Market_Indexes.choose(json.loads(args.get("companies", "[]"))),
    "/api/index_members": lambda args: Index_Members.find_members(
        args.get("index", ""), json.loads(args.get("companies", "[]"))),
    "/api/exchange_rate": lambda args: Yahoo_Finance.get_euro_rate(args.get("currency", "")),
    "/api/search": lambda args: Yahoo_Finance.search_companies(args.get("q", "")),
    "/api/descriptions": lambda args: Company_Descriptions.describe(json.loads(args.get("companies", "[]"))),
    "/api/competitors": lambda args: Competitor_Search.find_competitors(
        args.get("request", ""), json.loads(args.get("company", "{}"))),
    "/api/competitors_ai": lambda args: Competitor_Search.ask_ai(
        args.get("request", ""), args.get("company", ""), json.loads(args.get("known", "[]")),
        args.get("base", "")),
    "/api/cross_check": lambda args: Official_Reports.cross_check(args["symbol"], args.get("name", "")),
    "/api/business_match": lambda args: Business_Match.compare(
        json.loads(args.get("company", "{}")), json.loads(args.get("base", "{}"))),
    "/api/key_dates": lambda args: Period_Analysis.find_key_dates(
        args.get("symbols", "").split(","), args.get("start", ""), args.get("end", ""),
        json.loads(args.get("names", "{}"))),
    "/api/explain_day": explain_day,
    "/api/price_drivers": lambda args: Connection.calculate(
        json.loads(args.get("companies", "[]")), args.get("start", ""), args.get("end", "")),
    "/api/connect": lambda args: Connection.connect(
        json.loads(args.get("companies", "[]")), args.get("start", ""), args.get("end", "")),
}

# Problems that are shown to the user in plain words
KNOWN_PROBLEMS = (
    Official_Reports.ReportError, Insurance_Figures.InsuranceError,
    Yahoo_Finance.YahooError, Competitor_Search.SearchError, Local_AI.AIError, Period_Analysis.PeriodError,
    Interpretation.InterpretationError, Connection.ConnectionProblem)


class RequestHandler(BaseHTTPRequestHandler):
    """Answers the browser: sends the GUI page and the data it asks for."""

    def do_GET(self):
        host = (self.headers.get("Host") or "").split(":")[0]
        if host not in (HOST, "localhost"):  # ignore requests from other websites
            return self.send_json(403, {"error": "Not allowed"})

        url = urlsplit(self.path)
        if url.path == "/":
            return self.send(200, (FOLDER / "GUI.html").read_bytes(), "text/html; charset=utf-8")
        if url.path in ICONS:
            return self.send(200, (FOLDER / url.path[1:]).read_bytes(), ICONS[url.path])
        if url.path not in DATA_REQUESTS:
            return self.send_json(404, {"error": "Not found"})
        args = dict(parse_qsl(url.query))
        if url.path != "/api/stop":
            Local_AI.start_job(args.get("job", ""))
        try:
            self.send_json(200, DATA_REQUESTS[url.path](args))
        except KNOWN_PROBLEMS as error:
            self.send_json(502, {"error": str(error)})
        except (KeyError, ValueError):
            self.send_json(400, {"error": "Something in this request was missing or unreadable."})

    def do_POST(self):
        """Save insurance figures. Only the program's own page may do this."""
        host = self.headers.get("Host") or ""
        if (host.split(":")[0] not in (HOST, "localhost") or self.headers.get("Origin") != "http://" + host
                or self.headers.get("Content-Type") != "application/json"):
            return self.send_json(403, {"error": "Not allowed"})
        try:
            length = int(self.headers.get("Content-Length") or 0)
            if self.path != "/api/insurance_figures" or not 0 < length < 5000:
                return self.send_json(404, {"error": "Not found"})
            self.send_json(200, Insurance_Figures.save_figures(json.loads(self.rfile.read(length))))
        except Insurance_Figures.InsuranceError as error:
            self.send_json(400, {"error": str(error)})
        except (ValueError, AttributeError):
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
    for name in ("GUI.html", "Opulesco.svg", "Opulesco.ico"):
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
