"""Chooses the stock market index that companies are best compared with.

choose(companies)   returns the fitting indexes, each with a short explanation

companies = [{"symbol": ..., "name": ...}, ...]

Each company gets the largest index that contains it, according to Index_Members.py. If it is in
none, it gets the index of its stock exchange. If companies would need different European
indexes, they share the STOXX Europe 600, so that the chart stays readable.
"""
import Index_Members

# id: name, Yahoo symbol without dividends, symbol with dividends (if Yahoo has it), country, explanation
INDEXES = {
    "sp500": ("S&P 500", "^GSPC", "^SP500TR", "the USA",
              "About 500 of the largest US companies. The biggest ones, mostly technology companies, count most."),
    "dax": ("DAX", "^GDAXIP", "^GDAXI", "Germany",
            "The 40 largest companies on the German stock exchange, such as SAP, Siemens and Allianz."),
    "ftse": ("FTSE 100", "^FTSE", "", "the United Kingdom",
             "The 100 largest companies on the London Stock Exchange. Many of them earn most of their money abroad."),
    "cac": ("CAC 40", "^FCHI", "", "France",
            "40 of the largest companies on the Paris stock exchange. Luxury goods play a big part."),
    "aex": ("AEX", "^AEX", "", "the Netherlands",
            "The most traded large companies on the Amsterdam stock exchange. ASML has a lot of weight."),
    "bel": ("BEL 20", "^BFX", "", "Belgium", "20 of the largest companies on the Brussels stock exchange."),
    "mib": ("FTSE MIB", "FTSEMIB.MI", "", "Italy",
            "40 of the largest companies on the Milan stock exchange. Banks play a big part."),
    "ibex": ("IBEX 35", "^IBEX", "", "Spain", "The 35 most traded companies on the Spanish stock exchange."),
    "smi": ("SMI", "^SSMI", "", "Switzerland",
            "The 20 largest Swiss companies. Nestlé, Novartis and Roche have a lot of weight."),
    "atx": ("ATX", "^ATX", "", "Austria", "The 20 largest companies on the Vienna stock exchange."),
    "omxs": ("OMX Stockholm 30", "^OMX", "", "Sweden", "The 30 most traded companies on the Stockholm stock exchange."),
    "omxc": ("OMX Copenhagen 25", "^OMXC25", "", "Denmark",
             "25 of the largest companies on the Copenhagen stock exchange."),
    "stoxx": ("STOXX Europe 600", "^STOXX", "", "Europe",
              "600 large, medium and small companies from 17 European countries, including the UK and Switzerland."),
    "nikkei": ("Nikkei 225", "^N225", "", "Japan",
               "225 large companies on the Tokyo stock exchange. Shares with a high price count most, not large companies."),
    "hsi": ("Hang Seng", "^HSI", "", "Hong Kong",
            "The largest companies on the Hong Kong stock exchange, many of them from mainland China."),
    "tsx": ("S&P/TSX Composite", "^GSPTSE", "", "Canada",
            "Most of the larger companies on the Toronto stock exchange. Banks and energy play a big part."),
    "asx": ("S&P/ASX 200", "^AXJO", "", "Australia",
            "The 200 largest companies on the Australian stock exchange. Banks and mining play a big part."),
    "nifty": ("Nifty 50", "^NSEI", "", "India", "50 of the largest companies on the National Stock Exchange of India."),
    "taiex": ("TAIEX", "^TWII", "", "Taiwan",
              "Almost all companies on the Taiwan stock exchange. The chip maker TSMC has a lot of weight."),
    "kospi": ("KOSPI", "^KS11", "", "South Korea",
              "All companies on the main Korean market. Samsung Electronics has a lot of weight."),
}
EUROPE = {"dax", "ftse", "cac", "aex", "bel", "mib", "ibex", "smi", "atx", "omxs", "omxc", "stoxx"}

BY_NAME = {data[0]: index for index, data in INDEXES.items()}


def choose(companies):
    """Return the indexes. "symbols" says which companies each one is for, "members" which are in it.

    "sure" is False if the member lists couldn't be read, so that a better answer may come later.
    """
    chosen, members, sure = {}, set(), True
    for company in companies:
        name, is_member, certain = Index_Members.find_largest(company)
        sure = sure and certain
        if name:
            chosen[company["symbol"]] = BY_NAME[name]
            if is_member:
                members.add(company["symbol"])
    if len(EUROPE & set(chosen.values())) > 1:
        chosen = {symbol: "stoxx" if index in EUROPE else index for symbol, index in chosen.items()}
        shared = [c for c in companies if chosen.get(c["symbol"]) == "stoxx"]
        members = {s for s in members if chosen[s] != "stoxx"} | set(
            Index_Members.find_members("STOXX Europe 600", shared)["in"])

    result = []
    for index in dict.fromkeys(chosen.values()):
        name, price, total, country, about = INDEXES[index]
        symbols = [symbol for symbol, its_index in chosen.items() if its_index == index]
        result.append({
            "name": name, "price": price, "total": total, "about": about, "place": country, "sure": sure,
            "symbols": symbols, "members": [symbol for symbol in symbols if symbol in members],
        })
    return result
