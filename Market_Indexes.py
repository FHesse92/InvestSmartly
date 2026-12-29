"""Chooses the stock market index that companies are best compared with.

choose(symbols)   returns the fitting indexes, each with a short explanation

The stock exchange decides, seen from the ending of the symbol: ALV.DE is traded
in Germany, so it is compared with the DAX. Companies from several European
countries share one index, the STOXX Europe 600, so that the chart stays readable.
"""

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

# Ending of the symbol -> index. No ending means the USA.
BY_ENDING = {
    "": "sp500", "L": "ftse", "PA": "cac", "AS": "aex", "BR": "bel", "MI": "mib", "MC": "ibex", "SW": "smi",
    "VI": "atx", "ST": "omxs", "CO": "omxc", "T": "nikkei", "HK": "hsi", "TO": "tsx", "V": "tsx", "AX": "asx",
    "NS": "nifty", "BO": "nifty", "TW": "taiex", "KS": "kospi",
    **dict.fromkeys("DE F MU BE DU HM HA SG".split(), "dax"),
    **dict.fromkeys("OL HE IR LS WA".split(), "stoxx"),
}


def choose(symbols):
    """Return the indexes for these companies. "symbols" says which companies each one is for."""
    chosen = {}
    for symbol in dict.fromkeys(filter(None, symbols)):
        index = BY_ENDING.get(symbol.rpartition(".")[2] if "." in symbol else "")
        if index:
            chosen[symbol] = index
    mixed = len(EUROPE & set(chosen.values())) > 1
    if mixed:
        chosen = {symbol: "stoxx" if index in EUROPE else index for symbol, index in chosen.items()}

    result = []
    for index in dict.fromkeys(chosen.values()):
        name, price, total, country, about = INDEXES[index]
        result.append({
            "name": name, "price": price, "total": total, "about": about,
            "place": "different European countries" if index == "stoxx" and mixed else country,
            "symbols": [symbol for symbol, its_index in chosen.items() if its_index == index],
        })
    return result
