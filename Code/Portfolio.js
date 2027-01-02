// The Portfolio view: purchases, table and curves of the user's own shares and ETFs.
//
// GUI.html calls createPortfolio(tools) once and show() each time the view is opened.
// Portfolio.py saves the purchases in a file on this computer. Prices come through GUI.html's
// load() from Yahoo_Finance.py. Everything is calculated here, in euros.
//
// How it is calculated
//   Value      shares × price × exchange rate, day by day, from the day of purchase
//   Paid in    shares × buy price + costs of the shares owned on that day
//   Sales      the oldest shares are sold first; from the day of the sale they no longer count as value
//   Gain       value + everything taken out by sales - everything put in by purchases, up to that day
//   Share performance (called growth below)
//              the daily changes multiplied with each other, so that money put in or taken out doesn't count
//   Per year   the yearly rate at which the purchases would have grown to the sales and today's value
//   Splits, free shares and spin-offs are added by the second part of this file. Everything here counts in today's shares;
//              what was entered stays in .raw
//   Index      each purchase or sale puts in or takes out the same amount on the same day in the index instead
//
// The file has three parts: the view itself, then free shares, splits and spin-offs, then taxes.

const DAY = 864e5;
const dayOf = (iso) => Date.parse(iso + "T00:00Z") / DAY;

// price = the index itself, total = with dividends. true: Yahoo's prices of a fund with dividends reinvested
const INDEXES = {
  world: { group: "World", name: "MSCI World", price: ["URTH", false], total: ["URTH", true] },
  allworld: { group: "World", name: "FTSE All-World", price: ["VWRL.AS", false], total: ["VWRL.AS", true] },
  acwi: { group: "World", name: "MSCI ACWI", price: ["ACWI", false], total: ["ACWI", true] },
  emerging: { group: "World", name: "MSCI Emerging Markets", price: ["EEM", false], total: ["EEM", true] },
  sp500: { group: "USA", name: "S&P 500", price: ["^GSPC", false], total: ["^SP500TR", false] },
  dow: { group: "USA", name: "Dow Jones", price: ["^DJI", false], total: ["DIA", true] },
  nasdaq: { group: "USA", name: "Nasdaq-100", price: ["^NDX", false], total: ["QQQ", true] },
  composite: { group: "USA", name: "Nasdaq Composite", price: ["^IXIC", false], total: ["ONEQ", true] },
  russell: { group: "USA", name: "Russell 2000", price: ["^RUT", false], total: ["IWM", true] },
  euro50: { group: "Europe", name: "EURO STOXX 50", price: ["^STOXX50E", false], total: ["EXW1.DE", true] },
  stoxx: { group: "Europe", name: "STOXX Europe 600", price: ["^STOXX", false], total: ["EXSA.DE", true] },
  dax: { group: "Europe", name: "DAX", price: ["^GDAXIP", false], total: ["^GDAXI", false] },
  mdax: { group: "Europe", name: "MDAX", price: ["^MDAXIP", false], total: ["^MDAXI", false] },
  ftse: { group: "Europe", name: "FTSE 100", price: ["^FTSE", false], total: ["CUKX.L", false] },
  cac: { group: "Europe", name: "CAC 40", price: ["^FCHI", false], total: ["CAC.PA", true] },
  smi: { group: "Europe", name: "SMI (Switzerland)", price: ["^SSMI", false], total: ["CSSMI.SW", true] },
  nikkei: { group: "Asia", name: "Nikkei 225", price: ["^N225", false], total: ["EXX7.DE", true] },
  hangseng: { group: "Asia", name: "Hang Seng", price: ["^HSI", false], total: ["2800.HK", true] },
};
const RANGES = [
  ["1M", 1],
  ["6M", 6],
  ["1Y", 12],
  ["3Y", 36],
  ["5Y", 60],
  ["Max", 0],
];
const ALL = "all"; // the view of all portfolios together
const FRESH = 30 * 60e3; // Yahoo's answers are used for this long

// Column names in files of banks and brokers, German and English. The first fitting line counts.
const COLUMNS = {
  type: /^(type|typ$|art$|transaktion|transaction|buy\/sell)/i,
  symbol: /^(symbol|ticker)/i,
  isin: /^isin/i,
  name: /^(name|bezeichnung|wertpapier|titel|company|security)/i,
  value: /^(kaufwert|einstandswert|buy ?value|purchase value|cost basis)/i,
  price: /^(kaufkurs|einstandskurs|einstand|ø|buy ?price|purchase price|average price|price|kurs)/i,
  shares: /^(stück|stueck|anzahl|menge|nominal|shares|quantity|units)/i,
  costs: /^(spesen|gebühr|gebuehr|kosten|costs|fees)/i,
  date: /^(kaufdatum|datum|date|buy ?date|purchase date)/i,
};

// "1.234,56", "1,234.56", "372,88 EUR" -> number, or NaN
export function readNumber(text, german = false) {
  let t = String(text)
    .replace(/[^\d.,-]/g, "")
    .trim();
  const comma = t.lastIndexOf(","),
    dot = t.lastIndexOf(".");
  if (comma > dot) t = t.replace(/\./g, "").replace(",", ".");
  else if (german && /^-?\d{1,3}(\.\d{3})+$/.test(t)) t = t.replace(/\./g, "");
  else t = t.replace(/,/g, "");
  return /^-?\d*\.?\d+$|^-?\d+\.$/.test(t) ? +t : NaN;
}
// "21.10.22", "21.10.2022", "2022-10-21" -> "2022-10-21", or ""
export function readDate(text) {
  const t = String(text).trim(),
    de = t.match(/^(\d{1,2})\.(\d{1,2})\.(\d{4}|\d{2})$/),
    iso = de
      ? [de[3].length === 2 ? (+de[3] > 69 ? "19" : "20") + de[3] : de[3], de[2], de[1]]
          .map((x) => x.padStart(2, "0"))
          .join("-")
      : t;
  const day = new Date(iso + "T00:00Z");
  return /^\d{4}-\d\d-\d\d$/.test(iso) && !isNaN(day) && day.toISOString().startsWith(iso) ? iso : "";
}
// A file with columns -> [{ symbol, isin, name, shares, price, date, costs }]
export function readTable(text) {
  const lines = text
    .replace(/^\ufeff/, "")
    .split(/\r?\n/)
    .filter((x) => x.trim());
  const split = (line, sep) => {
    const cells = [""];
    let quoted = false;
    for (let i = 0; i < line.length; i++) {
      const c = line[i];
      if (c === '"' && quoted && line[i + 1] === '"') cells[cells.length - 1] += line[++i];
      else if (c === '"') quoted = !quoted;
      else if (c === sep && !quoted) cells.push("");
      else cells[cells.length - 1] += c;
    }
    return cells.map((x) => x.trim());
  };
  // The first lines of a bank's file can hold a title, so the line with the column names is searched
  for (let n = 0; n < Math.min(lines.length, 15); n++)
    for (const sep of [";", "\t", ","]) {
      const heads = split(lines[n], sep),
        place = {};
      heads.forEach((head, i) => {
        const key = Object.keys(COLUMNS).find((k) => !(k in place) && COLUMNS[k].test(head));
        if (key) place[key] = i;
      });
      const named = "symbol" in place || "isin" in place || "name" in place;
      if (!named || !("shares" in place) || !("price" in place || "value" in place)) continue;
      const german = lines.slice(n + 1).some((x) => /\d,\d{1,4}(\D|$)/.test(x)) && sep !== ",";
      return lines.slice(n + 1).map((line) => {
        const cells = split(line, sep),
          cell = (key) => (key in place ? cells[place[key]] || "" : ""),
          shares = readNumber(cell("shares"), german),
          value = readNumber(cell("value"), german);
        return {
          sale: /^(sell|sale|sold|verk)/i.test(cell("type")),
          symbol: cell("symbol"),
          isin: cell("isin"),
          name: cell("name"),
          shares,
          price: value > 0 && shares > 0 ? value / shares : readNumber(cell("price"), german),
          date: readDate(cell("date")),
          costs: readNumber(cell("costs"), german) || 0,
        };
      });
    }
  return null;
}

// The yearly rate at which the payments grow to the value. payments = [[day, amount], ...]
export function yearlyRate(payments, value, end) {
  const left = (rate) =>
    payments.reduce((sum, [day, amount]) => sum + amount * (1 + rate) ** ((end - day) / 365.25), 0) - value;
  let low = -0.9999,
    high = 1;
  while (left(high) < 0 && high < 1e6) high *= 4;
  if (left(low) > 0 || left(high) < 0) return null;
  for (let i = 0; i < 100; i++) {
    const middle = (low + high) / 2;
    if (left(middle) < 0) low = middle;
    else high = middle;
  }
  return (low + high) / 2;
}

export function createPortfolio(tools) {
  const { $, el, sv, S, COL, DAY, api, load, loadRate, data, errs, series, at, fmt, pct, nice, makeScale } =
    tools;
  let store = null, // { version, portfolios, folder }, as saved
    run = 0, // counts refreshes, so that late answers are ignored
    scene = null, // what is on the screen
    editing = null, // id of the purchase in the form
    picked = null, // the share chosen in the form
    loadedAt = 0;
  const open = new Set(); // companies whose purchases are shown
  const euro = (x) => fmt(x) + " EUR",
    signed = (x) => (x > 0 ? "+" : "") + fmt(x),
    tone = (x) => (Math.abs(x) < 0.005 ? "" : x > 0 ? "up" : "down"),
    newId = () => crypto.randomUUID();
  const P = S.port; // the settings of this view, saved with the others
  // At the start, the tax system follows the time zone of the computer
  const zone = Intl.DateTimeFormat().resolvedOptions().timeZone;
  P.tax = {
    ...{ country: { "Europe/Berlin": "de", "Europe/Busingen": "de", "Europe/London": "uk" }[zone] || "none" },
    ...{ church: 0, allowance: "single", band: "basic", rate: 25 },
    ...P.tax,
  };
  const taxed = () => P.tax.country !== "none";
  // What the second part of this file needs to know about a share
  const history = (symbol) => {
    const x = data[symbol] && series(symbol, false, true);
    return x?.T.length
      ? {
          splits: data[symbol].splits,
          homeSplits: homeSplits(symbol),
          price: (day) => x.V[Math.max(0, at(x.T, day))],
        }
      : null;
  };
  const real = (p) => realEntries(p, history);
  // ---- Where a company is at home, and its industry ----
  // data["profile AIL.DE"] = { sector, listings } from Yahoo; listings = the same company at other exchanges
  const GERMAN = /\.(DE|F|MU|SG|DU|HM|BE|HA)$/,
    ending = (symbol) => symbol.match(/\.(\w+)$/)?.[1] || "",
    listings = (symbol) => data["profile " + symbol]?.listings || [];
  // The listing that tells the home country: AI.PA for Air Liquide, even if the shares were bought at XETRA
  function homeListing({ symbol, name, kind }) {
    if (kind !== "Share" || (ending(symbol) && !GERMAN.test(symbol))) return symbol;
    const all = listings(symbol),
      asian = all.find((x) => ["T", "TW", "KS"].includes(ending(x)));
    if (asian) return asian;
    if (/\b(inc|corp|corporation|incorporated|plc)\b|& co\.?$|\bcompany$/i.test(name))
      return all.find((x) => !ending(x)) || symbol;
    // A German listing only counts as home if the name has a German legal form
    const german = /\b(AG|SE|KGaA|Aktiengesellschaft|GmbH)\b/.test(name);
    return all.find((x) => ending(x) && (german || !GERMAN.test(x))) || all.find(ending) || all[0] || symbol;
  }
  // German exchanges don't show spin-offs, so the splits of another exchange are needed
  const splitListing = (symbol) =>
      GERMAN.test(symbol) ? listings(symbol).find((x) => !GERMAN.test(x)) || "" : "",
    homeSplits = (symbol) => data["splits " + splitListing(symbol)] || [],
    eventsFor = (x) => eventsOf(x, data[x.symbol]?.splits, homeSplits(x.symbol));
  async function loadProfiles(list) {
    const shares = [...new Map(list.filter((x) => x.kind === "Share").map((x) => [x.symbol, x])).values()];
    await Promise.all(
      shares.map(async ({ symbol, name }) => {
        await load("profile " + symbol, "/api/profile?" + new URLSearchParams({ symbol, name }));
        const other = splitListing(symbol);
        if (other) await load("splits " + other, "/api/splits?symbol=" + encodeURIComponent(other));
      }),
    );
  }
  // Loads the prices of all shares in these portfolios, also of those that came from a spin-off
  async function loadShares(list) {
    for (let round = 0; round < 2; round++) {
      const all = list.map(real).flatMap((p) => [...p.purchases, ...p.sales]),
        missing = [...new Set(all.map((x) => x.symbol))];
      await Promise.all([loadProfiles(all), ...missing.map((s) => load(s))]);
      await Promise.all(
        [...new Set(missing.map((s) => data[s]?.currency))].filter((c) => c && c !== "EUR").map(loadRate),
      );
    }
  }
  const portfolios = () => store?.portfolios || [];
  const current = () => portfolios().find((p) => p.id === P.id);
  const shownPortfolios = () => (P.id === ALL ? portfolios() : [current()].filter(Boolean)),
    purchases = () => shownPortfolios().flatMap((p) => p.purchases),
    sales = () => shownPortfolios().flatMap((p) => p.sales);

  // ---- Saving ----
  async function change(edit) {
    const next = structuredClone({ version: store.version, portfolios: store.portfolios });
    edit(next.portfolios);
    const withSales = next.portfolios.filter((p) => p.sales.length);
    await loadShares(withSales);
    for (const p of withSales) {
      const problem = tooManySold(real(p));
      if (problem) throw Error(problem);
    }
    let r;
    try {
      r = await fetch("/api/portfolios", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(next),
      });
    } catch {
      throw Error(
        "Not saved, because the program is no longer running. Start it again, then reload this page.",
      );
    }
    const answer = await r.json();
    if (!r.ok) throw Error(answer.error || "Not saved.");
    store = answer;
  }
  const say = (text, bad = false) => {
    $("pNote").textContent = text;
    $("pNote").classList.toggle("bad", bad);
    if (bad) $("pNote").scrollIntoView({ block: "nearest" }); // the button can be far below
  };
  // Runs a button's work and shows a problem in words
  const attempt =
    (work) =>
    async (...args) => {
      args[0]?.preventDefault?.();
      say("");
      try {
        await work(...args);
      } catch (e) {
        say(e.message, true);
      }
    };

  // ---- Calculation ----
  // Matches the sales of one portfolio with its purchases, the oldest shares first. The result has
  // one entry for each group of shares that was bought together and is still owned or was sold together.
  function match({ purchases, sales }) {
    const byDate = (list) => [...list].sort((a, b) => (a.date < b.date ? -1 : a.date > b.date ? 1 : 0)),
      stock = byDate(purchases).map((lot) => ({ lot, left: lot.shares })),
      done = [];
    const part = (lot, shares) => ({ lot, shares, costs: (lot.costs * shares) / lot.shares, sale: null });
    for (const sale of byDate(sales)) {
      let open = sale.shares;
      for (const x of stock) {
        if (x.lot.symbol !== sale.symbol || x.left < 1e-9 || open < 1e-9) continue;
        const shares = Math.min(x.left, open);
        x.left -= shares;
        open -= shares;
        done.push({ ...part(x.lot, shares), sale, saleCosts: (sale.costs * shares) / sale.shares });
      }
    }
    return [...done, ...stock.filter((x) => x.left > 1e-6).map((x) => part(x.lot, x.left))];
  }
  const parts = () => shownPortfolios().map(real).flatMap(match);
  const total = (list, f) => list.reduce((sum, x) => sum + f(x), 0);
  const share = (a, b) => (b > 1e-9 ? a / b : 0);

  // All dividends of a share as they were paid: in the shares and the currency of that day.
  // unit = how many of today's shares one share of that day has become
  function dividendsOf(symbol, events) {
    const { currency, dividends } = data[symbol],
      list = (dividends || []).map(([day, each]) => {
        const unit = splitFactor(events, day);
        return { day, unit, currency, each: +(each * unit * spinFactor(events, day, true)).toFixed(6) };
      }),
      dollars = data["rate USD"],
      on = (c, day) => {
        if (c === "EUR") return 1;
        const rates = data["rate " + c];
        return rates.close[Math.max(0, at(rates.days, day))];
      };
    // For American companies at a German exchange, Yahoo converts every dividend with today's dollar rate,
    // also old ones. That is the case if all of them become round amounts again with that rate.
    const recent = list.slice(-12);
    if (currency === "EUR" && dollars && recent.length > 1) {
      const round = (x) => Math.round(x * 400) / 400,
        latest = recent.at(-1).each,
        used = round(latest * dollars.close.at(-1)) / latest,
        fits = ({ each }) => Math.abs(each * used - round(each * used)) < 0.0002;
      if (
        Math.abs(used / dollars.close.at(-1) - 1) < 0.01 &&
        recent.every(fits) &&
        !recent.every((x) => whole100(x.each))
      )
        for (const x of list) Object.assign(x, { currency: "USD", each: +(x.each * used).toFixed(4) });
    }
    for (const x of list) x.rate = on(x.currency, x.day);
    return list;
  }
  const whole100 = (x) => Math.abs(x * 100 - Math.round(x * 100)) < 1e-4;

  // One share or ETF with all its purchases and sales, or { problem }
  function holding(symbol, list, reinvest) {
    const first = list[0].lot,
      open = list.filter((x) => !x.sale),
      base = { symbol, name: first.name, kind: first.kind, exchange: first.exchange, open };
    base.lots = [...new Set(list.map((x) => x.lot))].sort((a, b) => (a.date < b.date ? -1 : 1));
    // Part of the cost moves to the shares that came from a spin-off
    const left = (x) => costLeft(x.lot, x.sale ? dayOf(x.sale.date) : Infinity);
    base.shares = total(open, (x) => x.shares);
    base.bought = total(open, (x) => x.shares * x.lot.price * left(x));
    base.costs = total(open, (x) => x.costs * left(x));
    base.paid = base.bought + base.costs;
    base.first = dayOf(base.lots[0].date);
    base.since = open.length ? Math.min(...open.map((x) => dayOf(x.lot.date))) : base.first;
    base.parts = list.map((x) => ({
      ...x,
      day: dayOf(x.lot.date),
      until: x.sale ? dayOf(x.sale.date) : Infinity,
      cost: (x.shares * x.lot.price + x.costs) * left(x),
      costOn: (day) => (x.shares * x.lot.price + x.costs) * costLeft(x.lot, day),
      // The money that was paid on the day of purchase; nothing for shares from a spin-off
      put: x.lot.given ? 0 : x.shares * x.lot.price + x.costs,
      income: x.sale ? x.shares * x.sale.price - x.saleCosts : 0,
    }));
    const plain = data[symbol] && series(symbol, false, true);
    if (!plain?.T.length)
      return { ...base, problem: errs[symbol] || (data[symbol] ? "no exchange rate to euro" : "no prices") };
    // Before a spin-off, the share was worth more than Yahoo's converted prices say
    const events = eventsFor(first),
      { T } = plain,
      fuller = (v, i) => v * spinFactor(events, T[i]),
      V = plain.V.map(fuller),
      A = series(symbol, true, true).V.map(fuller);
    for (const p of base.parts) {
      const start = Math.max(0, at(T, p.day)),
        stop = p.sale ? Math.max(start, at(T, p.until)) : T.length - 1;
      p.factor = A[start] / V[start];
      if (p.sale && reinvest)
        p.reinvested = p.shares * p.sale.price * (A[stop] / V[stop] / p.factor) - p.saleCosts;
    }
    // Every dividend for the shares owned on that day. Who buys on the day itself doesn't get it any more.
    const payments = [];
    for (const { day, each, currency, rate, unit } of dividendsOf(symbol, events)) {
      const shares = total(base.parts, (p) => (p.day < day && day <= p.until ? p.shares : 0)) / unit;
      if (shares > 1e-9) payments.push({ day, shares, each, currency, rate, money: (shares * each) / rate });
    }
    const worth = (i, day) =>
      total(base.parts, (p) =>
        p.day > day || p.until <= day ? 0 : p.shares * V[i] * (reinvest ? A[i] / V[i] / p.factor : 1),
      );
    const last = T.length - 1,
      before = Math.max(0, last - 1),
      owned = base.parts.filter((p) => !p.sale);
    // What the shares did on the latest trading day; those bought on that day count from their buy price
    const today = total(owned, (p) => p.shares * (V[last] - (p.day >= T[last] ? p.lot.price : V[before]))),
      value = total(owned, (p) => p.shares * V[last] * (reinvest ? A[last] / V[last] / p.factor : 1));
    return {
      ...base,
      ...{ T, V, worth, value, today, events },
      price: V[last],
      day: T[last],
      todayShare: share(today, base.shares * V[last] - today),
      gain: value - base.paid,
      gainShare: share(value - base.paid, base.paid),
      payments,
      dividends: total(payments, (x) => x.money),
      lastYear: total(payments, (x) => (x.day > T.at(-1) - 365 ? x.money : 0)),
      early: base.first < T[0] - 7,
    };
  }

  function calculate(list, reinvest) {
    const groups = new Map();
    for (const x of list) groups.set(x.lot.symbol, [...(groups.get(x.lot.symbol) || []), x]);
    const all = [...groups].map(([symbol, own]) => holding(symbol, own, reinvest)),
      good = all.filter((h) => !h.problem);
    // Colours follow the order in which the shares were entered, so that they stay the same when sorted
    const order = [...new Set([...purchases(), ...list.map((x) => x.lot)].map((x) => x.symbol))];
    for (const h of all) h.colour = COL[order.indexOf(h.symbol) % COL.length];

    // One entry for each sale
    const sold = new Map();
    for (const h of all)
      for (const p of h.parts) {
        if (!p.sale) continue;
        const x = sold.get(p.sale.id) || { sale: p.sale, h, cost: 0, income: 0, since: Infinity };
        x.cost += p.cost;
        x.income += p.income;
        x.since = Math.min(x.since, p.day);
        sold.set(p.sale.id, x);
      }
    const result = { all, good, owned: all.filter((h) => h.open.length), sold: [...sold.values()] };
    for (const x of result.sold) x.gain = x.income - x.cost;
    addTaxes(result);
    if (!good.length) return result;

    const every = good.flatMap((h) => h.parts),
      start = Math.min(...good.map((h) => h.first)),
      end = Math.max(...good.map((h) => h.day), ...every.map((p) => (p.sale ? p.until : p.day))),
      days = new Set(every.flatMap((p) => (p.sale ? [p.day, p.until] : [p.day])));
    for (const h of good) for (const d of h.T) if (d >= start) days.add(d);
    const t = [...days].sort((a, b) => a - b),
      zeros = () => t.map(() => 0),
      [paid, value, put, taken] = [zeros(), zeros(), zeros(), zeros()];
    for (const h of good) {
      const own = { t: [], value: [], paid: [] };
      let i = -1;
      t.forEach((d, k) => {
        while (i + 1 < h.T.length && h.T[i + 1] <= d) i++;
        if (d < h.first) return;
        const v = h.worth(Math.max(i, 0), d);
        let p = 0,
          some = false;
        for (const x of h.parts) {
          if (x.day <= d && d < x.until) {
            p += x.costOn(d);
            some = true;
          }
          if (x.day === d) put[k] += x.put;
          if (x.until === d) taken[k] += x.reinvested ?? x.income;
        }
        value[k] += v;
        paid[k] += p;
        own.t.push(d);
        own.value.push(some ? v : NaN); // no curve while no shares are owned
        own.paid.push(p);
      });
      while (own.value.length && isNaN(own.value.at(-1))) for (const key in own) own[key].pop();
      h.line = own;
    }
    // Money that is added or taken out doesn't count as growth
    let level = 1;
    const growth = t.map((_, k) => {
      const before = (k ? value[k - 1] : 0) + put[k];
      return before > 1e-9 ? (level *= (value[k] + taken[k]) / before) : level;
    });
    let balance = 0;
    const gain = t.map((_, k) => value[k] + (balance += taken[k] - put[k]));
    const sum = (key) => total(good, (h) => h[key]),
      x = {
        ...{ value: sum("value"), paid: sum("paid"), today: sum("today") },
        ...{ dividends: sum("dividends"), lastYear: sum("lastYear") },
        ...{ bought: sum("bought"), costs: sum("costs") },
        ...{ netDividends: sum("netDividends"), netLastYear: sum("netLastYear") },
        taken: total(result.sold, (s) => s.gain),
        netTaken: total(result.sold, (s) => s.gain - s.tax),
        ifSold: result.ifSold,
      };
    x.gain = x.value - x.paid;
    const payments = every
      .flatMap((p) => [
        ...(p.put ? [[p.day, p.put]] : []),
        ...(p.sale ? [[p.until, -(p.reinvested ?? p.income)]] : []),
      ])
      .sort((a, b) => a[0] - b[0] || b[1] - a[1]);
    const lastDay = x.value > 0 ? end : Math.max(...payments.map(([day]) => day));
    x.perYear = lastDay - start >= 365 ? yearlyRate(payments, x.value, end) : null;
    for (const h of good) h.weight = share(h.value, x.value);
    return { ...result, start, end, t, value, paid, gain, growth, total: x, payments };
  }

  // Adds the tax to every dividend and every sale
  function addTaxes(c) {
    const sold = c.sold.map((x) => ({
        ...{ type: "sale", day: dayOf(x.sale.date), money: x.gain, sale: x.sale.id, target: x },
        ...{ symbol: x.h.symbol, name: x.h.name, fund: x.h.kind !== "Share" },
      })),
      dividends = c.good.flatMap((h) =>
        h.payments.map((x) => ({
          ...{ type: "dividend", day: x.day, money: x.money, target: x },
          ...{ symbol: homeListing(h), name: h.name, fund: h.kind !== "Share" }, // for the tax kept abroad
        })),
      ),
      trades = c.all
        .flatMap((h) => h.parts)
        .flatMap(({ lot, shares, day, until, cost, income, sale }) => [
          { type: "buy", day, shares, money: cost, symbol: lot.symbol },
          ...(sale
            ? [{ type: "sell", day: until, shares, money: income, symbol: lot.symbol, sale: sale.id }]
            : []),
        ]),
      pounds = data["rate GBP"],
      toPounds = (money, day) => money * (pounds ? pounds.close[Math.max(0, at(pounds.days, day))] : 1),
      settings = { ...P.tax, church: +P.tax.church, rate: +P.tax.rate || 0 },
      events = [...sold, ...dividends],
      found = taxes(settings, events, trades, toPounds);
    for (const x of events) Object.assign(x.target, found.get(x));
    for (const h of c.good) {
      const last = h.T.at(-1);
      h.netDividends = total(h.payments, (x) => x.money - x.tax);
      h.netLastYear = total(h.payments, (x) => (x.day > last - 365 ? x.money - x.tax : 0));
    }
    // The tax if everything that is still owned were sold at the latest prices
    const all = c.good
        .filter((h) => h.open.length)
        .map((h) => ({
          ...{ type: "sale", day: h.day, symbol: h.symbol, name: h.name, fund: h.kind !== "Share" },
          ...{
            sale: "all " + h.symbol,
            shares: h.shares,
            worth: h.shares * h.price,
            money: h.shares * h.price - h.paid,
          },
        })),
      sum = (map) => total([...map.values()], (x) => x.tax),
      sells = all.map((x) => ({
        type: "sell",
        day: x.day,
        shares: x.shares,
        money: x.worth,
        symbol: x.symbol,
        sale: x.sale,
      }));
    c.ifSold = {
      gain: total(all, (x) => x.money),
      tax: sum(taxes(settings, [...events, ...all], [...trades, ...sells], toPounds)) - sum(found),
    };
  }

  // The same money on the same days in an index: { name, t, value, growth } or { name, problem }
  function compareWith(c, reinvest) {
    const index = INDEXES[P.index];
    if (!index || !c.good.length) return null;
    const [symbol, adjusted] = index[reinvest ? "total" : "price"],
      x = data[symbol] && series(symbol, adjusted, true);
    if (!x?.T.length) return { name: index.name, problem: errs[symbol] || "no prices" };
    if (x.T[0] > c.start + 7)
      return { name: index.name, problem: "its prices only start on " + nice(x.T[0]) };
    const price = (d) => x.V[Math.max(0, at(x.T, d))];
    let units = 0,
      balance = 0,
      next = 0,
      empty = 0; // the day on which the index money would have run out
    const gain = [];
    const value = c.t.map((d) => {
      for (; next < c.payments.length && c.payments[next][0] <= d; next++) {
        const [day, amount] = c.payments[next];
        units += amount / price(day);
        balance -= amount;
        if (units * price(day) < -0.01) empty ||= day;
        units = Math.max(0, units);
      }
      gain.push(empty ? NaN : units * price(d) + balance);
      return units * price(d);
    });
    return {
      name: index.name,
      t: c.t,
      value,
      gain,
      empty,
      growth: c.t.map((d) => price(d) / price(c.start)),
    };
  }

  // ---- Showing ----
  async function show() {
    const me = ++run;
    $("pDebugBox").hidden = true; // DEBUG
    $("err").textContent = "";
    {
      // The file is read each time, so that the page always shows what is saved on the computer
      if (!store) $("msg").textContent = "Loading portfolios…";
      try {
        store = await api("/api/portfolios");
        setOwnSpins((mySpins = (await api("/api/spin_offs_own").catch(() => null))?.spins || mySpins));
      } catch (e) {
        $("msg").textContent = "";
        $("err").textContent = e.message;
        store = null;
        $("port").classList.add("broken"); // nothing can be changed as long as the file can't be read
        return;
      }
      $("port").classList.remove("broken");
      if (me !== run) return;
    }
    if (P.id === ALL ? portfolios().length < 2 : !current()) P.id = portfolios()[0]?.id || "";
    if (P.id !== searchedIn) clearSearch();
    searchedIn = P.id;
    tools.save();
    paintTabs();
    const list = purchases(),
      index = INDEXES[P.index],
      symbols = [...new Set(list.map((x) => x.symbol))];
    if (Date.now() - loadedAt > FRESH) {
      for (const s of [...symbols, ...Object.keys(data).filter((k) => /^(rate|splits) /.test(k))])
        delete data[s];
      loadedAt = Date.now();
    }
    $("port").classList.toggle("none", !list.length);
    if (!list.length) {
      $("msg").textContent = "";
      scene = null;
      return;
    }
    $("msg").textContent = "Loading prices…";
    const needed = [...symbols, ...(index ? [index[P.div ? "total" : "price"][0]] : [])];
    await Promise.all(needed.map((s) => load(s)));
    await loadShares(shownPortfolios());
    await Promise.all(
      [...new Set(needed.filter((s) => data[s]).map((s) => data[s].currency))]
        .concat(P.tax.country === "uk" ? "GBP" : [])
        .concat(symbols.some((s) => data[s]?.currency === "EUR") ? "USD" : []) // for dividends, see dividendsOf
        .filter((c, i, list) => c && c !== "EUR" && list.indexOf(c) === i)
        .map(loadRate),
    );
    if (me !== run || S.view !== "port") return;
    $("msg").textContent = "";
    const c = calculate(parts(), P.div);
    c.notes = shownPortfolios().flatMap((p) => real(p).notes);
    scene = { ...c, index: compareWith(c, P.div) };
    const failed = c.all.filter((h) => h.problem);
    $("err").textContent = failed.length
      ? "Not included in the sums and curves: " +
        failed.map((h) => `${h.name} (${h.problem})`).join(", ") +
        "."
      : "";
    paintSummary();
    paintTable();
    paintCharts();
    if (!$("pRefresh").disabled) checkSpins(); // goes on in the background
  }

  // Companies of which some shares are still owned
  const ownShares = () =>
    parts()
      .filter((x) => !x.sale && x.lot.kind === "Share")
      .map((x) => x.lot);
  function paintTabs() {
    const list = portfolios(),
      tab = (id, name) => {
        const b = el("button", {
          textContent: name,
          onclick: () => {
            P.id = id;
            closeForms();
            say("");
            show();
          },
        });
        b.setAttribute("aria-pressed", P.id === id);
        if (P.id === id && shownPortfolios().some((p) => p.purchases.length))
          explain(b, name, [spread]).dataset.wide = true;
        return b;
      };
    hideHelp();
    $("pTabs").replaceChildren(
      ...list.map((p) => tab(p.id, p.name)),
      ...(list.length > 1 ? [tab(ALL, "All together")] : []),
    );
    $("t").textContent = P.id === ALL ? "All portfolios" : current()?.name || "Portfolio";
    const one = !!current();
    for (const id of ["pRename", "pDelete", "pAdd"]) $(id).hidden = !one;
    $("pExport").hidden = !purchases().length;
    $("pCompare").hidden = !ownShares().length;
    $("pEmpty").textContent = list.length
      ? "This portfolio is still empty. Add your first purchase, or import a file."
      : "Create your first portfolio, for example with the name of your bank. Then add your purchases.";
    $("pWhere").textContent =
      `Your portfolios are saved only on this computer, in the folder ${store.folder}. Replacing the program files doesn't touch them. ` +
      "Prices come from Yahoo Finance. They can be 15 to 45 minutes old and can differ slightly from those of your bank, which often uses another exchange.";
    for (const b of $("pRange").children) b.setAttribute("aria-pressed", b.dataset.r === P.range);
    for (const id of ["pMode", "pEach"])
      for (const b of $(id).children)
        b.setAttribute("aria-pressed", b.dataset.m === P[id === "pMode" ? "mode" : "each"]);
    $("pIndex").value = P.index;
    $("pDiv").checked = P.div;
    paintTaxChoice();
  }

  // ---- Explanations under the mouse ----
  const HELP = {
    valueCurve: "What your shares were worth on each day, next to the money you paid for them.",
    gainCurve:
      "How much money have I earned? What you have really earned or lost up to each day, including your sales.",
    growthCurve:
      "Did I choose good shares? How prices moved, no matter how much money you had invested. This isn't your personal profit: you can lose money although this line rises, if you put in most of your money just before a fall.",
    value:
      "What your shares are worth now: the number of shares × the latest price, converted to euros. Shares you have sold don't count.",
    paid: "What you spent on the shares you still own: the number of shares × your buy price, plus the costs you entered. Shares you have sold don't count.",
    gain: "Value minus paid in, for the shares you still own. It is only on paper: it can change every day, and becomes real when you sell.",
    taken:
      "What you earned or lost with the shares you have sold: the money you got, minus the costs of the sale, minus what these shares cost you. If you sold only some shares of a company, the oldest ones count as sold. Dividends aren't included.",
    today:
      "How much the value of your shares changed on the last day with prices, compared with the trading day before. Changes in exchange rates are included. Shares bought on that day count from your buy price.",
    perYear:
      "Your average gain or loss per year. It takes into account when you bought and sold, and how much. That makes it comparable with the interest on a savings account. It appears one year after your first purchase, because a yearly figure would be misleading before that.",
    dividends:
      "The dividends paid for your shares while you owned them. The list “Dividends” further down shows every payment and how it is calculated.",
    divOn:
      "“Include dividends” is ticked, so this assumes that every dividend was used at once to buy more of the same share.",
    divOff: "Dividends aren't included. Tick “Include dividends” to count them.",
    name: "The company or ETF, with its symbol at Yahoo and the exchange the prices come from. The arrow shows your purchases.",
    shares:
      "How many shares you own now. Free shares, share splits and spin-offs are included; such rows are coloured.",
    buy: "What you paid per share, without costs. After several purchases, this is the average. Below it is the date of the first purchase.",
    bought: "The number of shares × your buy price. Below it are the costs, such as fees.",
    spark:
      "The price since your first purchase. The dotted line is your buy price: above it, you are in profit.",
    price: "The latest price in euros and its date. It can be up to 45 minutes old.",
    weight:
      "What these shares are worth now. Below it is their part of the whole portfolio, also shown as a small green bar.",
    income:
      "The money you got: the number of shares × the sell price, minus the costs of the sale. Below it are these costs.",
    soldCost:
      "What the sold shares had cost you, including costs. Below it is the date on which you bought them, or the first of them.",
  };
  // ---- Two pie charts under the name of the portfolio ----
  // The eleven sectors of the stock market (GICS), with the names that Yahoo uses for them
  const SECTORS = {
    Technology: "Information technology",
    Healthcare: "Health care",
    "Financial Services": "Financials",
    "Consumer Cyclical": "Consumer discretionary",
    "Consumer Defensive": "Consumer staples",
    "Communication Services": "Communication services",
    Industrials: "Industrials",
    "Basic Materials": "Materials",
    Energy: "Energy",
    Utilities: "Utilities",
    "Real Estate": "Real estate",
  };
  const PIE_COLOURS = {
    ...Object.fromEntries(Object.values(SECTORS).map((x, i) => [x, COL[i] || "#5d6f86"])),
    ...{
      Americas: COL[0],
      Europe: COL[2],
      "Asia Pacific": COL[1],
      "Other regions": COL[5],
      Worldwide: COL[4],
      "Not known": "light-dark(#b4bdb7, #5f6f66)",
    },
  };
  function regionOf(h) {
    if (h.kind !== "Share") {
      // A fund counts for the region in its name
      if (/world|global|all[- ]country|acwi|emerging/i.test(h.name)) return "Worldwide";
      if (/nasdaq|s&p|\busa?\b|u\.s\.|dow jones|russell|america/i.test(h.name)) return "Americas";
      if (/europ|stoxx|\bdax\b|mdax|\bemu\b|ftse 100|\bsmi\b/i.test(h.name)) return "Europe";
      if (/japan|asia|china|india|pacific|korea|nikkei|taiwan/i.test(h.name)) return "Asia Pacific";
      return "Not known";
    }
    const home = homeListing(h);
    if (ending(home) && !GERMAN.test(home)) return tools.regionOf(home);
    return homeCountry({ symbol: home, name: h.name }) === "us" ? "Americas" : "Europe";
  }
  const sectorOf = (h) =>
    h.kind === "Share"
      ? SECTORS[data["profile " + h.symbol]?.sector] || "Not known"
      : "Funds (several sectors)";
  function pie(title, groupOf) {
    const groups = new Map(),
      list = scene.owned.filter((h) => !h.problem),
      sum = total(list, (h) => h.value);
    for (const h of [...list].sort((a, b) => b.value - a.value))
      groups.set(groupOf(h), [...(groups.get(groupOf(h)) || []), h]);
    const slices = [...groups]
      .map(([name, own]) => ({
        name,
        own,
        part: share(
          total(own, (h) => h.value),
          sum,
        ),
      }))
      .sort((a, b) => b.part - a.part);
    const svg = sv("svg", { viewBox: "-52 -52 104 104", class: "pPie", role: "img", "aria-label": title }),
      colour = (name) => PIE_COLOURS[name] || "var(--dim)",
      point = (w) => `${50 * Math.cos(w)} ${50 * Math.sin(w)}`;
    let turn = -Math.PI / 2;
    for (const { name, part } of slices) {
      const end = turn + part * 2 * Math.PI,
        look = { fill: colour(name), stroke: "var(--bg)", "stroke-width": 1.5 };
      svg.append(
        part > 0.9999
          ? sv("circle", { r: 50, ...look })
          : sv("path", { d: `M0 0L${point(turn)}A50 50 0 ${part > 0.5 ? 1 : 0} 1 ${point(end)}Z`, ...look }),
      );
      turn = end;
    }
    return el(
      "div",
      {},
      el("p", { className: "pBarTitle", textContent: title }),
      svg,
      el(
        "ul",
        {},
        ...slices.map(({ name, own, part }) =>
          el(
            "li",
            {},
            square(colour(name)),
            el(
              "span",
              {},
              el(
                "span",
                { className: "pPart" },
                name,
                el("strong", { textContent: fmt(part * 100, 1) + "%" }),
              ),
              el("small", {
                className: "dim",
                textContent: own.map((h) => tools.shortName(h.symbol, h.name)).join(", "),
              }),
            ),
          ),
        ),
      ),
    );
  }
  function spread() {
    if (!scene?.owned.some((h) => !h.problem))
      return el("p", {
        textContent: scene ? "You don't own any shares at the moment." : "The prices are still loading…",
      });
    return el(
      "div",
      {},
      el("div", { className: "pPies" }, pie("By region", regionOf), pie("By industry", sectorOf)),
      el("p", {
        className: "dim fine",
        textContent:
          "Parts of today's value. The region is that of the company's home country, not where it earns its money. " +
          (scene.owned.some((h) => h.kind !== "Share")
            ? "A fund counts for the region in its name. Its sectors aren't split up, because Yahoo doesn't give them."
            : ""),
      }),
    );
  }

  let explained = null;
  function hideHelp() {
    $("pHelp").hidden = true;
    explained = null;
  }
  // Shows an explanation when the mouse is on the element or the keyboard reaches it
  function explain(node, title, texts, focus = node) {
    const show = () => {
      explained = node;
      const box = $("pHelp");
      box.replaceChildren(
        el("b", { textContent: title }),
        ...texts.map((x) => (typeof x === "string" ? el("p", { textContent: x }) : x())),
      );
      box.classList.toggle("wide", !!node.dataset.wide);
      box.hidden = false;
      // Below or above the element. The pies leave the whole row of portfolios free, so that each can be clicked
      const r = node.getBoundingClientRect(),
        row = (node.dataset.wide ? $("pTabs") : node).getBoundingClientRect(),
        below = innerHeight - row.bottom - 16,
        above = row.top - 16,
        fits = () => box.offsetHeight <= Math.max(below, above);
      box.style.transform = "";
      box.classList.remove("side", "tight");
      if (node.dataset.wide && !fits()) box.classList.add("side"); // the names beside the pies
      if (node.dataset.wide && !fits()) box.classList.add("tight"); // without the companies' names
      const scale = fits() ? 1 : Math.max(0.6, Math.max(below, above) / box.offsetHeight),
        w = box.offsetWidth * scale,
        h = box.offsetHeight * scale;
      if (scale < 1) box.style.transform = `scale(${scale})`;
      box.style.left = Math.max(8, Math.min(r.left, innerWidth - w - 8)) + "px";
      box.style.top =
        (h <= below + 1 || below >= above ? row.bottom + 8 : Math.max(8, row.top - h - 8)) + "px";
    };
    node.classList.add("explained");
    node.addEventListener("pointerenter", show);
    node.addEventListener("pointerleave", hideHelp);
    if (focus === node) node.tabIndex = 0;
    focus.setAttribute("aria-describedby", "pHelp");
    focus.addEventListener("focus", () => focus.matches(":focus-visible") && show());
    focus.addEventListener("blur", hideHelp);
    return node;
  }
  document.addEventListener("keydown", (e) => e.key === "Escape" && explained && hideHelp());
  document.querySelector("main").addEventListener("scroll", () => explained && hideHelp());

  // "Before tax 120.00 EUR, tax 31.65 EUR" for a figure that is shown after tax
  const beforeTax = (money, tax) =>
    taxed()
      ? [
          `Before tax: ${signed(money)} EUR. Tax: ${tax < -0.005 ? `${euro(-tax)} back, because of the loss` : euro(Math.max(0, tax))}. After tax: ${signed(money - tax)} EUR.`,
        ]
      : [];

  // Results per year: [[2024, before tax, after tax], ...]
  function byYear(list) {
    const years = new Map();
    for (const { day, money, tax } of list) {
      const y = new Date(day * DAY).getUTCFullYear(),
        [a, b] = years.get(y) || [0, 0];
      years.set(y, [a + money, b + money - tax]);
    }
    if (!years.size) return [];
    const first = Math.min(...years.keys()),
      last = new Date(scene.end * DAY).getUTCFullYear();
    return Array.from({ length: Math.max(1, last - first + 1) }, (_, i) => [
      first + i,
      ...(years.get(first + i) || [0, 0]),
    ]);
  }
  // How the gain of the shares still owned came about, year by year
  function gainByYear() {
    const last = new Date(scene.end * DAY).getUTCFullYear(),
      open = scene.good.flatMap((h) => h.parts.filter((p) => !p.sale).map((p) => [h, p]));
    if (!open.length) return [];
    const first = new Date(Math.min(...open.map(([, p]) => p.day)) * DAY).getUTCFullYear();
    let before = 0;
    return Array.from({ length: last - first + 1 }, (_, i) => {
      const end = Date.UTC(first + i, 11, 31) / DAY,
        gain = total(open, ([h, p]) =>
          p.day > end ? 0 : p.shares * h.V[Math.max(0, at(h.T, end))] - p.cost,
        ),
        step = gain - before;
      before = gain;
      return [first + i, step, step];
    });
  }
  const yearOf = (day) => new Date(day * DAY).getUTCFullYear(),
    yearEnd = (year) => Math.min(scene.end, Date.UTC(year, 11, 31) / DAY),
    allYears = () =>
      Array.from({ length: yearOf(scene.end) - yearOf(scene.start) + 1 }, (_, i) => yearOf(scene.start) + i),
    valueOn = (day) => {
      const i = at(scene.t, day);
      return i < 0 ? 0 : scene.value[i];
    };
  // What all shares owned at the end of each year were worth then
  const valueByYear = () =>
    allYears().map((year) => {
      const x = valueOn(yearEnd(year));
      return [year, x, x];
    });
  // When the money for the shares still owned was paid. Shares from a spin-off count with the old shares
  const paidByYear = () =>
    byYear(
      scene.good
        .flatMap((h) => h.parts.filter((p) => !p.sale))
        .map((p) => ({ day: p.lot.given?.bought ?? p.day, money: p.cost, tax: 0 })),
    );
  // The return of each single year, calculated like the return per year: with the value at the start,
  // everything put in and taken out during the year, and the value at the end
  const returnByYear = () =>
    allYears().flatMap((year) => {
      const from = Date.UTC(year - 1, 11, 31) / DAY,
        before = valueOn(from),
        own = scene.payments.filter(([day]) => day > from && day <= yearEnd(year)),
        first = before > 0 ? from : own[0]?.[0],
        value = valueOn(yearEnd(year)),
        last = value > 0 ? yearEnd(year) : own.at(-1)?.[0];
      if (!(last > first)) return [];
      const rate = yearlyRate([...(before > 0 ? [[from, before]] : []), ...own], value, yearEnd(year));
      if (rate == null) return [];
      const x = (1 + rate) ** ((last - first) / 365.25) - 1;
      return [[year, x * 100, x * 100]];
    });
  // A small bar chart for the explanations. Pale and wide: before tax, strong and narrow: after tax
  const bars = (title, years, both, percent) => () => {
    const shown = years.slice(-8),
      W = 316,
      H = 150,
      top = 20,
      bottom = H - 22,
      values = shown.flatMap(([, a, b]) => [a, b]),
      high = Math.max(0, ...values),
      low = Math.min(0, ...values),
      pad = low < 0 ? 14 : 0, // room for the numbers below negative bars
      Y = (v) => top + ((high - v) / (high - low || 1)) * (bottom - top - pad),
      step = W / shown.length,
      wide = Math.min(44, step * 0.72);
    const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "pBars", role: "img", "aria-label": title });
    shown.forEach(([year, gross, net], i) => {
      const x = step * (i + 0.5),
        colour = net < 0 ? "var(--bad)" : "var(--acc)",
        bar = (v, width, opacity) =>
          svg.append(
            sv("rect", {
              ...{ x: x - width / 2, width, y: Math.min(Y(0), Y(v)), height: Math.abs(Y(v) - Y(0)) },
              ...{ fill: colour, "fill-opacity": opacity, rx: 2 },
            }),
          );
      if (both) bar(gross, wide, 0.3);
      bar(net, both ? wide * 0.6 : wide, 1);
      const edge = net < 0 ? Math.max(Y(net), Y(gross)) + 12 : Math.min(Y(net), Y(gross)) - 5;
      svg.append(
        sv(
          "text",
          { x, y: edge, "text-anchor": "middle" },
          percent
            ? fmt(net, 1) + "%"
            : Math.round(net).toLocaleString("en-GB", {
                notation: Math.abs(net) >= 1e5 ? "compact" : "standard",
              }),
        ),
        sv("text", { x, y: H - 6, "text-anchor": "middle" }, String(year)),
      );
    });
    svg.append(sv("line", { x1: 0, x2: W, y1: Y(0), y2: Y(0), stroke: "var(--dim)" }));
    return el(
      "div",
      {},
      el("p", { className: "pBarTitle", textContent: title }),
      svg,
      ...(both
        ? [
            el("p", {
              className: "dim fine",
              textContent: "Strong bar and number: after tax. Pale bar: before tax.",
            }),
          ]
        : []),
    );
  };

  function paintSummary() {
    hideHelp();
    const { total: x, good, owned, sold, start, end } = scene;
    if (!good.length) return $("pSums").replaceChildren();
    const box = (key, title, big, small = "", mood = "", more = []) =>
      explain(
        el(
          "div",
          {},
          el("span", { textContent: title }),
          el("b", { textContent: big, className: mood }),
          el("small", { textContent: small }),
        ),
        title,
        [HELP[key], ...more],
      );
    const latest = Math.max(...good.map((h) => h.day)),
      n = owned.filter((h) => !h.problem).length,
      extra = [P.div ? HELP.divOn : HELP.divOff],
      net = taxed(),
      payments = good.flatMap((h) => h.payments),
      sales = sold.map((s) => ({ day: dayOf(s.sale.date), money: s.gain, tax: s.tax })),
      tax = ", after tax";
    $("pSums").classList.toggle("many", !!sold.length);
    $("pSums").replaceChildren(
      box("value", "Value", euro(x.value), `${n} ${n === 1 ? "holding" : "holdings"}`, "", [
        ...(P.div ? extra : []),
        bars("Value at the end of each year in EUR", valueByYear(), false),
        `The last bar is the value now. Each bar counts the shares you owned at that time, also those you have sold since.`,
      ]),
      box(
        "paid",
        "Paid in",
        euro(x.paid),
        sold.length ? "for the shares you own" : "since " + nice(start),
        "",
        [bars("Paid in per year in EUR, for the shares you still own", paidByYear(), false)],
      ),
      box(
        "gain",
        "Gain",
        signed(x.gain) + " EUR",
        pct(share(x.gain, x.paid)) +
          (P.div ? ", dividends reinvested" : ", without dividends") +
          (net ? ", before tax" : ""),
        tone(x.gain),
        [
          ...extra,
          ...(net
            ? [
                `No tax is due as long as you don't sell. If you sold everything now, the tax would be about ${euro(Math.max(0, x.ifSold.tax))}, and ${signed(x.ifSold.gain - x.ifSold.tax)} EUR would be left.`,
              ]
            : []),
          bars("Gain or loss of these shares per year in EUR, before tax", gainByYear(), false),
        ],
      ),
      ...(sold.length
        ? [
            box(
              "taken",
              "Gain from sales",
              signed(x.netTaken) + " EUR",
              net ? "after tax" : "before tax",
              tone(x.netTaken),
              [
                ...beforeTax(x.taken, x.taken - x.netTaken),
                bars("Gain from sales per year in EUR", byYear(sales), net),
              ],
            ),
          ]
        : []),
      box(
        "today",
        "Latest trading day",
        signed(x.today) + " EUR",
        `${pct(share(x.today, x.value - x.today))}, ${nice(latest)}`,
        tone(x.today),
      ),
      box(
        "perYear",
        "Return per year",
        x.perYear == null ? "–" : pct(x.perYear),
        x.perYear == null
          ? "from one year on"
          : sold.length
            ? "with purchases and sales"
            : "takes the buy dates into account",
        x.perYear == null ? "" : tone(x.perYear * 100),
        [
          ...extra,
          bars("Return in each year, in %", returnByYear(), false, true),
          `In the first and the last year, only part of the year may count. The big figure isn't the average of the bars, because there was more money in some years than in others.`,
        ],
      ),
      box(
        "dividends",
        "Dividends so far",
        euro(x.netDividends),
        `last 12 months: ${euro(x.netLastYear)}${net ? tax : ", before tax"}`,
        "",
        [
          ...beforeTax(x.dividends, x.dividends - x.netDividends),
          ...(net ? [`Last 12 months before tax: ${euro(x.lastYear)}.`] : []),
          bars("Dividends per year in EUR", byYear(payments), net),
        ],
      ),
    );
  }

  // ---- Table ----
  // key for sorting, title, second line, explanation
  const HEADS = [
    ["name", "Name", "", "name"],
    ["shares", "Shares", "", "shares"],
    ["buy", "Buy price", "Date", "buy"],
    ["bought", "Buy value", "Costs", "bought"],
    [null, "Chart", "since purchase", "spark"],
    ["price", "Latest price", "Date", "price"],
    ["todayShare", "Latest day", "%", "today"],
    ["gain", "Gain", "%", "gain"],
    ["value", "Value in EUR", "Weight", "weight"],
  ];
  const sortValue = (h, key) =>
    key === "name" ? h.name.toLowerCase() : key === "buy" ? h.bought / h.shares : h[key];
  const editable = () => P.id !== ALL;
  function paintTable() {
    hideHelp();
    const [key, down] = P.sort,
      rows = scene.owned
        .filter((h) => matches("pFindTable", h))
        .sort((a, b) => {
          if (!a.problem !== !b.problem) return a.problem ? 1 : -1;
          const x = sortValue(a, key),
            y = sortValue(b, key);
          return (x < y ? -1 : x > y ? 1 : 0) * (down ? -1 : 1);
        });
    const head = el(
      "tr",
      {},
      ...HEADS.map(([k, title, small, about]) => {
        const th = el("th"),
          words = [title, el("small", { textContent: small })];
        if (!k) {
          th.append(...words);
          return explain(th, title, [HELP[about]]);
        }
        const arrow = k === key ? (down ? " ▾" : " ▴") : "",
          button = el(
            "button",
            {
              onclick: () => {
                P.sort = [k, k === key ? !down : k !== "name"];
                tools.save();
                paintTable();
              },
            },
            title + arrow,
            words[1],
          );
        th.append(button);
        if (k === key) th.ariaSort = down ? "descending" : "ascending";
        return explain(th, title, [HELP[about], "Click to sort."], button);
      }),
      ...(editable() ? [el("th")] : []),
    );
    const sum = (k) => total(rows, (h) => (h.problem ? 0 : h[k])),
      x = scene.total && {
        ...{ bought: sum("bought"), costs: sum("costs"), today: sum("today"), gain: sum("gain") },
        ...{ paid: sum("paid"), value: sum("value"), weight: sum("weight") },
      };
    $("pTableBox").hidden = $("pCollapse").hidden = !scene.owned.length;
    $("pCollapse").disabled = !rows.some((h) => open.has(h.symbol));
    $("pTable").replaceChildren(
      el("thead", {}, head),
      el(
        "tbody",
        {},
        ...rows.flatMap((h) => [row(h), ...(open.has(h.symbol) ? [details(h)] : [])]),
        ...(rows.length ? [] : [noneFound(HEADS.length + 1)]),
      ),
      ...(x && rows.length > 1
        ? [
            el(
              "tfoot",
              {},
              el(
                "tr",
                {},
                el("td", { textContent: sumName("pFindTable") }),
                el("td"),
                el("td"),
                cell(fmt(x.bought), x.costs > 0.005 ? fmt(x.costs) : ""),
                el("td"),
                el("td"),
                cell(signed(x.today), pct(share(x.today, x.value - x.today)), tone(x.today)),
                cell(signed(x.gain), pct(share(x.gain, x.paid)), tone(x.gain)),
                cell(fmt(x.value), searched("pFindTable") ? fmt(x.weight * 100, 1) + "%" : "100%"),
                ...(editable() ? [el("td")] : []),
              ),
            ),
          ]
        : []),
    );
    paintSold();
    paintMoves();
    paintDividends();
  }
  // The sales, the latest first
  function paintSold() {
    const list = scene.sold
        .filter((x) => matches("pFindSold", x.sale))
        .sort((a, b) => (a.sale.date > b.sale.date ? -1 : 1)),
      sum = (f) => total(list, f);
    $("pSoldBox").hidden = !scene.sold.length;
    const heads = [
      ["Name", "", "The company or ETF you sold."],
      ["Shares", "", "How many shares you sold."],
      ["Sell price", "Date", "What you got per share, without costs. Below it is the date of the sale."],
      ["Buy value", "bought", HELP.soldCost],
      ["You got", "Costs", HELP.income],
      [taxed() ? "Gain after tax" : "Gain", "%", HELP.taken],
    ];
    $("pSold").replaceChildren(
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          ...heads.map(([title, small, text]) =>
            explain(el("th", {}, title, el("small", { textContent: small })), title, [text]),
          ),
          ...(editable() ? [el("th")] : []),
        ),
      ),
      el(
        "tbody",
        {},
        ...(list.length ? [] : [noneFound(7)]),
        ...list.map(({ sale, h, cost, income, gain, tax, since }) =>
          el(
            "tr",
            {},
            el(
              "td",
              {},
              el(
                "div",
                { className: "who" },
                square(h.colour),
                el(
                  "span",
                  {},
                  sale.name,
                  el("small", { textContent: sale.symbol }),
                  ...soldTags(sale, h, cost, income),
                ),
              ),
            ),
            cell(amount(sale.raw.shares)),
            cell(fmt(sale.cash ? sale.price * sale.unit : sale.raw.price), nice(dayOf(sale.date))),
            cell(fmt(cost), nice(since)),
            cell(fmt(income), sale.costs ? fmt(sale.costs) : ""),
            gainCell(gain, tax, cost, "Gain from this sale"),
            ...(editable() && sale.cash ? [el("td")] : []),
            ...(editable() && !sale.cash
              ? [
                  el(
                    "td",
                    {},
                    el("button", { textContent: "Change", onclick: () => openSale(sale.symbol, sale.raw) }),
                    " ",
                    removeButton(
                      "sales",
                      sale,
                      `Delete this sale of ${sale.name}? You then own the shares again.`,
                    ),
                  ),
                ]
              : []),
          ),
        ),
      ),
      ...(list.length > 1
        ? [
            el(
              "tfoot",
              {},
              el(
                "tr",
                {},
                el("td", { textContent: sumName("pFindSold") }),
                el("td"),
                el("td"),
                cell(fmt(sum((x) => x.cost))),
                cell(fmt(sum((x) => x.income))),
                gainCell(
                  sum((x) => x.gain),
                  sum((x) => x.tax),
                  sum((x) => x.cost),
                  "Gain from all sales",
                ),
                ...(editable() ? [el("td")] : []),
              ),
            ),
          ]
        : []),
    );
  }
  // ---- A search field for each section ----
  // "loreal" finds L'Oréal: capitals, accents and signs don't matter
  const plainText = (x) =>
    x
      .normalize("NFD")
      .replace(/[\u0300-\u036f]/g, "")
      .toLowerCase()
      .replace(/[^\p{L}\p{N}]+/gu, "");
  const searched = (id) => plainText($(id).value);
  // Shares from a spin-off are also found by the name of the old company
  const matches = (id, { symbol, name }) => {
    const parents = scene.notes
      .filter((x) => x.type === "spin" && x.child.symbol === symbol)
      .flatMap((x) => [x.name, x.symbol]);
    return [name, symbol, ...parents].some((x) => plainText(x).includes(searched(id)));
  };
  const noneFound = (colSpan) =>
    el("tr", {}, el("td", { colSpan, className: "pNone", textContent: "No company found." }));
  const sumName = (id) => (searched(id) ? "Total of those found" : "Total");
  const clearSearch = () => {
    for (const id of ["pFindTable", "pFindDividends", "pFindSold", "pFindMoves"]) $(id).value = "";
  };
  $("pFindTable").oninput = () => {
    if (!scene) return;
    paintTable();
    paintCharts();
  };
  $("pFindDividends").oninput = () => scene && paintDividends();
  $("pFindSold").oninput = () => scene && paintSold();
  $("pFindMoves").oninput = () => scene && paintMoves();
  // ---- Shares that weren't bought: free shares, splits and spin-offs ----
  const each = (n, d) => (d === 1 ? `${amount(n)} for 1` : `${amount(n)} for ${amount(d)}`),
    sharesOf = (n) => `${amount(n)} ${Math.abs(n - 1) < 1e-6 ? "share" : "shares"}`;
  const paidOutWords = (x) =>
    x.part > 1e-6
      ? ` The remaining fraction of ${amount(x.part)} can't be owned, so Opulesco assumes that your bank paid it out${x.each ? ` at about ${euro(x.part * x.each)}` : ""}.`
      : "";
  function splitWords(x) {
    const more = x.after - x.before;
    if (x.den > x.num)
      return `${nice(x.day)}: ${amount(x.den)} old shares became ${amount(x.num)}. Your ${sharesOf(x.before)} became ${amount(x.after)}, each worth more.${paidOutWords(x)}`;
    return x.num / x.den < 1.5
      ? `${nice(x.day)}: ${x.name} gave its shareholders ${amount(x.num - x.den)} free ${x.num - x.den === 1 ? "share" : "shares"} for every ${amount(x.den)}. You owned ${sharesOf(x.before)} and got ${amount(more)}, so you had ${amount(x.after)}.${paidOutWords(x)}`
      : `${nice(x.day)}: share split, ${each(x.num, x.den)}. Your ${sharesOf(x.before)} became ${amount(x.after)}, each worth less.${paidOutWords(x)}`;
  }
  const spinWords = (x) =>
    `${nice(x.day)}: ${x.name} split off ${x.child.name} and gave its shareholders 1 new share for every ${amount(1 / x.ratio)}. For your ${sharesOf(x.before)} you got ${amount(x.after)}.${paidOutWords(x)}`;
  // A calculation for the explanations: [[what, calculation], ...]. lines = the same for the debug report
  function math(rows) {
    const draw = () =>
      el(
        "dl",
        { className: "pMath" },
        ...rows.flatMap(([what, sum]) => [el("dt", { textContent: what }), el("dd", { textContent: sum })]),
      );
    draw.lines = rows.map(([what, sum]) => `  ${what}: ${sum}`);
    return draw;
  }
  function spinMath(x) {
    const paid = x.moved / x.share,
      n = x.after + x.part,
      child = tools.shortName(x.child.symbol, x.child.name),
      parent = tools.shortName(x.symbol, x.name);
    return math([
      [
        "New shares",
        `${amount(x.before)} ${x.ratio < 1 ? "÷ " + amount(1 / x.ratio) : "× " + amount(x.ratio)} = ${amount(n)}`,
      ],
      [
        "Part of the cost that moves",
        x.published
          ? `${fmt(x.share * 100)}%, published by ${parent}`
          : `1 − 1 ÷ ${amount(x.factor)} = ${fmt(x.share * 100)}%, from the drop in price`,
      ],
      ["Cost of " + child, `${fmt(paid)} × ${fmt(x.share * 100)}% = ${euro(x.moved)}`],
      ["Cost per new share", `${fmt(x.moved)} ÷ ${amount(n)} = ${euro(x.moved / n)}`],
      [`Cost left for ${parent}`, `${fmt(paid)} − ${fmt(x.moved)} = ${euro(paid - x.moved)}`],
      [
        "Per old share",
        `${fmt(paid - x.moved)} ÷ ${amount(x.before)} = ${euro((paid - x.moved) / x.before)}`,
      ],
    ]);
  }
  function splitMath(x) {
    const n = x.after + x.part;
    return math([
      ["New number", `${amount(x.before)} × ${amount(x.num)} ÷ ${amount(x.den)} = ${amount(n)}`],
      ...(x.part > 1e-6
        ? [
            ["Whole shares", `${amount(n)} − ${amount(x.part)} = ${amount(x.after)}`],
            ...(x.each
              ? [["Paid out", `${amount(x.part)} × ${fmt(x.each)} = ${euro(x.part * x.each)}`]]
              : []),
          ]
        : []),
      ["Cost per share before", `${fmt(x.cost)} ÷ ${amount(x.before)} = ${euro(x.cost / x.before)}`],
      ["Cost per share after", `${fmt(x.cost)} ÷ ${amount(n)} = ${euro(x.cost / n)}`],
    ]);
  }
  const spinTexts = (x) => [spinWords(x), spinMath(x)],
    splitTexts = (x) => [splitWords(x), splitMath(x)];
  // { kind, tag, title, texts } for a holding whose number of shares differs from what was bought, or null
  function difference(h) {
    const own = scene.notes.filter((x) => x.symbol === h.symbol),
      from = scene.notes.filter((x) => x.type === "spin" && x.child.symbol === h.symbol),
      splits = own.filter((x) => x.type === "split"),
      gave = own.filter((x) => x.type === "spin"),
      unknown = own.filter((x) => x.type === "unknown"),
      added = total(splits, (x) => x.after - x.before),
      gift = splits.every((x) => x.num > x.den && x.num / x.den < 1.5),
      texts = [];
    if (from.length) {
      texts.push("You didn't buy these shares. You got them because you owned shares of another company.");
      for (const x of from)
        texts.push(
          ...spinTexts(x),
          `Part of what you paid for ${x.name} now counts as the cost of these shares.`,
        );
      texts.push("If your bank sold them, click “Sell” and enter the sale.");
    }
    if (splits.length) {
      texts.push(
        gift
          ? "You own more shares than you bought, because the company gave you free shares."
          : "The number of shares differs from what you bought, because of a share split.",
        ...splits.flatMap(splitTexts),
        "You paid nothing for this. The average price per share changes accordingly, and what you paid in total stays the same.",
      );
    }
    for (const x of gave)
      texts.push(
        ...spinTexts(x),
        `Part of what you paid now counts as the cost of the new shares. So the buy price shown here is lower than what you paid.`,
      );
    for (const x of unknown)
      texts.push(
        `${nice(x.day)}: Yahoo changed the earlier prices by an odd ratio. That usually means that ${x.name} split off a company that Opulesco doesn't know yet. If you got shares of it, add them under “Spin-off check” at the bottom of the page.`,
      );
    if (!texts.length) return null;
    return from.length || (!splits.length && gave.length)
      ? {
          kind: "spin",
          tag: from.length ? "from " + tools.shortName(from[0].symbol, from[0].name) : "spin-off",
          texts,
        }
      : splits.length
        ? {
            kind: "extra",
            tag: gift ? `+${amount(added)} free ${added === 1 ? "share" : "shares"}` : "share split",
            texts,
          }
        : { kind: "ask", tag: "please check", texts };
  }
  const tagOf = (kind, textContent) => el("em", { className: "pTag " + kind, textContent });
  // Says under a sale if the sold shares weren't simply bought: from a spin-off, with free shares or after a split
  function soldTags(sale, h, cost, income) {
    const tags = [],
      add = (kind, tag, texts) => tags.push(explain(tagOf(kind, tag), h.name, texts)),
      own = h.parts.filter((x) => x.sale?.id === sale.id),
      day = dayOf(sale.date),
      received = own.filter((x) => x.lot.given),
      notes = scene.notes.filter((x) => x.day <= day),
      // Ends each explanation
      result = math([
        ["Gain from this sale, before tax", `${fmt(income)} − ${fmt(cost)} = ${signed(income - cost)} EUR`],
      ]);
    if (sale.cash)
      add("extra", "fraction paid out", [
        "You didn't sell this yourself. Free shares or a spin-off left you with a fraction of a share. Banks sell such fractions and pay out the money. The amount is an estimate with that day's closing price.",
        math([["Paid out", `${amount(sale.raw.shares)} × ${fmt(sale.price * sale.unit)} = ${euro(income)}`]]),
        result,
      ]);
    if (received.length) {
      const from = [...new Set(received.map((x) => x.lot.given.name))],
        n = total(received, (x) => x.shares) / sale.unit;
      add("spin", "from " + from.map((x) => tools.shortName("", x)).join(", "), [
        `${own.length === received.length ? "You didn't buy these shares" : `You didn't buy ${amount(n)} of these shares`}. You got them from a spin-off. Their cost was taken over from the old shares.`,
        ...notes.filter((x) => x.type === "spin" && x.child.symbol === sale.symbol).flatMap(spinTexts),
        result,
      ]);
    }
    if (!sale.cash) {
      // The same shares, counted on the day of purchase and on the day of the sale
      const changed = own.filter((x) => !x.lot.counted && Math.abs(x.lot.unit / sale.unit - 1) > 1e-9),
        gained = total(changed, (x) => x.shares / sale.unit - x.shares / x.lot.unit),
        // Fractions were paid out, so only whole free shares can be among them
        more = Number.isInteger(sale.raw.shares) ? Math.floor(gained + 1e-6) : gained;
      if (changed.length) {
        const first = Math.min(...changed.map((x) => x.day)),
          splits = notes.filter((x) => x.type === "split" && x.symbol === sale.symbol && x.day > first),
          gift = splits.every((x) => x.num > x.den && x.num / x.den < 1.5);
        add(
          "extra",
          gift
            ? `incl. ${more ? amount(more) + " " : ""}free ${Math.abs(more - 1) < 1e-6 ? "share" : "shares"}`
            : "after a share split",
          [
            gift
              ? "Some of the sold shares were free shares from the company. You paid nothing for them."
              : "The number of shares sold differs from the number bought, because there was a share split in between.",
            ...splits.flatMap(splitTexts),
            result,
          ],
        );
      }
    }
    const gone = new Set(own.flatMap((x) => (x.lot.moves || []).map((m) => m.day)).filter((d) => d <= day)),
      gave = notes.filter((x) => x.type === "spin" && x.symbol === sale.symbol && gone.has(x.day));
    if (gave.length)
      add(
        "spin",
        [...new Set(gave.map((x) => tools.shortName(x.child.symbol, x.child.name)))].join(", ") +
          " split off",
        [
          ...gave.flatMap(spinTexts),
          "Part of what you paid now counts as the cost of the new shares. So the buy value here is lower than what you paid.",
          result,
        ],
      );
    return tags;
  }
  // A gain after tax; the figures before tax appear under the mouse
  function gainCell(gain, tax, cost, title) {
    const td = cell(signed(gain - tax), pct(share(gain - tax, cost)), tone(gain - tax));
    return taxed() ? explain(td, title, beforeTax(gain, tax)) : td;
  }
  // All purchases and sales in the order of their dates, like the transactions of a bank
  const FEW = 15; // so many are shown before "Show all"
  let searchedIn = "", // the portfolio that the search fields belong to
    oldestFirst = false,
    allMoves = false;
  // Banks give prices with up to three decimals
  const exact = (n) => n.toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 3 });
  // Free shares, splits and spin-offs as lines among the transactions
  function extraMoves(p) {
    const { notes, sales } = real(p);
    return [
      ...notes
        .filter((x) => x.type !== "unknown")
        .map((n) => {
          const spin = n.type === "spin",
            { symbol, name } = spin ? n.child : n,
            shares = spin ? n.after : n.after - n.before;
          return {
            x: { id: "", symbol, name, shares, date: new Date(n.day * DAY).toISOString().slice(0, 10) },
            ...{ extra: spin ? "Spin-off" : n.num > n.den && n.num / n.den < 1.5 ? "Free shares" : "Split" },
            ...{
              portfolio: p.name,
              kind: spin ? "spin" : "extra",
              texts: spin ? spinTexts(n) : splitTexts(n),
            },
          };
        }),
      ...sales
        .filter((x) => x.cash)
        .map((x) => ({
          x: { ...x, shares: x.raw.shares, price: x.price * x.unit },
          ...{ extra: "Paid out", sale: true, money: x.shares * x.price, portfolio: p.name, kind: "extra" },
          texts: [
            "The fraction of a share that was left over. The amount is an estimate with that day's closing price.",
            math([
              [
                "Paid out",
                `${amount(x.raw.shares)} × ${fmt(x.price * x.unit)} = ${euro(x.shares * x.price)}`,
              ],
            ]),
          ],
        })),
    ];
  }
  function paintMoves() {
    // On the same day: purchases, then sales, then free shares and the like
    const order = (m) => (m.extra ? 2 : m.sale ? 1 : 0);
    const list = shownPortfolios()
        .flatMap((p) => [
          ...p.purchases.map((x) => ({ x, portfolio: p.name, money: -(x.shares * x.price + x.costs) })),
          ...p.sales.map((x) => ({ x, portfolio: p.name, sale: true, money: x.shares * x.price - x.costs })),
          ...extraMoves(p),
        ])
        .filter((m) => matches("pFindMoves", m.x))
        // On the same day, purchases come before sales
        .sort((a, b) => (a.x.date < b.x.date ? -1 : a.x.date > b.x.date ? 1 : order(a) - order(b))),
      [bought, sold] = [list.filter((m) => !m.sale && !m.extra), list.filter((m) => m.sale && !m.extra)],
      costs = total([...bought, ...sold], (m) => m.x.costs);
    if (!oldestFirst) list.reverse();
    $("pMovesSum").hidden = !bought.length && !sold.length;
    $("pMovesSum").textContent =
      `${counted(bought.length, "purchase")} for ${euro(-total(bought, (m) => m.money))}` +
      (sold.length ? ` and ${counted(sold.length, "sale")} for ${euro(total(sold, (m) => m.money))}` : "") +
      (costs > 0.005 ? `. Costs of ${euro(costs)} are included.` : ".");
    const sort = el(
      "button",
      {
        onclick: () => {
          oldestFirst = !oldestFirst;
          paintMoves();
        },
      },
      "Date " + (oldestFirst ? "▴" : "▾"),
    );
    const heads = [
      [
        "Type",
        "Whether you bought or sold. Coloured lines are free shares, splits and spin-offs, which Opulesco adds by itself.",
      ],
      ["Name", "The company or ETF."],
      ["Shares", "How many shares you bought or sold."],
      ["Price in EUR", "The price per share, without costs."],
      ["Costs", "The costs you entered, such as fees."],
      ["Amount in EUR", "The money that moved, costs included. Minus: you paid it. Plus: you got it."],
      [taxed() ? "Gain after tax" : "Gain", HELP.taken],
    ];
    const gains = new Map(scene.sold.map((s) => [s.sale.id, s])),
      colours = new Map(scene.all.map((h) => [h.symbol, h.colour]));
    $("pMoves").replaceChildren(
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          explain(
            el("th", {}, sort),
            "Date",
            ["The day you bought or sold. Click to turn the order round."],
            sort,
          ),
          ...heads.map(([title, text]) => explain(el("th", { textContent: title }), title, [text])),
        ),
      ),
      el(
        "tbody",
        {},
        ...(list.length ? [] : [noneFound(8)]),
        ...list
          .slice(0, allMoves || searched("pFindMoves") ? list.length : FEW)
          .map(({ x, sale, money, portfolio, extra, kind, texts }) => {
            const result = sale && gains.get(x.id);
            return el(
              "tr",
              {},
              el("td", { textContent: nice(dayOf(x.date)) }),
              extra
                ? explain(el("td", {}, tagOf(kind, extra)), extra, texts)
                : el("td", { textContent: sale ? "Sell" : "Buy" }),
              el(
                "td",
                {},
                el(
                  "div",
                  { className: "who" },
                  square(colours.get(x.symbol)),
                  el(
                    "span",
                    {},
                    x.name,
                    el("small", {
                      textContent: [x.symbol, P.id === ALL ? portfolio : ""].filter(Boolean).join(" · "),
                    }),
                  ),
                ),
              ),
              cell((extra && !sale && x.shares > 0 ? "+" : "") + amount(x.shares)),
              cell(x.price ? exact(x.price) : ""),
              cell(x.costs ? fmt(x.costs) : ""),
              cell(money == null ? "" : signed(money)),
              result ? gainCell(result.gain, result.tax, result.cost, "Gain from this sale") : el("td"),
            );
          }),
      ),
    );
    $("pMovesAll").hidden = list.length <= FEW || !!searched("pFindMoves");
    $("pMovesAll").textContent = allMoves ? "Show fewer" : `Show all ${list.length}`;
    $("pMovesAll").onclick = () => {
      allMoves = !allMoves;
      paintMoves();
    };
  }
  // Every dividend with its calculation, by company
  const openDividends = new Set();
  function paintDividends() {
    const paying = scene.good.filter((h) => h.payments.length),
      list = paying.filter((h) => matches("pFindDividends", h)).sort((a, b) => b.dividends - a.dividends),
      sum = (key) => total(list, (h) => h[key]),
      net = taxed(),
      paidOut = (title, money, left) => {
        const td = cell(fmt(left));
        return net ? explain(td, title, beforeTax(money, money - left)) : td;
      };
    $("pDividendsBox").hidden = !paying.length;
    $("pDividendsNote").textContent =
      `Shares × dividend per share, converted to euros, ${net ? "after" : "before"} tax. ` +
      "Click an arrow to see every payment. " +
      "Please check the number of shares: if several purchases were entered as one, all shares count from the first date, and the sum is too high.";
    const heads = [
      ["Name", "", "The company or ETF that paid."],
      ["Payments", "", "How many dividends were paid while you owned shares."],
      ["Last 12 months", "EUR", `The dividends of the last 12 months, ${net ? "after" : "before"} tax.`],
      [
        "Dividends so far",
        "EUR",
        `All dividends since your first purchase, ${net ? "after" : "before"} tax.`,
      ],
    ];
    const rows = list.flatMap((h) => {
      const fold = el("button", { className: "fold", textContent: openDividends.has(h.symbol) ? "▾" : "▸" });
      fold.setAttribute("aria-expanded", openDividends.has(h.symbol));
      fold.setAttribute("aria-label", "Dividends of " + h.name);
      fold.onclick = () => {
        if (!openDividends.delete(h.symbol)) openDividends.add(h.symbol);
        paintDividends();
      };
      const tr = el(
        "tr",
        {},
        el("td", {}, el("div", { className: "who" }, fold, square(h.colour), el("span", {}, h.name))),
        cell(String(h.payments.length)),
        paidOut(h.name + ", last 12 months", h.lastYear, h.netLastYear),
        paidOut(h.name + ", all dividends", h.dividends, h.netDividends),
      );
      if (!openDividends.has(h.symbol)) return [tr];
      const lines = [...h.payments].reverse().map((x) => {
        const each = x.each.toLocaleString("en-GB", { minimumFractionDigits: 2, maximumFractionDigits: 4 }),
          rate = x.rate.toLocaleString("en-GB", { maximumFractionDigits: 4 });
        return el("li", {
          textContent:
            `${nice(x.day)}: ${amount(x.shares)} ${x.shares === 1 ? "share" : "shares"} × ${each} ${x.currency}` +
            (x.currency === "EUR" ? "" : ` = ${fmt(x.shares * x.each)} ${x.currency}, divided by ${rate}`) +
            ` = ${euro(x.money)}` +
            (net ? `, after tax ${euro(x.money - x.tax)}` : ""),
        });
      });
      return [tr, el("tr", { className: "more" }, el("td", { colSpan: 4 }, el("ul", {}, ...lines)))];
    });
    $("pDividends").replaceChildren(
      el(
        "thead",
        {},
        el(
          "tr",
          {},
          ...heads.map(([title, small, text]) =>
            explain(el("th", {}, title, el("small", { textContent: small })), title, [text]),
          ),
        ),
      ),
      el("tbody", {}, ...rows, ...(rows.length ? [] : [noneFound(4)])),
      el(
        "tfoot",
        {},
        el(
          "tr",
          {},
          el("td", { textContent: sumName("pFindDividends") }),
          cell(String(total(list, (h) => h.payments.length))),
          paidOut("All companies, last 12 months", sum("lastYear"), sum("netLastYear")),
          paidOut("All companies, all dividends", sum("dividends"), sum("netDividends")),
        ),
      ),
    );
  }
  // Deletes one purchase or sale after a question
  const removeButton = (kind, entry, question) =>
    el("button", {
      textContent: "Delete",
      onclick: attempt(async () => {
        if (!confirm(question)) return;
        await change((all) => {
          const p = all.find((x) => x.id === P.id);
          p[kind] = p[kind].filter((x) => x.id !== entry.id);
        });
        if (editing === entry.id) closeForms();
        show();
      }),
    });
  const cell = (big, small = "", mood = "") =>
    el("td", { className: mood }, big, el("small", { textContent: small }));
  const amount = (n) => n.toLocaleString("en-GB", { maximumFractionDigits: 4 });
  const square = (colour) => {
    const k = el("i", { className: "k" });
    k.style.background = colour;
    return k;
  };
  function row(h) {
    const toggle = el("button", { className: "fold", textContent: open.has(h.symbol) ? "▾" : "▸" });
    toggle.setAttribute("aria-expanded", open.has(h.symbol));
    toggle.setAttribute("aria-label", "Purchases of " + h.name);
    toggle.onclick = () => {
      if (!open.delete(h.symbol)) open.add(h.symbol);
      paintTable();
    };
    const n = new Set(h.open.map((x) => x.lot)).size,
      other = difference(h),
      name = el(
        "td",
        {},
        el(
          "div",
          { className: "who" },
          toggle,
          square(h.colour),
          el(
            "span",
            {},
            h.name,
            el("small", { textContent: [h.kind, h.symbol, h.exchange].filter(Boolean).join(" · ") }),
            other ? tagOf(other.kind, other.tag) : "",
            spinTag(h),
          ),
        ),
      );
    const given = h.open.every((x) => x.lot.given),
      count = cell(amount(h.shares), given ? "not bought" : n > 1 ? n + " purchases" : "");
    if (other)
      for (const td of [name, count]) {
        explain(td, h.name, other.texts, td === name ? toggle : td);
      }
    const start = [
      name,
      count,
      cell(fmt(h.bought / h.shares), (n > 1 ? "from " : "") + nice(h.since)),
      cell(fmt(h.bought), h.costs ? fmt(h.costs) : ""),
    ];
    if (h.problem)
      return el(
        "tr",
        {},
        ...start,
        el("td", { colSpan: editable() ? 6 : 5, className: "bad", textContent: h.problem }),
      );
    const tr = el(
      "tr",
      {},
      ...start,
      el("td", {}, spark(h)),
      cell(fmt(h.price), nice(h.day)),
      cell(signed(h.today), pct(h.todayShare), tone(h.today)),
      cell(signed(h.gain), pct(h.gainShare), tone(h.gain)),
      cell(fmt(h.value), fmt(h.weight * 100, 1) + "%"),
    );
    tr.lastChild.style.setProperty("--weight", h.weight * 100 + "%");
    tr.lastChild.classList.add("weight");
    if (editable()) {
      const sell = el("button", { textContent: "Sell", onclick: () => openSale(h.symbol) });
      sell.setAttribute("aria-label", "Sell " + h.name);
      tr.append(el("td", { className: "act" }, sell));
    }
    // Pointing at a row picks out its curve
    tr.onpointerenter = () => highlight(h.symbol);
    tr.onpointerleave = () => highlight(null);
    return tr;
  }
  // The price since a single purchase, up to now or to the day when the last of these shares were sold
  function lotSpark(h, lot) {
    if (h.problem) return el("span");
    const own = h.parts.filter((x) => x.lot === lot),
      since = dayOf(lot.date),
      until = own.some((x) => !x.sale) ? Infinity : Math.max(...own.map((x) => x.until)),
      buy = lot.price * costLeft(lot, until);
    return explain(el("span", {}, spark(h, { since, until, buy })), "Price since this purchase", [
      `From ${nice(since)} to ${nice(until === Infinity ? h.T.at(-1) : until)}. The dotted line is ${lot.given ? "the cost" : "what you paid"} per share, ${euro(buy)}${lot.unit !== 1 ? ", converted to today's shares" : ""}.`,
    ]);
  }
  function details(h) {
    const list = h.lots.map((lot) => {
      const own = h.parts.filter((x) => x.lot === lot && !x.sale),
        left = total(own, (x) => x.shares),
        // Fractions that were paid out don't count as sold
        whole = lot.shares - total(h.parts, (x) => (x.lot === lot && x.sale?.cash ? x.shares : 0)),
        gone = whole - left,
        cost = total(own, (x) => x.cost),
        now = left * h.price - cost,
        raw = lot.raw,
        factor = splitFactor(h.events || [], dayOf(lot.date));
      if (lot.given)
        return el(
          "li",
          {},
          el("span", {
            textContent:
              `${nice(dayOf(lot.date))}: ${sharesOf(lot.raw.shares)} from the spin-off of ${lot.given.name}, for those bought on ${nice(lot.given.bought)}. Cost taken over: ${euro(raw.shares * raw.price)}` +
              (gone < 1e-6 ? "" : left < 1e-6 ? ", all sold" : `, ${amount(gone)} of them sold`),
          }),
          lotSpark(h, lot),
          ...(left > 1e-6 && !h.problem
            ? [
                el("b", {
                  className: tone(now),
                  textContent: `${signed(now)} EUR (${pct(share(now, cost))})`,
                }),
              ]
            : [el("span")]),
          el("span"),
        );
      return el(
        "li",
        {},
        el("span", {
          textContent:
            `${nice(dayOf(lot.date))}: ${amount(raw.shares)} × ${fmt(raw.price)} EUR` +
            (lot.costs ? ` + ${fmt(lot.costs)} EUR costs` : "") +
            ` = ${euro(raw.shares * raw.price + lot.costs)}` +
            (lot.unit !== 1 ? `, now ${amount(whole)} shares` : "") +
            (gone < 1e-6 ? "" : left < 1e-6 ? ", all sold" : `, ${amount(gone)} of them sold`),
        }),
        lotSpark(h, lot),
        ...(left > 1e-6 && !h.problem
          ? [el("b", { className: tone(now), textContent: `${signed(now)} EUR (${pct(share(now, cost))})` })]
          : [el("span")]),
        el(
          "span",
          { className: "pDo" },
          ...(editable()
            ? [
                el("button", { textContent: "Change", onclick: () => openForm(raw) }),
                removeButton("purchases", lot, `Delete this purchase of ${h.name}?`),
                ...(Math.abs(factor - 1) > 1e-9 && (!lot.counted || raw.fixed) ? [fixButton(lot)] : []),
              ]
            : []),
        ),
      );
    });
    const notes = [];
    if (h.dividends > 0.005)
      notes.push(
        `Dividends since purchase: ${euro(h.netDividends)}, last 12 months ${euro(h.netLastYear)}, ${taxed() ? "after" : "before"} tax.`,
      );
    if (h.early)
      notes.push(`Yahoo's prices only start on ${nice(h.T[0])}, so the curve is flat before that.`);
    return el(
      "tr",
      { className: "more" },
      el(
        "td",
        { colSpan: 10 },
        el("ul", {}, ...list),
        ...notes.map((textContent) => el("p", { className: "dim", textContent })),
        ...(editable()
          ? [
              el("button", {
                textContent: "Add another purchase",
                onclick: () => openForm(null, h.lots[0]),
              }),
              ...(h.lots.some((x) => !x.given) ? [" ", swapButton(h)] : []),
            ]
          : []),
      ),
    );
  }
  // For those who entered a number of shares that already contains the later free shares
  const fixButton = (lot) => {
    const title = lot.raw.fixed ? "Add free shares" : "Don't add free shares";
    return explain(
      el("button", {
        textContent: title,
        onclick: attempt(async () => {
          await change((all) => {
            const x = all.flatMap((p) => p.purchases).find((x) => x.id === lot.id);
            if (lot.raw.fixed) delete x.fixed;
            else x.fixed = true;
          });
          hideHelp();
          show();
        }),
      }),
      title,
      [
        lot.raw.fixed
          ? "Opulesco takes the number you entered as it is. Click if it doesn't contain the later free shares or splits yet."
          : "Click if the number you entered already contains all later free shares and splits, for example because you copied it from your bank's list of today.",
      ],
    );
  };
  // ---- Another share class or exchange for the same company ----
  const CLASSES = { GOOGL: "class A", GOOG: "class C", "BRK-A": "class A", "BRK-B": "class B" };
  function swapButton(h) {
    const button = el("button", { textContent: "Change share class or exchange" });
    button.onclick = attempt(async () => {
      const box = el("div", { className: "pSwap" }),
        field = el("input", { value: h.name, type: "text", ariaLabel: "Company, symbol or ISIN" }),
        rows = el("div"),
        find = async () => {
          const q = field.value.trim();
          if (q.length < 2) return;
          const found = (await api("/api/securities?q=" + encodeURIComponent(q))).filter(
            (x) => x.symbol !== h.symbol,
          );
          if (field.value.trim() !== q) return;
          rows.replaceChildren(
            ...found.map((x) =>
              el(
                "button",
                { onclick: attempt(() => swap(h, x)) },
                x.name + " ",
                el("small", {
                  textContent: [x.symbol, CLASSES[x.symbol], x.exchange].filter(Boolean).join(" · "),
                }),
              ),
            ),
            ...(found.length
              ? []
              : [el("small", { textContent: "Nothing found. Try the symbol or the ISIN." })]),
          );
        };
      let wait = 0;
      field.oninput = () => {
        clearTimeout(wait);
        wait = setTimeout(attempt(find), 300);
      };
      box.append(
        el("p", {
          textContent: `Now: ${[h.symbol, CLASSES[h.symbol], h.exchange].filter(Boolean).join(" · ")}. Choose the one you own. Your numbers, prices and dates stay as they are.`,
        }),
        field,
        rows,
      );
      button.replaceWith(box);
      await find();
    });
    return button;
  }
  async function swap(h, x) {
    const own = {
      symbol: x.symbol,
      name: x.name,
      kind: x.kind,
      exchange: x.exchange,
      industry: x.industry || "",
    };
    await change((all) => {
      const p = all.find((p) => p.id === P.id);
      for (const one of [...p.purchases, ...p.sales]) if (one.symbol === h.symbol) Object.assign(one, own);
    });
    if (open.delete(h.symbol)) open.add(x.symbol);
    say(
      `Changed: ${h.symbol} is now ${[x.symbol, CLASSES[x.symbol], x.exchange].filter(Boolean).join(" · ")}.`,
    );
    show();
  }
  // The small curve of the price since the first purchase; the dotted line is the average buy price
  // one = { since, until, buy } for a single purchase
  function spark(h, one = { since: h.since, until: Infinity, buy: h.bought / h.shares }) {
    const from = Math.max(0, at(h.T, one.since)),
      v = h.V.slice(from, at(h.T, one.until) + 1),
      W = 90,
      H = 34,
      { buy } = one;
    const svg = sv("svg", { viewBox: `0 0 ${W} ${H}`, class: "spark", "aria-hidden": true });
    if (v.length < 2) return svg;
    const lo = Math.min(buy, ...v),
      hi = Math.max(buy, ...v),
      Y = (x) => H - 3 - ((x - lo) / (hi - lo || 1)) * (H - 6),
      step = Math.max(1, Math.floor(v.length / 120)),
      points = [];
    for (let i = 0; i < v.length; i += step) points.push([i, v[i]]);
    if (points.at(-1)[0] !== v.length - 1) points.push([v.length - 1, v.at(-1)]);
    svg.append(
      sv("line", { x1: 0, x2: W, y1: Y(buy), y2: Y(buy), stroke: "var(--dim)", "stroke-dasharray": "2 3" }),
      sv("polyline", {
        points: points
          .map(([i, x]) => ((i / (v.length - 1)) * W).toFixed(1) + "," + Y(x).toFixed(1))
          .join(" "),
        fill: "none",
        stroke: h.colour,
        "stroke-width": 1.6,
      }),
    );
    return svg;
  }

  // ---- Curves ----
  function firstDay() {
    const months = Object.fromEntries(RANGES)[P.range];
    if (!months) return scene.start;
    const d = new Date(scene.end * DAY),
      day = d.getUTCDate();
    d.setUTCDate(1);
    d.setUTCMonth(d.getUTCMonth() - months);
    d.setUTCDate(Math.min(day, new Date(Date.UTC(d.getUTCFullYear(), d.getUTCMonth() + 1, 0)).getUTCDate()));
    return Math.max(scene.start, d / DAY);
  }
  function paintCharts() {
    if (!scene?.good.length) {
      for (const id of ["pWhole", "pCompanies"]) $(id).querySelector("svg").replaceChildren();
      for (const id of ["pWholeKey", "pCompaniesKey"]) $(id).replaceChildren();
      $("pResult").textContent = "";
      return;
    }
    const start = firstDay(),
      { end, index } = scene,
      from = Math.max(0, at(scene.t, start)),
      t = scene.t.slice(from),
      mode = P.mode,
      percent = mode === "growth",
      // From the first purchase on, the difference between the buy price and that day's closing price counts too
      cut = (x) =>
        percent
          ? x.growth.slice(from).map((y) => (y / (from ? x.growth[from] : 1)) * 100)
          : x[mode].slice(from);
    const lines = [
      ...(index && !index.problem
        ? [{ name: index.name, colour: COL[1], t, v: cut(index), width: 1.8 }]
        : []),
      ...(mode === "value"
        ? [{ name: "Paid in", colour: "var(--dim)", t, v: scene.paid.slice(from), dash: "6 4", width: 1.8 }]
        : []),
      {
        name: "Your portfolio",
        colour: "var(--acc)",
        t,
        v: cut(scene),
        width: 2.6,
      },
    ];
    plot($("pWhole"), { lines, percent, start, end, gain: mode === "gain" });
    $("pWholeKey").replaceChildren(
      ...[...lines].reverse().map((x) => {
        const mark = square(x.colour);
        if (x.dash)
          mark.style.background = "repeating-linear-gradient(90deg, var(--dim) 0 5px, transparent 5px 7px)";
        const last = x.v.at(-1);
        return el(
          "span",
          {},
          mark,
          ` ${x.name}: ${isNaN(last) ? "money used up" : percent ? pct(last / 100 - 1) : mode === "gain" ? signed(last) + " EUR" : euro(last)}`,
        );
      }),
    );
    const key = mode === "gain" ? "gain" : "value",
      mine = scene[key].at(-1),
      other = index?.[key]?.at(-1),
      result = (x) => `${x < 0 ? "lost" : "earned"} ${euro(Math.abs(x))}`;
    $("pResult").textContent = !index
      ? ""
      : index.problem
        ? `${index.name} can't be shown: ${index.problem}.`
        : index.empty
          ? `With the same purchases and sales in the ${index.name}, your money would have run out on ${nice(index.empty)}. So your portfolio did better.`
          : mode === "gain"
            ? `You have ${result(mine)}. The same money on the same days in the ${index.name} would have ${result(other)}.`
            : `The same money on the same days in the ${index.name}${scene.sold.length ? ", with the same amounts taken out," : ""} would be worth ${euro(other)} today. Your portfolio is ${euro(Math.abs(mine - other))} ${mine >= other ? "ahead" : "behind"}.`;
    $("pWarn").textContent = disagreement(from);
    $("pWholeNote").textContent = percent
      ? "This isn't your personal profit. It shows how well the shares did, no matter how much money was in them: what 100 EUR would have become if it had stayed in your portfolio the whole time. That makes it comparable with an index. Your own result is under “Gain in EUR”."
      : mode === "gain"
        ? "What you have really earned or lost since your first purchase, up to each day: the value of your shares, plus the money from sales, minus everything you paid. Buying and selling don't make this line jump. Taxes aren't taken off here."
        : "The line jumps up when you bought something and down when you sold something, because money was put in or taken out on that day. The distance to the dashed line is the gain of the shares you owned then.";

    const rising = P.each === "growth",
      shown = scene.good.filter((h) => matches("pFindTable", h)),
      own = shown
        .map((h) => {
          const k = Math.max(0, at(h.line.t, start)),
            v = h.line.value.slice(k);
          return {
            symbol: h.symbol,
            name: h.name,
            colour: h.colour,
            t: h.line.t.slice(k),
            v: rising ? v.map((x, i) => (x / h.line.paid[k + i]) * 100) : v,
            width: 1.8,
            until: h.open.length ? Infinity : h.line.t.at(-1) + 1,
          };
        })
        .filter((x) => x.t.length && x.until > start);
    for (const x of fixed) if (!scene.good.some((h) => h.symbol === x)) fixed.delete(x);
    plot($("pCompanies"), { lines: own, percent: rising, start, end });
    $("pCompaniesKey").replaceChildren(
      ...shown.map((h) => {
        const b = el(
          "button",
          {
            title:
              "Click to keep this curve and make the others pale. You can keep several. Click again to release it.",
            onclick: () => fix(h.symbol),
            onpointerenter: () => highlight(h.symbol),
            onpointerleave: () => highlight(null),
          },
          square(h.colour),
          tools.shortName(h.symbol, h.name) + (h.open.length ? "" : " (sold)"),
        );
        b.dataset.key = h.symbol;
        return b;
      }),
    );
    highlight(null);
    $("pCompaniesNote").textContent = rising
      ? "Click companies or their curves to keep them and make the others pale. Click again to release one; “Reset” brings back all. Gain or loss compared with what you paid, costs included. 0% is your buy price. After another purchase, the average counts. A curve ends when you sold all shares."
      : "Click companies or their curves to keep them and make the others pale. Click again to release one; “Reset” brings back all. What each holding was worth on that day. The line jumps when you bought more or sold some.";
  }
  // In words, when the shares did well but the money didn't, or the other way round. from = first day shown
  function disagreement(from) {
    const shares = scene.growth.at(-1) / (from ? scene.growth[from] : 1) - 1,
      money = scene.gain.at(-1) - (from ? scene.gain[from] : 0);
    if (Math.abs(shares) < 0.005 || Math.abs(money) < 1 || shares > 0 === money > 0) return "";
    const size = fmt(Math.abs(shares) * 100, 1) + "%",
      when = from ? "In this period, your" : "Your";
    return shares > 0
      ? `${when} shares rose ${size}, but you lost ${euro(-money)}, because more of your money was invested when prices fell than when they rose.`
      : `${when} shares fell ${size}, but you earned ${euro(money)}, because more of your money was invested when prices rose than when they fell.`;
  }
  // The companies that were clicked on: their curves stay, the others are pale. Another click or "Reset" ends it
  const fixed = new Set();
  function fix(symbol) {
    if (!fixed.delete(symbol)) fixed.add(symbol);
    highlight(null);
  }
  $("pReset").onclick = () => {
    fixed.clear();
    highlight(null);
  };
  // Those that the search field lets through
  const kept = () =>
    new Set([...fixed].filter((x) => scene.good.some((h) => h.symbol === x && matches("pFindTable", h))));
  // symbol = the company under the mouse; its curve can be seen, too
  function highlight(symbol) {
    const fixed = kept();
    for (const path of $("pCompanies").querySelectorAll("[data-symbol]")) {
      const own = path.dataset.symbol;
      path.style.opacity = (!fixed.size && !symbol) || own === symbol || fixed.has(own) ? 1 : 0.12;
    }
    $("pCompaniesKey").classList.toggle("fixed", fixed.size > 0);
    for (const b of $("pCompaniesKey").children) b.setAttribute("aria-pressed", fixed.has(b.dataset.key));
    $("pReset").disabled = !fixed.size;
  }

  // Draws lines with scales, dates and a box with the values under the mouse
  function plot(box, view) {
    const svg = box.querySelector("svg"),
      tip = box.querySelector(".pTip"),
      { lines, percent, start, end, gain } = view,
      zero = percent ? 100 : gain ? 0 : NaN, // the line for neither gain nor loss
      W = svg.clientWidth,
      H = svg.clientHeight;
    box.view = view;
    svg.replaceChildren();
    tip.hidden = true;
    svg.onpointermove = svg.onpointerleave = null;
    if (W < 80 || !lines.length || end <= start) return;
    const top = 10,
      bottom = H - 26,
      right = W - 74,
      scale = makeScale(percent ? "%" : "EUR", lines, top, bottom),
      X = (d) => 8 + ((d - start) / (end - start)) * (right - 8);
    for (const v of scale.ticks)
      svg.append(
        sv("line", { x1: 8, x2: right, y1: scale.Y(v), y2: scale.Y(v), stroke: "var(--line)" }),
        sv("text", { x: right + 8, y: scale.Y(v) + 4 }, scale.label(v)),
      );
    if (scale.Y(zero) > top && scale.Y(zero) < bottom)
      svg.append(
        sv("line", {
          ...{ x1: 8, x2: right, y1: scale.Y(zero), y2: scale.Y(zero) },
          ...{ stroke: "var(--dim)", "stroke-dasharray": "4 4" },
        }),
      );
    // Dates below the chart: days, months or years, as many as fit
    const span = end - start,
      most = Math.max(2, Math.floor(right / 95));
    const label = (d, options) =>
      svg.append(
        sv(
          "text",
          { x: X(d), y: H - 6, "text-anchor": "middle" },
          new Date(d * DAY).toLocaleDateString("en-GB", { ...options, timeZone: "UTC" }),
        ),
      );
    const fits = (d) => X(d) > 24 && X(d) < right - 14;
    if (span < 75) {
      const step = Math.max(1, Math.ceil(span / most));
      for (let d = Math.ceil(start); d <= end; d += step)
        if (fits(d)) label(d, { day: "numeric", month: "short" });
    } else {
      const step = [1, 2, 3, 6, 12, 24, 60, 120].find((m) => span / 30.44 / m <= most) || 240,
        first = new Date(start * DAY).getUTCFullYear();
      for (let y = step > 12 ? first - (first % (step / 12)) : first, m = 0; ; m += step) {
        const d = Date.UTC(y, m, 1) / DAY;
        if (d > end) break;
        if (d >= start && fits(d))
          label(d, new Date(d * DAY).getUTCMonth() ? { month: "short" } : { year: "numeric" });
      }
    }
    for (const x of lines) {
      const path = sv("path", {
        d: x.t
          .map((d, i) =>
            isNaN(x.v[i])
              ? ""
              : (i && !isNaN(x.v[i - 1]) ? "L" : "M") +
                Math.max(8, X(d)).toFixed(1) +
                " " +
                scale.Y(x.v[i]).toFixed(1),
          )
          .join(""),
        ...{ fill: "none", stroke: x.colour, "stroke-width": x.width, "stroke-linejoin": "round" },
        ...(x.dash ? { "stroke-dasharray": x.dash } : {}),
      });
      if (x.symbol) path.dataset.symbol = x.symbol;
      svg.append(path);
      if (x.t.length === 1) {
        const dot = sv("circle", { cx: X(x.t[0]), cy: scale.Y(x.v[0]), r: 3, fill: x.colour });
        if (x.symbol) dot.dataset.symbol = x.symbol;
        svg.append(dot);
      }
    }
    if (box.id === "pCompanies") highlight(null); // also after the window changed its size
    const guide = sv("line", { y1: top, y2: bottom, stroke: "var(--dim)", visibility: "hidden" });
    svg.append(guide);
    // The company whose curve is nearest to the mouse, if it is near enough to be meant
    const nearest = (e) => {
      const r = svg.getBoundingClientRect(),
        d = start + ((e.clientX - r.left - 8) / (right - 8)) * span,
        found = lines
          .filter((x) => x.symbol)
          .map((x) => ({ x, i: at(x.t, d) }))
          .filter(({ x, i }) => i >= 0 && !isNaN(x.v[i]) && !(d >= x.until))
          .map(({ x, i }) => [Math.abs(scale.Y(x.v[i]) - (e.clientY - r.top)), x.symbol])
          .filter(([away]) => away < 10)
          .sort((a, b) => a[0] - b[0]);
      // Where a pale curve lies on one that stays, the click means the one that can be seen
      return (found.find(([away, symbol]) => away < 4 && fixed.has(symbol)) || found[0])?.[1];
    };
    svg.onclick = (e) => {
      const symbol = nearest(e);
      if (symbol) fix(symbol);
    };
    svg.onpointermove = (e) => {
      svg.style.cursor = nearest(e) ? "pointer" : "";
      const px = Math.min(Math.max(e.clientX - svg.getBoundingClientRect().left, 8), right),
        d = start + ((px - 8) / (right - 8)) * span,
        rows = lines
          .map((x) => ({ x, i: at(x.t, d) }))
          .filter(({ x }) => !x.symbol || !kept().size || kept().has(x.symbol))
          .filter(({ x, i }) => i >= 0 && !isNaN(x.v[i]) && !(d >= x.until))
          .sort((a, b) => b.x.v[b.i] - a.x.v[a.i]);
      for (const k of ["x1", "x2"]) guide.setAttribute(k, px);
      guide.setAttribute("visibility", "visible");
      tip.replaceChildren(
        el("strong", { textContent: nice(Math.floor(d)) }),
        ...rows.map(({ x, i }) =>
          el(
            "div",
            {},
            square(x.colour),
            x.name,
            el("b", {
              textContent: percent ? pct(x.v[i] / 100 - 1) : gain ? signed(x.v[i]) + " EUR" : euro(x.v[i]),
            }),
          ),
        ),
      );
      tip.hidden = false;
      tip.style.left =
        (px + 16 + tip.offsetWidth > W ? Math.max(0, px - 16 - tip.offsetWidth) : px + 16) + "px";
    };
    svg.onpointerleave = () => {
      tip.hidden = true;
      guide.setAttribute("visibility", "hidden");
    };
  }

  // ---- Adding and changing purchases ----
  let selling = null; // while the form is used for a sale: how many shares are owned on a day
  function closeForms() {
    selling = null;
    $("pForm").hidden = $("pNameForm").hidden = true;
    $("pHits").replaceChildren();
    editing = picked = null;
  }
  function openForm(lot, sameAs) {
    closeForms();
    editing = lot?.id || null;
    choose(lot || sameAs || null);
    $("pFormTitle").textContent = lot ? "Change purchase" : "Add a purchase";
    $("pFind").value = "";
    $("pShares").value = lot ? String(lot.shares) : "";
    $("pPrice").value = lot ? String(+lot.price.toFixed(4)) : "";
    $("pDate").value = lot?.date || "";
    $("pCosts").value = lot?.costs ? String(lot.costs) : "";
    $("pDate").max = new Date().toISOString().slice(0, 10);
    labels();
    $("pForm").hidden = false;
    $("pForm").scrollIntoView({ block: "nearest" });
    (picked ? $("pShares") : $("pFind")).focus();
    check();
  }
  // The same form for a sale. sale = the one to change, if any
  function openSale(symbol, sale) {
    const p = current(),
      // The portfolio with another sale instead of this one
      withSale = (one) =>
        real({ ...p, sales: [...p.sales.filter((x) => x.id !== sale?.id), ...(one ? [one] : [])] }),
      without = withSale(),
      lots = without.purchases.filter((x) => x.symbol === symbol),
      others = without.sales.filter((x) => x.symbol === symbol),
      unit = (day) => splitFactor(eventsFor(lots[0]), day);
    openForm(null, lots[0]);
    editing = sale?.id || null;
    // How many shares can be sold on that day without breaking a later sale
    selling = (day) => {
      const upTo = (list, d) =>
          total(
            list.filter((x) => x.date <= d),
            (x) => x.shares,
          ),
        owned = (d) => upTo(lots, d) - upTo(others, d),
        most = Math.min(
          owned(day),
          ...others.filter((x) => x.date > day && !x.cash).map((x) => owned(x.date)),
        );
      return +(most / unit(dayOf(day))).toFixed(6);
    };
    selling.gain = (one) =>
      total(
        match(withSale({ ...one, id: "new", name: lots[0].name, kind: lots[0].kind })).filter(
          (x) => x.sale?.id === "new",
        ),
        (x) =>
          x.shares * x.sale.price -
          x.saleCosts -
          (x.shares * x.lot.price + x.costs) * costLeft(x.lot, dayOf(one.date)),
      );
    $("pFormTitle").textContent = (sale ? "Change sale of " : "Sell ") + lots[0].name;
    $("pFindBox").hidden = true;
    $("pDate").value = sale?.date || $("pDate").max;
    if (sale) {
      $("pShares").value = String(sale.shares);
      $("pPrice").value = String(+sale.price.toFixed(4));
      $("pCosts").value = sale.costs ? String(sale.costs) : "";
    }
    labels();
    check();
  }
  function labels() {
    $("pDateName").textContent = selling ? "Sell date" : "Buy date";
    $("pPriceName").textContent = (selling ? "Sell" : "Buy") + " price per share in EUR";
    $("pSell").textContent = selling && !editing ? "Sell" : "Save";
    $("pAll").hidden = !selling;
  }
  $("pAll").onclick = () => {
    $("pShares").value = String(Math.max(0, selling(readDate($("pDate").value) || $("pDate").max)));
    check();
  };
  function choose(x) {
    picked = x && {
      ...{ symbol: x.symbol, name: x.name, kind: x.kind || "Share", exchange: x.exchange || "" },
      industry: x.industry || "",
    };
    $("pPicked").textContent = picked
      ? [picked.name, picked.kind, picked.symbol, picked.exchange].filter(Boolean).join(" · ")
      : "";
    $("pFindBox").hidden = !!editing;
    $("pHits").replaceChildren();
    check();
  }
  let timer = 0,
    searches = 0;
  $("pFind").oninput = () => {
    clearTimeout(timer);
    const q = $("pFind").value.trim(),
      me = ++searches;
    if (q.length < 2) return $("pHits").replaceChildren();
    timer = setTimeout(async () => {
      let rows;
      try {
        const found = await api("/api/securities?q=" + encodeURIComponent(q));
        rows = found.map((x) =>
          el(
            "button",
            {
              type: "button",
              onclick: () => {
                choose(x);
                $("pFind").value = "";
                $("pShares").focus();
              },
            },
            x.name + " ",
            el("small", { textContent: [x.kind, x.symbol, x.exchange].filter(Boolean).join(" · ") }),
          ),
        );
        if (!rows.length)
          rows = [el("small", { textContent: "Nothing found. Try the ISIN, for example FR0000120321." })];
      } catch (e) {
        rows = [el("small", { textContent: e.message })];
      }
      if (me === searches) $("pHits").replaceChildren(...rows);
    }, 300);
  };
  // Shows the amount and compares the price with that day's closing price
  let checks = 0;
  async function check() {
    const me = ++checks,
      shares = readNumber($("pShares").value),
      price = readNumber($("pPrice").value),
      costs = readNumber($("pCosts").value) || 0,
      day = $("pDate").value;
    let sum = shares > 0 && price > 0 ? `Buy value: ${euro(shares * price + costs)}. ` : "";
    if (selling && readDate(day)) {
      const most = Math.max(0, selling(day));
      sum = `You can sell up to ${amount(most)} on ${nice(dayOf(day))}. `;
      if (shares > 0 && price > 0 && shares <= most + 1e-6) {
        const gain = selling.gain({ symbol: picked.symbol, date: day, shares, price, costs });
        sum += `You get ${euro(shares * price - costs)}. Gain: ${signed(gain)} EUR, with the oldest shares sold first. `;
      }
    }
    $("pCheck").textContent = sum;
    $("pUse").hidden = true;
    if (!picked || !readDate(day)) return;
    const { symbol } = picked;
    await load(symbol);
    if (data[symbol] && data[symbol].currency !== "EUR") await loadRate(data[symbol].currency);
    if (me !== checks || !data[symbol]) return;
    const x = series(symbol, false, true),
      i = x ? at(x.T, dayOf(day)) : -1;
    if (i < 0) return ($("pCheck").textContent = sum + "Yahoo has no price for that day.");
    // The price of that day, before any later split or spin-off
    const events = eventsFor(picked),
      later = splitFactor(events, dayOf(day)),
      close = x.V[i] * later * spinFactor(events, dayOf(day)),
      far = price > 0 && Math.abs(price / close - 1) > 0.15;
    $("pCheck").textContent =
      sum +
      `Closing price on ${nice(x.T[i])}: ${euro(close)}.` +
      (far ? ` Your price is ${pct(price / close - 1)} away from it. Is it per share and in euros?` : "") +
      (Math.abs(later - 1) > 1e-9
        ? " Later free shares or splits are added by themselves: enter the number and the price of that day."
        : "");
    $("pUse").hidden = price > 0;
    $("pUse").onclick = () => {
      $("pPrice").value = fmt(close).replace(/,/g, "");
      check();
    };
  }
  for (const id of ["pShares", "pPrice", "pCosts", "pDate"]) $(id).oninput = check;
  $("pForm").onsubmit = attempt(async () => {
    const shares = readNumber($("pShares").value),
      price = readNumber($("pPrice").value),
      costs = $("pCosts").value.trim() ? readNumber($("pCosts").value) : 0,
      date = readDate($("pDate").value);
    if (!picked) throw Error("Choose a company or an ETF from the list first.");
    if (!(shares > 0)) throw Error("Enter the number of shares.");
    if (!(price > 0)) throw Error(`Enter the ${selling ? "sell" : "buy"} price per share in euros.`);
    if (!date) throw Error(`Enter the ${selling ? "sell" : "buy"} date.`);
    if (!(costs >= 0)) throw Error("The costs aren't a number.");
    const sale = !!selling;
    if (sale && shares > selling(date) + 1e-6)
      throw Error(`You can sell at most ${amount(Math.max(0, selling(date)))} shares on that day.`);
    const id = editing || newId(),
      one = { ...picked, id, shares, price, date, costs };
    if (!sale && current().purchases.find((x) => x.id === id)?.fixed) one.fixed = true;
    await change((all) => {
      const list = all.find((x) => x.id === P.id)[sale ? "sales" : "purchases"],
        i = list.findIndex((x) => x.id === id);
      if (i < 0) list.push(one);
      else list[i] = one;
    });
    closeForms();
    say(`Saved: ${amount(shares)} × ${one.name}${sale ? " sold" : ""}.`);
    show();
  });
  $("pCancel").onclick = closeForms;

  // ---- Portfolios ----
  let naming = null; // id of the portfolio to rename, or null for a new one
  function openName(portfolio) {
    closeForms();
    naming = portfolio?.id || null;
    $("pName").value = portfolio?.name || "";
    $("pNameGo").textContent = portfolio ? "Rename" : "Create";
    $("pNameForm").hidden = false;
    $("pName").focus();
  }
  $("pNew").onclick = () => openName();
  $("pRename").onclick = () => openName(current());
  $("pNameCancel").onclick = closeForms;
  $("pNameForm").onsubmit = attempt(async () => {
    const name = $("pName").value.trim();
    if (!name) throw Error("Enter a name.");
    const id = naming || newId();
    await change((all) => {
      if (naming) all.find((x) => x.id === naming).name = name;
      else all.push({ id, name, purchases: [], sales: [] });
    });
    P.id = id;
    closeForms();
    show();
  });
  $("pDelete").onclick = attempt(async () => {
    const p = current(),
      n = p.purchases.length;
    if (!confirm(`Delete the portfolio "${p.name}" with ${n} ${n === 1 ? "purchase" : "purchases"}?`)) return;
    await change((all) =>
      all.splice(
        all.findIndex((x) => x.id === p.id),
        1,
      ),
    );
    closeForms();
    show();
  });
  $("pAdd").onclick = () => openForm();
  $("pCollapse").onclick = () => {
    open.clear();
    paintTable();
  };

  // ---- Refresh: read the file again, ask Yahoo again and check every entry of all portfolios ----
  $("pRefresh").onclick = attempt(async () => {
    const button = $("pRefresh");
    button.disabled = true;
    button.textContent = "Refreshing…";
    try {
      closeForms();
      await api("/api/refresh");
      for (const key in data) delete data[key];
      for (const key in errs) delete errs[key];
      spins.clear();
      loadedAt = Date.now();
      await show();
      if (!store) return;
      if (portfolios().length > 1) $("msg").textContent = "Checking the other portfolios…";
      await loadShares(portfolios());
      $("msg").textContent = "";
      say("Checking for spin-offs…");
      await checkSpins(portfolios());
      say(checked());
    } finally {
      button.disabled = false;
      button.textContent = "Refresh";
    }
  });
  // ---- Looking for spin-offs that nobody has mentioned ----
  // spins: symbol → { at, items, failed }. Most of it comes from Portfolio.py
  const spins = new Map();
  let doneItems = new Set(), // the keys of those marked as checked
    showDone = false,
    spinRun = 0,
    mySpins = [], // added on this computer, as Portfolio.py keeps them
    justAdded = [],
    spinTime = "";
  // Each share with the time it was owned
  function ownedTimes(list) {
    const found = new Map();
    for (const p of list)
      for (const x of match(real(p))) {
        if (x.lot.kind !== "Share") continue;
        const one = found.get(x.lot.symbol) || { ...x.lot, since: Infinity, until: 0, trades: new Map() };
        one.since = Math.min(one.since, dayOf(x.lot.date));
        one.until = Math.max(one.until, x.sale ? dayOf(x.sale.date) : Infinity);
        if (!x.lot.given && !x.lot.counted) one.trades.set("b" + x.lot.id, [x.lot, "paid"]);
        if (x.sale && !x.sale.cash && !x.sale.counted) one.trades.set("s" + x.sale.id, [x.sale, "got"]);
        found.set(x.lot.symbol, one);
      }
    return [...found.values()];
  }
  async function checkSpins(list = shownPortfolios()) {
    const me = ++spinRun,
      owned = ownedTimes(list),
      waiting = owned.filter((x) => spins.get(x.symbol)?.at !== loadedAt);
    let left = waiting.length;
    paintSpins(left);
    const worker = async () => {
      while (waiting.length && me === spinRun) {
        const x = waiting.shift();
        spins.set(x.symbol, await checkOne(x));
        paintSpins(--left);
      }
    };
    await Promise.all([worker(), worker(), worker()]);
    if (me !== spinRun) return;
    if (justAdded.length) {
      // Calculate everything again with the new shares
      const words = justAdded.splice(0);
      await show();
      say(words.join(" "));
      return;
    }
    spinTime = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" });
    paintSpins(0);
    if (scene && S.view === "port" && scene.owned.some((h) => openItems(h.symbol, "check").length))
      paintTable();
  }
  async function checkOne(x) {
    const { symbol, name, since, until } = x,
      profile = data["profile " + symbol],
      // American shares are compared with their German listing, all others with the American one
      other = (ending(symbol) && profile?.american) || listings(symbol).find((s) => s !== symbol) || "",
      args = { symbol, name, other, since: isoDay(since) };
    let answer;
    try {
      answer = await api("/api/spin_offs?" + new URLSearchParams(args));
      doneItems = new Set(answer.checked);
    } catch {
      answer = { found: [], failed: ["all online checks"] };
    }
    for (const one of answer.ready || [])
      if (!knownSpins(x).some((s) => s.child.symbol === one.child.symbol) && dayOf(one.date) <= until)
        await addSpin(x, { ...one, auto: true }).catch(() => {}); // then it stays among the findings
    const known = knownSpins(x),
      events = eventsFor(x),
      childNames = known.map((s) => plainText(tools.shortName(s.child.symbol, s.child.name))),
      // Jumps in the price that are explained by a split, free shares or a spin-off from the list
      explained = (from, to, factor) =>
        events.some((e) => {
          const f = e.factor || e.ratio;
          return e.day >= from && e.day <= to && [f, 1 / f].some((y) => Math.abs(y / factor - 1) < 0.05);
        });
    const items = answer.found
      .filter((i) => {
        const day = dayOf(i.date);
        if (i.kind === "listings")
          return day > since - 15 && day < until + 15 && !explained(day - 50, day + 50, i.factor);
        if (i.kind === "memory") return !explained(dayOf(i.from) - 3, day + 3, i.factor);
        if (day > until + 30) return false;
        if (childNames.some((c) => plainText(i.title).includes(c))) return false;
        // News about a spin-off in the list, from its announcement until shortly afterwards
        return i.kind !== "news" || !known.some((s) => day > s.day - 550 && day < s.day + 90);
      })
      .map((i) => ({ ...i, level: i.kind === "news" && !i.strong ? "hint" : "check" }));
    return { at: loadedAt, name, items: [...priceItems(x, events), ...items], failed: answer.failed };
  }
  async function postSpins(body) {
    const r = await fetch("/api/spin_offs_own", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify(body),
      }),
      answer = await r.json();
    if (!r.ok) throw Error(answer.error || "Not saved.");
    setOwnSpins((mySpins = answer.spins));
  }
  // Adds a spin-off, so that the new shares appear like Veralto. x = the old company from ownedTimes,
  // one = { date, new, old, child, factor if known }
  async function addSpin(x, one) {
    const day = dayOf(one.date);
    await load(one.child.symbol);
    if (data[one.child.symbol] && data[one.child.symbol].currency !== "EUR")
      await loadRate(data[one.child.symbol].currency);
    const child = history(one.child.symbol),
      past = history(x.symbol);
    if (!child || !past) throw Error(`Yahoo has no prices for ${one.child.name}.`);
    if (data[one.child.symbol].days[0] > day + 45)
      throw Error(
        `${one.child.name} has only been traded since ${nice(data[one.child.symbol].days[0])}. Check the date.`,
      );
    const after = past.price(day) * splitFactor(eventsFor(x), day),
      value = child.price(day) * splitFactor(eventsFor({ ...one.child, kind: "Share" }), day),
      factor = one.factor || 1 + ((one.new / one.old) * value) / after;
    // Did Yahoo lower the old prices at this exchange? The prices that were really paid tell it
    const before = [...x.trades.values()].filter(([t]) => dayOf(t.date) < day),
      away = (f) =>
        total(before, ([t]) => {
          const d = dayOf(t.date),
            events = eventsFor(x);
          return Math.abs(
            Math.log(t.raw.price / (past.price(d) * splitFactor(events, d) * spinFactor(events, d) * f)),
          );
        }),
      noted = eventsFor(x).some((e) => e.type === "unknown" && Math.abs(e.day - day) <= 4),
      quiet = !noted && before.length && away(1) < away(factor) ? [x.symbol] : [];
    await postSpins({ add: { ...one, name: x.name, factor: +factor.toFixed(4), quiet } });
    justAdded.push(
      `Added: shares of ${one.child.name} from the spin-off of ${x.name} (${nice(day)}, ${amount(one.new)} for every ${amount(one.old)}).`,
    );
  }
  const isoDay = (day) => new Date(day * DAY).toISOString().slice(0, 10);
  // Prices you really paid or got don't change. If Yahoo's price of that day is far from them, its old prices
  // were lowered later, as after a spin-off
  function priceItems({ symbol, trades }, events) {
    const past = history(symbol);
    if (!past) return [];
    return [...trades.values()].flatMap(([{ raw, date }, word]) => {
      const day = dayOf(date),
        close = past.price(day) * splitFactor(events, day) * spinFactor(events, day),
        factor = raw.price / close;
      if (day < data[symbol].days[0] || Math.abs(Math.log(factor)) < 0.07) return [];
      return [
        {
          kind: "paid",
          key: `paid|${symbol}|${date}|${raw.price}`,
          level: "check",
          date,
          factor,
          word,
          price: raw.price,
          close,
        },
      ];
    });
  }
  function itemWords(i) {
    const percent = fmt(Math.abs(i.factor - 1) * 100, 0) + "%";
    switch (i.kind) {
      case "listings":
        return `Around ${new Date(i.date).toLocaleDateString("en-GB", { month: "long", year: "numeric" })}, the prices at two exchanges (compared with ${i.other}) moved apart by ${percent} for good. That happens after a spin-off.`;
      case "memory":
        return `Yahoo lowered its older prices by ${percent} between ${nice(dayOf(i.from))} and ${nice(dayOf(i.date))} without giving a reason. That happens after a spin-off.`;
      case "paid":
        return `${nice(dayOf(i.date))}: you ${i.word} ${fmt(i.price)} EUR per share, but Yahoo says ${fmt(i.close)} EUR for that day, so your price was ${percent} ${i.factor > 1 ? "higher" : "lower"}. Either the price or date was entered wrongly, or Yahoo changed its old prices after a spin-off.`;
      case "filing":
        return "is registering as a separate company that comes from this one (US stock market authority).";
    }
    return "";
  }
  const openItems = (symbol, level) =>
    (spins.get(symbol)?.items || []).filter((i) => !doneItems.has(i.key) && (!level || i.level === level));
  // A label in the table for companies that need a look
  function spinTag(h) {
    const list = openItems(h.symbol, "check");
    if (!list.length) return "";
    return explain(tagOf("ask", "possible spin-off"), h.name, [
      ...list.slice(0, 4).map((i) => (i.title ? `${nice(dayOf(i.date))}: ${i.title}` : itemWords(i))),
      "More under “Spin-off check” at the bottom of the page.",
    ]);
  }
  function paintSpins(left = 0) {
    const names = ownedTimes(shownPortfolios()).filter((x) => spins.has(x.symbol)),
      withItems = names.filter((x) => spins.get(x.symbol).items.length),
      need = names.filter((x) => openItems(x.symbol, "check").length),
      short = (x) => tools.shortName(x.symbol, x.name),
      failed = [...new Set(names.flatMap((x) => spins.get(x.symbol).failed))],
      someDone = withItems.some((x) => spins.get(x.symbol).items.some((i) => doneItems.has(i.key)));
    const top = $("pSpinTop");
    top.hidden = !need.length;
    top.replaceChildren(
      `Possible spin-off, please check: ${need.map(short).join(", ")}. `,
      el("button", {
        textContent: "Show",
        onclick: () => $("pSpinBox").scrollIntoView({ behavior: "smooth", block: "start" }),
      }),
    );
    $("pSpinBox").hidden = !names.length && !left;
    $("pSpinState").textContent = left
      ? `Checking… ${counted(left, "company").replace("companys", "companies")} left.`
      : `Last check at ${spinTime}: ${counted(names.length, "company").replace("companys", "companies")}. ` +
        (need.length
          ? `${need.length} ${need.length === 1 ? "needs" : "need"} a look.`
          : "Nothing that needs a look.") +
        (failed.length ? ` Not available: ${failed.join(", ")}.` : "");
    const line = (i) => {
      const text = itemWords(i);
      return el(
        "li",
        { className: doneItems.has(i.key) ? "done" : "" },
        ...(i.level === "check" ? [tagOf("ask", "please check")] : [tagOf("dim", "just news")]),
        el(
          "span",
          {},
          ...(i.url
            ? [
                `${nice(dayOf(i.date))}: `,
                el("a", { href: i.url, target: "_blank", rel: "noopener noreferrer", textContent: i.title }),
                i.source ? ` (${i.source})` : " ",
              ]
            : []),
          text,
        ),
      );
    };
    const rows = withItems
      .map((x) => ({ x, list: spins.get(x.symbol).items.filter((i) => showDone || !doneItems.has(i.key)) }))
      .filter(({ list }) => list.length)
      .sort((a, b) => openItems(b.x.symbol, "check").length - openItems(a.x.symbol, "check").length);
    $("pSpinList").replaceChildren(
      ...rows.map(({ x, list }) => {
        const sorted = [...list].sort((a, b) =>
            a.level > b.level ? 1 : a.level < b.level ? -1 : a.date < b.date ? 1 : -1,
          ),
          open = list.filter((i) => !doneItems.has(i.key));
        const button = el("button", {
          textContent: "Mark as checked",
          onclick: attempt(async () => {
            const r = await fetch("/api/spin_offs_checked", {
              method: "POST",
              headers: { "Content-Type": "application/json" },
              body: JSON.stringify({ keys: open.map((i) => i.key) }),
            });
            const answer = await r.json();
            if (!r.ok) throw Error(answer.error || "Not saved.");
            doneItems = new Set(answer.checked);
            paintSpins();
            paintTable();
          }),
        });
        const add = el("button", {
          textContent: "Add the new shares",
          onclick: () => {
            $("sOld").value = x.symbol;
            $("pSpinForm").open = true;
            $("pSpinForm").scrollIntoView({ behavior: "smooth", block: "center" });
            $("sFind").focus({ preventScroll: true });
          },
        });
        return el(
          "div",
          { className: "pSpin" },
          el(
            "div",
            { className: "row pHead" },
            el("b", { textContent: x.name }),
            ...(open.length ? [el("span", { className: "row pTools" }, add, button)] : []),
          ),
          el("ul", {}, ...sorted.slice(0, 8).map(line)),
        );
      }),
    );
    paintMySpins(ownedTimes(shownPortfolios()));
    $("pSpinDone").hidden = !someDone;
    $("pSpinDone").textContent = showDone ? "Hide those marked as checked" : "Show those marked as checked";
    $("pSpinDone").onclick = () => {
      showDone = !showDone;
      paintSpins();
    };
  }
  // The spin-offs that were added, and the form for another one
  let newCompany = null;
  function paintMySpins(owned) {
    const mine = mySpins.filter((s) => owned.some((x) => x.name === s.name));
    $("pSpinMine").replaceChildren(
      ...(mine.length ? [el("b", { textContent: "Added spin-offs" })] : []),
      ...mine.map((s) =>
        el(
          "p",
          {},
          `${nice(dayOf(s.date))}: ${s.child.name} from ${s.name}, ${amount(s.new)} for every ${amount(s.old)} ` +
            `(${s.auto ? "added automatically" : "added by you"}) `,
          el("button", {
            textContent: "Remove",
            onclick: attempt(async () => {
              if (!confirm(`Remove the shares of ${s.child.name} that came from ${s.name}?`)) return;
              await postSpins({ remove: { name: s.name, symbol: s.child.symbol } });
              for (const x of owned) if (x.name === s.name) spins.delete(x.symbol);
              show();
            }),
          }),
        ),
      ),
    );
    const now = $("sOld").value;
    $("sOld").replaceChildren(
      ...owned
        .filter((x) => !x.given)
        .sort((a, b) => a.name.localeCompare(b.name))
        .map((x) => el("option", { value: x.symbol, textContent: x.name })),
    );
    if (now) $("sOld").value = now;
  }
  let spinTimer = 0;
  $("sFind").oninput = () => {
    clearTimeout(spinTimer);
    newCompany = null;
    const q = $("sFind").value.trim();
    if (q.length < 2) return $("sHits").replaceChildren();
    spinTimer = setTimeout(
      attempt(async () => {
        const found = (await api("/api/securities?q=" + encodeURIComponent(q))).filter(
          (x) => x.kind === "Share",
        );
        if ($("sFind").value.trim() !== q) return;
        $("sHits").replaceChildren(
          ...found.map((x) =>
            el(
              "button",
              {
                type: "button",
                onclick: () => {
                  newCompany = x;
                  $("sFind").value = `${x.name} (${x.symbol})`;
                  $("sHits").replaceChildren();
                },
              },
              x.name + " ",
              el("small", { textContent: [x.symbol, x.exchange].filter(Boolean).join(" · ") }),
            ),
          ),
          ...(found.length
            ? []
            : [el("small", { textContent: "Nothing found. Try the symbol or the ISIN." })]),
        );
      }),
      300,
    );
  };
  $("sAdd").onclick = async () => {
    const note = (text) => ($("sNote").textContent = text),
      x = ownedTimes(shownPortfolios()).find((x) => x.symbol === $("sOld").value),
      count = ["sNew", "sPer"].map((id) => readNumber($(id).value)),
      date = $("sDate").value;
    if (!x) return note("Choose the company you owned.");
    if (!newCompany) return note("Search for the new company and click it in the list.");
    if (newCompany.symbol === x.symbol) return note("That is the same company.");
    if (!count.every((n) => n > 0)) return note("How many new shares were there for how many old ones?");
    if (!readDate(date)) return note("Enter the date of the spin-off.");
    if (dayOf(date) <= x.since || dayOf(date) > x.until) return note(`You didn't own ${x.name} on that day.`);
    $("sAdd").disabled = true;
    note("Adding…");
    try {
      const child = { symbol: newCompany.symbol, name: newCompany.name, exchange: newCompany.exchange };
      await addSpin(x, { date, new: count[0], old: count[1], child });
      const words = justAdded.splice(0).join(" ");
      spins.delete(x.symbol);
      newCompany = null;
      for (const id of ["sFind", "sDate"]) $(id).value = "";
      await show();
      note(words);
    } catch (e) {
      note(e.message);
    } finally {
      $("sAdd").disabled = false;
    }
  };
  function spinSummary(symbols) {
    const need = symbols.filter((s) => openItems(s, "check").length);
    return need.length
      ? ` Possible spin-offs, please check: ${need.map((s) => tools.shortName(s, spins.get(s).name)).join(", ")}.`
      : " The search for unknown spin-offs found nothing that needs a look.";
  }

  // In words, what was found in all portfolios
  function checked() {
    const all = portfolios().map(real),
      entries = all.flatMap((p) => [...p.purchases, ...p.sales]).filter((x) => !x.given && !x.cash),
      symbols = [...new Set(entries.map((x) => x.symbol))],
      failed = symbols.filter((s) => !data[s]),
      found = new Map(); // one line for each company and kind
    for (const x of all.flatMap((p) => p.notes)) {
      const name = tools.shortName(x.symbol, x.name),
        what =
          x.type === "spin"
            ? `${name}: spin-off of ${tools.shortName(x.child.symbol, x.child.name)}`
            : x.type === "unknown"
              ? `${name}: probably a spin-off that Opulesco doesn't know, please check`
              : x.num > x.den && x.num / x.den < 1.5
                ? `${name}: free shares`
                : `${name}: share split`;
      found.set(what, new Set([...(found.get(what) || []), x.day]));
    }
    const time = new Date().toLocaleTimeString("en-GB", { hour: "2-digit", minute: "2-digit" }),
      results = [...found].map(
        ([what, days]) =>
          `${what} (${[...days]
            .sort((a, b) => a - b)
            .map(nice)
            .join(" and ")})`,
      );
    return (
      `Refreshed at ${time}. Your saved file was read again, and ${counted(entries.length, "entry").replace("entrys", "entries")} ` +
      `for ${symbols.length} companies and ETFs were checked for share splits, free shares and spin-offs. ` +
      (results.length ? `Found: ${results.join("; ")}.` : "None were found.") +
      spinSummary(symbols) +
      (failed.length ? ` Yahoo gave no prices for ${failed.join(", ")}, so they couldn't be checked.` : "")
    );
  }

  // ---- Files ----
  $("pImport").onclick = () => $("pFile").click();
  $("pFile").onchange = attempt(async () => {
    const file = $("pFile").files[0];
    if (!file) return;
    if (file.size > 2e6) throw Error("This file is too large.");
    const bytes = await file.arrayBuffer();
    $("pFile").value = "";
    let text;
    try {
      text = new TextDecoder("utf-8", { fatal: true }).decode(bytes);
    } catch {
      text = new TextDecoder("windows-1252").decode(bytes); // files from older bank programs
    }
    const rows = readTable(text);
    if (!rows)
      throw Error(
        "This file has no readable columns. It needs a line with column names: Name, ISIN or Symbol, then Shares, Buy price and Date.",
      );
    say("Looking up the companies…");
    const target = current(),
      done = [],
      left = [],
      known = new Set([
        ...(target?.purchases || []).map((x) => sameKey(x)),
        ...(target?.sales || []).map((x) => sameKey(x, true)),
      ]);
    for (const x of rows) {
      const label = x.name || x.isin || x.symbol;
      if (!label || !(x.shares > 0)) continue; // empty lines and sums at the end
      if (!(x.price > 0) || !x.date) {
        left.push(`${label} (${x.date ? "no price" : "no date"})`);
        continue;
      }
      const found = await lookUp(x);
      if (!found) {
        left.push(`${label} (not found)`);
        continue;
      }
      const one = {
        ...found,
        id: newId(),
        shares: x.shares,
        price: x.price,
        date: x.date,
        costs: Math.max(0, x.costs),
      };
      if (known.has(sameKey(one, x.sale))) left.push(`${label} (already there)`);
      else {
        known.add(sameKey(one, x.sale));
        done.push([x.sale ? "sales" : "purchases", one]);
      }
    }
    if (done.length)
      await change((all) => {
        const fill = (p) => done.forEach(([kind, one]) => p[kind].push(one));
        if (target) return fill(all.find((x) => x.id === target.id));
        let name = file.name.replace(/\.\w+$/, "").replace(/_/g, " ") || "Imported";
        while (all.some((x) => x.name.toLowerCase() === name.toLowerCase())) name += " 2";
        P.id = newId();
        all.push({ id: P.id, name, purchases: [], sales: [] });
        fill(all.at(-1));
      });
    say(
      counted(done.filter(([kind]) => kind === "purchases").length, "purchase") +
        (done.some(([kind]) => kind === "sales")
          ? " and " + counted(done.filter(([kind]) => kind === "sales").length, "sale")
          : "") +
        " imported." +
        (left.length ? ` Left out: ${left.join(", ")}.` : ""),
      !!left.length && !done.length,
    );
    show();
  });
  const counted = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;
  const sameKey = (x, sale = false) =>
    [sale, x.symbol, x.date, +x.shares.toFixed(6), +x.price.toFixed(4)].join(" ");
  async function lookUp({ symbol, isin, name }) {
    for (const q of [symbol, isin, symbol || isin ? "" : name].filter(Boolean)) {
      const found = await api("/api/securities?q=" + encodeURIComponent(q)),
        x = q === symbol ? found.find((f) => f.symbol.toUpperCase() === symbol.toUpperCase()) : found[0];
      if (x)
        return { symbol: x.symbol, name: x.name, kind: x.kind, exchange: x.exchange, industry: x.industry };
    }
    return null;
  }
  $("pExport").onclick = () => {
    const number = (x) => String(+x.toFixed(6)).replace(".", ","),
      quote = (x) => '"' + String(x).replace(/"/g, '""') + '"';
    const text = [
      "Type;Name;Symbol;Shares;Price in EUR;Date;Costs",
      ...[...purchases().map((x) => ["Buy", x]), ...sales().map((x) => ["Sell", x])].map(([type, x]) =>
        [type, quote(x.name), x.symbol, number(x.shares), number(x.price), x.date, number(x.costs)].join(";"),
      ),
    ].join("\r\n");
    const link = el("a", {
      href: URL.createObjectURL(new Blob(["\ufeff" + text], { type: "text/csv" })),
      download: $("t").textContent.replace(/[^\p{L}\p{N} _-]/gu, "") + ".csv",
    });
    link.click();
    setTimeout(() => URL.revokeObjectURL(link.href), 1000);
  };
  $("pCompare").onclick = () => tools.compare(ownShares());

  // ---- DEBUG START: to remove it, delete everything down to DEBUG END, and the same in GUI.html ----
  // Calculates every entry again from Yahoo's raw figures, in words, and compares the sums with the view
  function debugReport() {
    const num = (n, least = 2) =>
        n.toLocaleString("en-GB", { minimumFractionDigits: least, maximumFractionDigits: 6 }),
      lines = [],
      sums = { value: 0, paid: 0, taken: 0, dividends: 0, lastYear: 0 },
      say = (depth, text) => lines.push("  ".repeat(depth) + text);
    say(0, `Opulesco, calculation of "${$("t").textContent}", made on ${new Date().toLocaleString("en-GB")}`);
    say(
      0,
      "Each group of shares below was bought together. If shares were sold, the oldest ones count as sold first.",
    );
    for (const h of scene.all) {
      say(0, "");
      say(0, `=== ${h.name} (${[h.kind, h.symbol, h.exchange].filter(Boolean).join(", ")}) ===`);
      const raw = data[h.symbol];
      if (h.problem) {
        say(1, `Not calculated: ${h.problem}`);
        continue;
      }
      const c = raw.currency,
        rates = data["rate " + c],
        // one euro in the currency of the share on a day
        rate = (day) => (c === "EUR" ? 1 : rates.close[Math.max(0, at(rates.days, day))]),
        toEuro = (n, day) => (c === "EUR" ? "" : ` = ${num(n)} ${c}, divided by ${num(rate(day), 4)}`),
        last = raw.close.length - 1,
        own = { value: 0, paid: 0, taken: 0, dividends: 0, lastYear: 0 };
      say(1, `Latest price: ${num(raw.close[last])} ${c} on ${nice(raw.days[last])}`);
      if (c !== "EUR") say(1, `Exchange rate on that day: 1 EUR = ${num(rate(raw.days[last]), 4)} ${c}`);
      const changed = difference(h);
      if (changed) {
        say(1, "");
        for (const text of changed.texts.flatMap((x) => x.lines || x)) say(1, text);
      }
      h.lots.forEach((lot, i) => {
        say(1, "");
        say(
          1,
          lot.given
            ? `Entry ${i + 1}: ${amount(lot.raw.shares)} shares received on ${nice(dayOf(lot.date))} from the spin-off of ${lot.given.name}`
            : `Entry ${i + 1}: ${amount(lot.raw.shares)} shares bought on ${nice(dayOf(lot.date))}` +
                (lot.unit !== 1
                  ? `, counted below as ${num(lot.shares, 0)} of today's shares at ${num(lot.price)} EUR`
                  : ""),
        );
        for (const p of h.parts.filter((x) => x.lot === lot)) {
          const n = num(p.shares, 0),
            full = p.shares * lot.price + p.costs,
            paid = full * costLeft(lot, p.until);
          say(2, p.sale ? `${n} of them sold on ${nice(p.until)}:` : `${n} still owned:`);
          say(3, `Paid:      ${n} x ${num(lot.price)} EUR + ${num(p.costs)} EUR costs = ${euro(full)}`);
          if (full - paid > 0.005)
            say(
              3,
              `           ${euro(full - paid)} of it moved to the shares from the spin-off, ${euro(paid)} left`,
            );
          if (p.sale) {
            const got = p.shares * p.sale.price - p.saleCosts;
            say(
              3,
              `Got:       ${n} x ${num(p.sale.price)} EUR - ${num(p.saleCosts)} EUR costs = ${euro(got)}`,
            );
            say(3, `Gain:      ${fmt(got)} - ${fmt(paid)} = ${signed(got - paid)} EUR`);
            own.taken += got - paid;
          } else {
            const local = p.shares * raw.close[last],
              value = local / rate(raw.days[last]);
            say(
              3,
              `Value:     ${n} x ${num(raw.close[last])} ${c}${toEuro(local, raw.days[last])} = ${euro(value)}`,
            );
            say(3, `Gain:      ${fmt(value)} - ${fmt(paid)} = ${signed(value - paid)} EUR`);
            own.value += value;
            own.paid += paid;
          }
          // The buyer gets a dividend if the shares were bought before that day and not sold before it
          const got = dividendsOf(h.symbol, h.events).filter(({ day }) => p.day < day && day <= p.until);
          let sum = 0;
          say(3, got.length ? "Dividends:" : "Dividends: none while you owned them");
          for (const { day, each, currency, rate, unit } of got) {
            const then = p.shares / unit, // the number of shares on that day
              local = then * each,
              money = local / rate,
              recent = day > raw.days[last] - 365;
            sum += money;
            if (recent) own.lastYear += money;
            say(
              4,
              `${nice(day)}: ${num(then, 0)} x ${num(each)} ${currency}` +
                (currency === "EUR" ? "" : ` = ${num(local)} ${currency}, divided by ${num(rate, 4)}`) +
                ` = ${euro(money)}${recent ? "  (last 12 months)" : ""}`,
            );
          }
          if (got.length) say(4, `Sum: ${euro(sum)}`);
          own.dividends += sum;
        }
      });
      say(1, "");
      say(
        1,
        `${h.name} together: value ${fmt(own.value)}, paid ${fmt(own.paid)}, gain ${signed(own.value - own.paid)}, ` +
          `gain from sales ${signed(own.taken)}, dividends ${fmt(own.dividends)}, of these in the last 12 months ${fmt(own.lastYear)} EUR`,
      );
      for (const key in sums) sums[key] += own[key];
    }
    const x = scene.total;
    if (x) {
      say(0, "");
      say(0, "=== All together before tax, compared with the view ===");
      const row = (name, mine, shown) =>
        say(
          1,
          `${(name + ":").padEnd(26)}${fmt(mine).padStart(12)} EUR   in the view before tax: ${fmt(shown).padStart(12)} EUR   ${Math.abs(mine - shown) < 0.02 ? "same" : "DIFFERENT"}`,
        );
      if (P.div)
        say(
          1,
          '"Include dividends" is ticked, so value and gains at the top also contain dividends. Untick it to compare.',
        );
      row("Value", sums.value, x.value);
      row("Paid in", sums.paid, x.paid);
      row("Gain", sums.value - sums.paid, x.gain);
      row("Gain from sales", sums.taken, x.taken);
      row("Dividends so far", sums.dividends, x.dividends);
      row("Dividends last 12 months", sums.lastYear, x.lastYear);
    }
    return lines.join("\n");
  }
  $("pDebug").onclick = () => {
    const box = $("pDebugBox");
    box.hidden = !box.hidden;
    if (box.hidden) return;
    $("pDebugText").textContent = scene
      ? debugReport()
      : "This portfolio is empty, or its prices are still loading.";
    $("pDebugCopy").textContent = "Copy";
    box.scrollIntoView({ block: "start" });
  };
  $("pDebugCopy").onclick = async () => {
    try {
      await navigator.clipboard.writeText($("pDebugText").textContent);
      $("pDebugCopy").textContent = "Copied";
    } catch {
      getSelection().selectAllChildren($("pDebugText")); // then Ctrl+C works
      $("pDebugCopy").textContent = "Selected, now press Ctrl+C";
    }
  };
  // ---- DEBUG END ----

  // ---- Settings of the curves ----
  const set = (key, value) => {
    P[key] = value;
    show();
  };
  $("pRange").replaceChildren(
    ...RANGES.map(([name]) => {
      const b = el("button", { textContent: name, onclick: () => set("range", name) });
      b.dataset.r = name;
      return b;
    }),
  );
  for (const b of $("pMode").children) {
    b.onclick = () => set("mode", b.dataset.m);
    explain(b, b.textContent, [HELP[b.dataset.m + "Curve"]]);
  }
  for (const b of $("pEach").children) b.onclick = () => set("each", b.dataset.m);
  $("pIndex").replaceChildren(
    el("option", { value: "", textContent: "no index" }),
    ...[...new Set(Object.values(INDEXES).map((x) => x.group))].map((label) =>
      el(
        "optgroup",
        { label },
        ...Object.entries(INDEXES)
          .filter(([, x]) => x.group === label)
          .map(([value, x]) => el("option", { value, textContent: x.name })),
      ),
    ),
  );
  $("pIndex").onchange = () => set("index", $("pIndex").value);
  $("pDiv").onchange = () => set("div", $("pDiv").checked);

  // ---- Tax ----
  const TAX_CHOICES = {
    pTax: "country",
    pChurch: "church",
    pAllowance: "allowance",
    pBand: "band",
    pRate: "rate",
  };
  function paintTaxChoice() {
    for (const id in TAX_CHOICES) $(id).value = String(P.tax[TAX_CHOICES[id]]);
    for (const x of $("pTaxMore").children) x.hidden = x.dataset.country !== P.tax.country;
    $("pTaxNote").textContent = describeTaxes({ ...P.tax, church: +P.tax.church, rate: +P.tax.rate || 0 });
  }
  for (const id in TAX_CHOICES)
    $(id).onchange = () => {
      let value = $(id).value;
      if (id === "pRate") value = Math.min(100, Math.max(0, readNumber(value) || 0));
      P.tax = { ...P.tax, [TAX_CHOICES[id]]: value };
      show();
    };
  new ResizeObserver(() => {
    if (S.view === "port")
      for (const id of ["pWhole", "pCompanies"]) if ($(id).view && scene) plot($(id), $(id).view);
  }).observe($("pWhole"));

  return { show };
}

// ========== Free shares, splits and spin-offs ==============================================================
// Free shares, share splits and spin-offs: what happened to shares after they were bought.
//
// realEntries(portfolio, history) takes the purchases and sales as they were entered and returns
//   { purchases, sales, notes }
// with everything counted in today's shares, as Yahoo counts its prices:
//   - a purchase of 15 shares before a free share for every 10 becomes 16.5 shares at a lower price each
//   - fractions of a share are paid out in money, as a bank does (a sale with "cash")
//   - shares from a spin-off become a purchase of their own (with "given"). They take over part of the cost.
// notes tells what happened, for the explanations on the page. Nothing of this is saved in the file.
//
// history(symbol) returns { splits: [[day, new, old], ...], homeSplits, price: (day) => euros } or null.
// homeSplits are those at the company's home exchange. German exchanges don't show spin-offs, so they are
// looked up there.
// Splits and free shares come from Yahoo. For a spin-off, Yahoo only shows that the price was changed, by an
// odd ratio such as 1128:1000, but not which company came out of it. That is what this list is for.
//
// parent   how the company's name begins        day     first day without the part that was split off
// ratio    new shares for each old share        factor  how much higher the old price was
// share    part of the cost that moves to the new shares, if the company published it
// split    a split of the old shares on the same day
// Checked with Yahoo's prices and the companies' reports in January 2027. To add one, copy a line.
const isoOf = (day) => new Date(day * DAY).toISOString().slice(0, 10);

const SPIN_OFFS = [
  [/^danaher/i, "2023-10-02", 1 / 3, 1.128, "VLTO", "Veralto Corporation", "NYSE", { share: 0.1166 }],
  [
    /^(ge aerospace|general electric)/i,
    "2023-01-04",
    1 / 3,
    1.281,
    "GEHC",
    "GE HealthCare Technologies Inc.",
    "NASDAQ",
  ],
  [/^(ge aerospace|general electric)/i, "2024-04-02", 1 / 4, 1.253, "GEV", "GE Vernova Inc.", "NYSE"],
  [/^3m co/i, "2024-04-01", 1 / 4, 1.196, "SOLV", "Solventum Corporation", "NYSE"],
  [/^international business machines/i, "2021-11-04", 1 / 5, 1.046, "KD", "Kyndryl Holdings, Inc.", "NYSE"],
  [
    /^(mercedes-benz group|daimler ag)/i,
    "2021-12-10",
    1 / 2,
    1.195,
    "DTG.DE",
    "Daimler Truck Holding AG",
    "XETRA",
  ],
  [/^siemens a/i, "2020-09-28", 1 / 2, 1.109, "ENR.DE", "Siemens Energy AG", "XETRA"],
  [/^continental a/i, "2025-09-18", 1 / 2, 1.315, "AMV0.DE", "Aumovio SE", "XETRA"],
  [/^novartis ag/i, "2023-10-04", 1 / 5, 1.055, "SDZ.SW", "Sandoz Group AG", "Swiss"],
  [/^holcim/i, "2025-06-23", 1, 1.968, "AMRZ.SW", "Amrize AG", "Swiss"],
  [
    /^honeywell (international|technologies)/i,
    "2025-10-30",
    1 / 4,
    1.061,
    "SOLS",
    "Solstice Advanced Materials, Inc.",
    "NASDAQ",
  ],
  [
    /^honeywell (international|technologies)/i,
    "2026-06-29",
    1 / 2,
    1.907,
    "HONA",
    "Honeywell Aerospace Inc.",
    "NASDAQ",
    { split: 1 / 2 },
  ],
  [/^western digital/i, "2025-02-24", 1 / 3, 1.323, "SNDK", "Sandisk Corporation", "NASDAQ"],
  [/^dupont de/i, "2025-11-03", 1 / 2, 2.39, "Q", "Qnity Electronics, Inc.", "NYSE"],
  [/^thyssenkrupp ag/i, "2025-10-20", 1 / 20, 1.33, "TKMS.DE", "TKMS AG & Co KGaA", "XETRA"],
  [/^unilever plc/i, "2025-12-08", 1 / 5, 1.053, "MICC.AS", "The Magnum Ice Cream Company N.V.", "Amsterdam"],
  [/^fedex corp/i, "2026-06-01", 1 / 2, 1.241, "FDXF", "FedEx Freight Holding Company, Inc.", "NYSE"],
].map(([parent, date, ratio, factor, symbol, name, exchange, more]) => ({
  ...{ parent, day: dayOf(date), ratio, factor, share: 1 - 1 / factor, published: !!more?.share },
  child: { symbol, name, exchange, kind: "Share", industry: "" },
  ...more,
}));

// Further ones that were added on this computer, see Portfolio.py. quiet = the exchanges at which Yahoo did
// not change the old prices
let ownSpins = [];
function setOwnSpins(list) {
  ownSpins = list
    .filter((x) => !SPIN_OFFS.some((s) => s.child.symbol === x.child.symbol))
    .map((x) => ({
      ...{ parent: { test: (name) => name === x.name }, day: dayOf(x.date), ratio: x.new / x.old, own: true },
      ...{ factor: x.factor, share: 1 - 1 / x.factor, published: false, quiet: x.quiet },
      child: { ...x.child, kind: "Share", industry: "" },
    }));
}
const allSpins = () => [...SPIN_OFFS, ...ownSpins];

// The spin-offs in the list for one company
const knownSpins = ({ symbol, name, kind }) =>
  kind === "Share" ? allSpins().filter((x) => x.parent.test(name) && x.child.symbol !== symbol) : [];

const near = (a, b, most = 0.02) => Math.abs(a / b - 1) < most;
const divisor = (a, b) => (b ? divisor(b, a % b) : a);
const isOdd = (num, den) => den >= 100 && den / divisor(num, den) > 40;
const whole = (x) => Math.abs(x - Math.round(x)) < 1e-6;

// Everything that happened to a share, by date:
// { day, type: "split", num, den, ratio } | { day, type: "spin", factor, listed, spin } | { day, type: "unknown", factor, listed }
function eventsOf({ symbol, name, kind }, splits = [], homeSplits = []) {
  const list = [],
    spins = knownSpins({ symbol, name, kind }),
    seen = new Set();
  for (const [day, num, den] of splits) {
    const ratio = num / den,
      spin = spins.find(
        (x) => Math.abs(x.day - day) <= 4 && [1, x.split].some((s) => s && near(ratio, x.factor * s)),
      );
    if (spin) {
      seen.add(spin);
      list.push({ day, type: "spin", factor: spin.factor, listed: true, spin });
      if (spin.split && near(ratio, spin.factor * spin.split)) list.push(addSplit(day, 1, 1 / spin.split));
    } else if (isOdd(num, den)) list.push({ day, type: "unknown", factor: ratio, listed: true });
    else list.push(addSplit(day, num, den));
  }
  for (const [day, num, den] of homeSplits)
    if (isOdd(num, den) && ![...list, ...spins].some((x) => Math.abs(x.day - day) <= 4))
      list.push({ day, type: "unknown", factor: num / den, listed: false });
  // At exchanges other than the home exchange, Yahoo changes the old prices without mentioning it
  for (const spin of spins)
    if (!seen.has(spin)) {
      const factor = spin.quiet?.includes(symbol) ? 1 : spin.factor;
      list.push({ day: spin.day, type: "spin", factor, listed: false, spin });
    }
  const first = (x) => (x.type === "split" ? 1 : 0); // on the same day, the spin-off comes first
  return list.sort((a, b) => a.day - b.day || first(a) - first(b));
}
function addSplit(day, num, den) {
  const d = whole(num) && whole(den) ? divisor(Math.round(num), Math.round(den)) : 1;
  return { day, type: "split", num: num / d, den: den / d, ratio: num / den };
}
const product = (list, f) => list.reduce((x, e) => x * f(e), 1);
// How many of today's shares one share of that day has become
const splitFactor = (events, day) =>
  product(events, (e) => (e.type === "split" && e.day > day ? e.ratio : 1));
// How much higher the price was before the spin-offs that came later. listed: only those that Yahoo mentions
const spinFactor = (events, day, listed = false) =>
  product(events, (e) => (e.type !== "split" && e.day > day && (e.listed || !listed) ? e.factor : 1));
// The part of the cost that is left after the spin-offs up to a day
const costLeft = (lot, day) => product(lot.moves || [], (x) => (x.day <= day ? 1 - x.share : 1));

function realEntries(portfolio, history) {
  const result = { purchases: [], sales: [], notes: [] },
    given = { purchases: [], sales: [] }, // from spin-offs, in the shares of that day
    children = new Set(allSpins().map((x) => x.child.symbol)),
    done = new Set();
  const all = () => [...portfolio.purchases, ...portfolio.sales, ...given.purchases];
  const go = (symbol) => {
    if (done.has(symbol)) return;
    done.add(symbol);
    followOne(symbol, portfolio, given, history(symbol), result);
  };
  // First the old companies, because they give shares of the new ones
  for (const x of all()) if (!children.has(x.symbol)) go(x.symbol);
  for (const x of all()) go(x.symbol);
  return result;
}

function followOne(symbol, portfolio, given, past, result) {
  const own = (list) => list.filter((x) => x.symbol === symbol),
    sample = [...own(portfolio.purchases), ...own(given.purchases), ...own(portfolio.sales)][0],
    events = eventsOf(sample, past?.splits, past?.homeSplits),
    price = (day) => past?.price(day) || 0;
  // Who entered today's number of shares gets no more. After a real split, the price tells it.
  const alreadyToday = (x, day, f) => {
    if (x.fixed) return true;
    const then = price(day) * spinFactor(events, day);
    return (
      (f > 1.5 || f < 0.67) &&
      then > 0 &&
      Math.abs(Math.log(x.price / then)) < Math.abs(Math.log(x.price / then / f))
    );
  };
  const convert = (x) => {
    const day = dayOf(x.date),
      full = splitFactor(events, day),
      fixed = !x.given && !x.cash && full !== 1 && alreadyToday(x, day, full),
      f = fixed ? 1 : full;
    return { ...x, raw: x.raw || x, unit: f, counted: fixed, shares: x.shares * f, price: x.price / f };
  };
  const buys = [...own(portfolio.purchases), ...own(given.purchases)].map(convert),
    sells = [...own(portfolio.sales), ...own(given.sales)].map(convert),
    steps = [
      ...events.map((x) => [x.day, 0, x]),
      ...buys.map((x) => [dayOf(x.date), 1, x]),
      ...sells.map((x) => [dayOf(x.date), 2, x]),
    ].sort((a, b) => a[0] - b[0] || a[1] - b[1]),
    stock = [];
  let now = splitFactor(events, -Infinity); // what one share of this moment has become today
  const take = (shares) => {
    for (const x of stock) {
      const n = Math.min(x.left, shares);
      x.left -= n;
      shares -= n;
    }
  };
  const costOf = (s, day) => s.left * (s.lot.price + s.lot.costs / s.lot.shares) * costLeft(s.lot, day);
  const held = (list = stock) => list.reduce((sum, x) => sum + x.left, 0);
  const note = (x) => result.notes.push({ symbol, name: sample.name, ...x });

  for (const [day, kind, x] of steps) {
    if (kind === 1) stock.push({ lot: x, left: x.shares });
    else if (kind === 2) take(x.shares);
    else if (x.type === "split") {
      const open = stock.filter((s) => !s.lot.counted),
        before = held(open) / now,
        cost = open.reduce((sum, s) => sum + costOf(s, day), 0);
      now /= x.ratio;
      if (before < 1e-6) continue;
      const after = before * x.ratio,
        part = whole(before) && !whole(after) ? after - Math.floor(after) : 0,
        cash = part && payOut(sample, day, part, price(day) * now, x);
      if (cash) {
        const sale = convert(cash);
        sells.push(sale);
        take(sale.shares);
      }
      note({
        type: "split",
        day,
        num: x.num,
        den: x.den,
        before,
        after: after - part,
        part,
        each: price(day) * now,
        cost, // what was paid for these shares
      });
    } else if (held() > 1e-6) {
      if (x.type === "unknown") {
        note({ type: "unknown", day });
        continue;
      }
      const { child, ratio, share } = x.spin,
        before = held() / now;
      let moved = 0;
      for (const s of stock) {
        if (s.left < 1e-6) continue;
        const cost = costOf(s, day) * share,
          shares = (s.left / now) * ratio;
        moved += cost;
        given.purchases.push({
          ...{ id: `${s.lot.id}-${child.symbol}`, ...child, shares, price: cost / shares, costs: 0 },
          ...{
            date: isoOf(day),
            given: { name: sample.name, day, bought: s.lot.given?.bought || dayOf(s.lot.date) },
          },
        });
        (s.lot.moves ||= []).push({ day, share });
      }
      const total = before * ratio,
        part = whole(before) && !whole(total) ? total - Math.floor(total + 1e-6) : 0;
      if (part) given.sales.push({ ...payOut(child, day, part, 0, x), later: true });
      note({
        type: "spin",
        day,
        child,
        ratio,
        before,
        after: total - part,
        part,
        moved,
        share,
        factor: x.spin.factor,
        published: x.spin.published,
      });
    }
  }
  // The price of a fraction of the new shares is only known here
  for (const x of sells) if (x.later) x.price = price(dayOf(x.date));
  result.purchases.push(...buys);
  result.sales.push(...sells);
}
// A fraction of a share, paid out at that day's price
const payOut = ({ symbol, name, kind, exchange, industry }, day, shares, price) => ({
  ...{ id: `cash-${symbol}-${day}`, symbol, name, kind, exchange, industry },
  ...{ shares, price, costs: 0, date: isoOf(day), cash: true },
});

// Words for a sale of more shares than there were on that day, or ""
function tooManySold({ purchases, sales }) {
  const owned = {},
    steps = [...purchases.map((x) => [x.date, 0, x]), ...sales.map((x) => [x.date, x.cash ? 0.5 : 1, x])];
  steps.sort((a, b) => (a[0] < b[0] ? -1 : a[0] > b[0] ? 1 : a[1] - b[1]));
  for (const [date, sale, x] of steps) {
    const before = owned[x.symbol] || 0,
      show = (n) => +(n / x.unit).toFixed(4);
    if (sale && x.shares > before + 1e-6)
      return (
        `This doesn't fit together: ${show(x.shares)} shares of ${x.name} sold on ${date.split("-").reverse().join(".")}, ` +
        `but only ${show(before)} owned on that day. Check the dates and numbers of the purchases and sales.`
      );
    owned[x.symbol] = before + (sale ? -x.shares : x.shares);
  }
  return "";
}

// ========== Taxes ==========================================================================================
// Tax on dividends and on gains from sold shares, for private investors. An estimate, not tax advice.
//
// taxes(settings, events, trades, toPounds) goes through all dividends and sales by date and returns a Map:
// event -> { tax, abroad }. tax is everything that is taken off, in euros; abroad is the part that the
// company's home country keeps. A loss can give tax back that was paid earlier in the same year, as at a bank.
//
// settings  { country: "none" | "de" | "uk" | "own", church: 0 | 8 | 9, allowance: "single" | "couple" | "none",
//             band: "basic" | "higher" | "additional", rate: percent }
// events    { type: "dividend" | "sale", day, money, fund, symbol, name, sale }, money = dividend or gain in euros
// trades    { type: "buy" | "sell", day, shares, money, symbol, event }, only needed for the United Kingdom
//
// To change a rate or add a year, edit the tables below. Checked in December 2026 and January 2027.

const yearOf = (day) => new Date(day * DAY).getUTCFullYear();
// The value of the first line whose year has been reached. lines = [[from year, value], ...], newest first
const valueSince = (lines, year) => lines.find(([from]) => year >= from)[1];

// ---- Germany: 25% + 5.5% solidarity surcharge on it = 26.375%, with church tax 27.819% or 27.995% ----
const DE = {
  allowance: [
    [2023, 1000],
    [0, 801],
  ],
  solidarity: 0.055,
  fundFree: 0.3, // part of the income from share funds that stays tax-free
};

// ---- United Kingdom: the year is that in which the tax year starts on 6 April ----
const UK = {
  dividendAllowance: [
    [2024, 500],
    [2023, 1000],
    [2018, 2000],
    [0, 5000],
  ],
  dividendRate: [
    [2026, { basic: 0.1075, higher: 0.3575, additional: 0.3935 }],
    [2022, { basic: 0.0875, higher: 0.3375, additional: 0.3935 }],
    [0, { basic: 0.075, higher: 0.325, additional: 0.381 }],
  ],
  gainAllowance: [
    [2024, 3000],
    [2023, 6000],
    [2020, 12300],
    [0, 12000],
  ],
  newGainRates: dayOf("2024-10-30"),
  gainRate: { old: { basic: 0.1, higher: 0.2 }, new: { basic: 0.18, higher: 0.24 } },
};

// ---- What a country keeps from dividends to private investors abroad, and how much Germany credits, in % ----
const ABROAD = {
  us: [15, 15],
  fr: [25, 12.8], // many banks take 25% instead of 12.8%
  dk: [27, 15],
  ch: [35, 15],
  nl: [15, 15],
  it: [26, 15],
  es: [19, 15],
  be: [30, 15],
  se: [30, 15],
  fi: [35, 15],
  no: [25, 15],
  at: [27.5, 15],
  pt: [28, 15],
  jp: [15.315, 15],
  ca: [15, 15],
  gb: [0, 0],
  de: [26.375, 15],
  other: [15, 15],
};
const EXCHANGE = { PA: "fr", CO: "dk", SW: "ch", AS: "nl", MI: "it", MC: "es", BR: "be", ST: "se", HE: "fi" };
Object.assign(EXCHANGE, {
  OL: "no",
  VI: "at",
  LS: "pt",
  T: "jp",
  TO: "ca",
  V: "ca",
  L: "gb",
  HK: "gb",
  AX: "gb",
});
const GERMAN = /\.(DE|F|MU|SG|DU|HM|BE|HA)$/;

// The home country, from the exchange and the legal form. Yahoo doesn't give it in its free data.
function homeCountry({ symbol, name, fund }) {
  const end = symbol.match(/\.([A-Z]+)$/)?.[1];
  if (fund) return end ? "gb" : "us"; // European funds keep nothing back
  if (end && !GERMAN.test(symbol)) return EXCHANGE[end] || "other";
  if (/\bplc\b/i.test(name)) return "gb"; // also Irish ones such as Linde, which pay without a deduction
  if (/\b(inc|corp|corporation|incorporated)\b|& co\.?$|\band company$/i.test(name)) return "us";
  if (/\bA\/S\b/i.test(name)) return "dk";
  if (/soci[ée]t[ée]/i.test(name)) return "fr"; // such as LVMH, which Yahoo doesn't find in Paris
  if (/\bN\.?V\.?$/i.test(name)) return "nl";
  return /\b(AG|SE|KGaA)\b/.test(name) || end ? "de" : "us";
}

function taxes(settings, events, trades = [], toPounds = null) {
  const list = [...events].sort((a, b) => a.day - b.day || (a.type < b.type ? -1 : 1));
  if (settings.country === "de") return germany(settings, list);
  if (settings.country === "uk") return unitedKingdom(settings, list, trades, toPounds);
  if (settings.country === "own") return ownRate(settings, list);
  return new Map(list.map((x) => [x, { tax: 0, abroad: 0 }]));
}

function germany({ church, allowance }, list) {
  const k = church / 100,
    free = (year) =>
      allowance === "none" ? 0 : valueSince(DE.allowance, year) * (allowance === "couple" ? 2 : 1),
    result = new Map();
  let year = 0,
    shares = 0, // gains and losses from shares; losses only count against such gains
    other = 0, // dividends and everything from funds
    credit = 0; // foreign tax that counts as already paid
  const due = () => {
    const income = Math.max(0, Math.max(0, shares) + other - free(year));
    return Math.max(0, (income - 4 * credit) / (4 + k)) * (1 + DE.solidarity + k); // § 32d EStG
  };
  for (const x of list) {
    if (yearOf(x.day) !== year) {
      // Losses that couldn't be used go into the next year, each kind by itself
      const rest = Math.max(0, shares) + other;
      shares = Math.min(0, shares);
      other = Math.min(0, rest);
      credit = 0;
      year = yearOf(x.day);
    }
    const before = due();
    let abroad = 0;
    const counted = x.money * (x.fund ? 1 - DE.fundFree : 1);
    if (x.type === "sale" && !x.fund) shares += counted;
    else other += counted;
    if (x.type === "dividend") {
      const home = homeCountry(x);
      if (home !== "de") {
        const [kept, credited] = ABROAD[home];
        abroad = (x.money * kept) / 100;
        if (!x.fund) credit += (x.money * credited) / 100;
      }
    }
    result.set(x, { tax: due() - before + abroad, abroad });
  }
  return result;
}

function unitedKingdom({ band }, list, trades, toPounds) {
  const result = new Map(),
    gains = poundGains(trades, toPounds),
    // The tax year starts on 6 April
    taxYear = (day) => {
      const y = yearOf(day);
      return day >= dayOf(y + "-04-06") ? y : y - 1;
    },
    gainBand = band === "basic" ? "basic" : "higher";
  let year = null,
    dividends = 0,
    credit = 0,
    early = 0, // gains before and after the rates were raised on 30 October 2024
    late = 0,
    losses = 0; // from earlier years
  const gainParts = () => {
    let [a, b] = [early, late];
    if (a < 0) [a, b] = [0, b + a];
    if (b < 0) [a, b] = [Math.max(0, a + b), 0];
    const free = valueSince(UK.gainAllowance, year),
      over = Math.max(0, a + b - free),
      used = Math.min(losses, over);
    // The allowance and old losses are taken off where the rate is higher
    const off = Math.min(b, free + used);
    return { used, a: Math.max(0, a - (free + used - off)), b: b - off };
  };
  const due = () => {
    const { a, b } = gainParts(),
      rate = valueSince(UK.dividendRate, year)[band],
      onDividends = Math.max(
        0,
        Math.max(0, dividends - valueSince(UK.dividendAllowance, year)) * rate - credit,
      );
    return onDividends + a * UK.gainRate.old[gainBand] + b * UK.gainRate.new[gainBand];
  };
  for (const x of list) {
    if (taxYear(x.day) !== year) {
      if (year !== null) losses += Math.max(0, -(early + late)) - gainParts().used;
      dividends = credit = early = late = 0;
      year = taxYear(x.day);
    }
    const before = due(),
      pound = toPounds(1, x.day); // what one euro was worth
    let abroad = 0;
    if (x.type === "sale") {
      const gain = gains.get(x.sale) ?? x.money * pound;
      if (x.day < UK.newGainRates) early += gain;
      else late += gain;
    } else {
      const [kept] = ABROAD[homeCountry(x)];
      abroad = (x.money * kept) / 100;
      dividends += x.money * pound;
      credit += (x.money * pound * Math.min(kept, 15)) / 100;
    }
    result.set(x, { tax: (due() - before) / pound + abroad, abroad });
  }
  return result;
}

// British rules for which shares were sold: first those bought on the same day, then those bought in the
// next 30 days, then the average of all others. Returns sale -> gain in pounds.
function poundGains(trades, toPounds) {
  const gains = new Map(),
    symbols = new Set(trades.map((x) => x.symbol));
  for (const symbol of symbols) {
    const own = trades
        .filter((x) => x.symbol === symbol)
        .map((x) => ({ ...x, left: x.shares, each: toPounds(x.money, x.day) / x.shares }))
        .sort((a, b) => a.day - b.day || (a.type < b.type ? -1 : 1)),
      buys = own.filter((x) => x.type === "buy"),
      sells = own.filter((x) => x.type === "sell"),
      add = (s, n, cost) => gains.set(s.sale, (gains.get(s.sale) || 0) + n * (s.each - cost));
    const pair = (fits) => {
      for (const s of sells)
        for (const b of buys) {
          const n = Math.min(s.left, b.left);
          if (n < 1e-9 || !fits(b.day - s.day)) continue;
          s.left -= n;
          b.left -= n;
          add(s, n, b.each);
        }
    };
    pair((days) => days === 0);
    pair((days) => days > 0 && days <= 30);
    let pool = 0,
      cost = 0;
    for (const x of own) {
      if (x.type === "buy") {
        pool += x.left;
        cost += x.left * x.each;
      } else if (x.left > 1e-9 && pool > 1e-9) {
        const n = Math.min(x.left, pool),
          average = cost / pool;
        add(x, n, average);
        pool -= n;
        cost -= n * average;
      }
    }
  }
  return gains;
}

// One rate for everything; losses count against gains of the same year
function ownRate({ rate }, list) {
  const result = new Map();
  let year = 0,
    gains = 0;
  for (const x of list) {
    if (yearOf(x.day) !== year) gains = 0;
    year = yearOf(x.day);
    const before = Math.max(0, gains);
    if (x.type === "sale") gains += x.money;
    const base = x.type === "sale" ? Math.max(0, gains) - before : x.money;
    result.set(x, { tax: (base * rate) / 100, abroad: 0 });
  }
  return result;
}

// A sentence about the chosen system for the page
function describeTaxes({ country, church, allowance, band, rate }) {
  const same = " This is an estimate, not tax advice. It only knows the portfolio shown here.";
  if (country === "de") {
    const total = { 0: "26.375%", 8: "27.819%", 9: "27.995%" }[church],
      free =
        allowance === "none"
          ? "No tax-free allowance"
          : `${allowance === "couple" ? "2,000" : "1,000"} EUR a year are tax-free (less before 2023)`;
    return `Germany: ${total} on dividends and on gains from sales. ${free}. Losses from shares only count against gains from shares and are kept for later years. 30% of the income from ETFs is tax-free, if they hold mainly shares. Tax kept abroad on dividends is taken off first and partly credited. The yearly advance tax on funds isn't included.${same}`;
  }
  if (country === "uk") {
    const [d, g] = { basic: ["10.75%", "18%"], higher: ["35.75%", "24%"], additional: ["39.35%", "24%"] }[
      band
    ];
    return `United Kingdom, 2026/27: ${d} on dividends above £500 and ${g} on gains from sales above £3,000. Earlier tax years use their own rates and allowances. The gain for tax follows the British rules (same day, next 30 days, then the average price), in pounds. Shares in an ISA or pension are tax-free: choose “No tax” for them.${same}`;
  }
  if (country === "own")
    return `${rate}% on dividends and on gains from sales, without allowances. Losses count against gains of the same year.${same}`;
  return "All amounts are before tax.";
}
