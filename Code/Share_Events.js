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
const DAY = 864e5;
const dayOf = (iso) => Date.parse(iso + "T00:00Z") / DAY;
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

// Further ones that were added on this computer, see Spin_Off_Check.py. quiet = the exchanges at which Yahoo did
// not change the old prices
let ownSpins = [];
export function setOwnSpins(list) {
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
export const knownSpins = ({ symbol, name, kind }) =>
  kind === "Share" ? allSpins().filter((x) => x.parent.test(name) && x.child.symbol !== symbol) : [];

const near = (a, b, most = 0.02) => Math.abs(a / b - 1) < most;
const divisor = (a, b) => (b ? divisor(b, a % b) : a);
const isOdd = (num, den) => den >= 100 && den / divisor(num, den) > 40;
const whole = (x) => Math.abs(x - Math.round(x)) < 1e-6;

// Everything that happened to a share, by date:
// { day, type: "split", num, den, ratio } | { day, type: "spin", factor, listed, spin } | { day, type: "unknown", factor, listed }
export function eventsOf({ symbol, name, kind }, splits = [], homeSplits = []) {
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
      if (spin.split && near(ratio, spin.factor * spin.split)) list.push(split(day, 1, 1 / spin.split));
    } else if (isOdd(num, den)) list.push({ day, type: "unknown", factor: ratio, listed: true });
    else list.push(split(day, num, den));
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
function split(day, num, den) {
  const d = whole(num) && whole(den) ? divisor(Math.round(num), Math.round(den)) : 1;
  return { day, type: "split", num: num / d, den: den / d, ratio: num / den };
}
const product = (list, f) => list.reduce((x, e) => x * f(e), 1);
// How many of today's shares one share of that day has become
export const splitFactor = (events, day) =>
  product(events, (e) => (e.type === "split" && e.day > day ? e.ratio : 1));
// How much higher the price was before the spin-offs that came later. listed: only those that Yahoo mentions
export const spinFactor = (events, day, listed = false) =>
  product(events, (e) => (e.type !== "split" && e.day > day && (e.listed || !listed) ? e.factor : 1));
// The part of the cost that is left after the spin-offs up to a day
export const costLeft = (lot, day) => product(lot.moves || [], (x) => (x.day <= day ? 1 - x.share : 1));

export function realEntries(portfolio, history) {
  const result = { purchases: [], sales: [], notes: [] },
    given = { purchases: [], sales: [] }, // from spin-offs, in the shares of that day
    children = new Set(allSpins().map((x) => x.child.symbol)),
    done = new Set();
  const all = () => [...portfolio.purchases, ...portfolio.sales, ...given.purchases];
  const go = (symbol) => {
    if (done.has(symbol)) return;
    done.add(symbol);
    one(symbol, portfolio, given, history(symbol), result);
  };
  // First the old companies, because they give shares of the new ones
  for (const x of all()) if (!children.has(x.symbol)) go(x.symbol);
  for (const x of all()) go(x.symbol);
  return result;
}

function one(symbol, portfolio, given, past, result) {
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
export function tooManySold({ purchases, sales }) {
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
