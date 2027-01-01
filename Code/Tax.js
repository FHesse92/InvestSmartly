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

const DAY = 864e5;
const dayNumber = (iso) => Date.parse(iso + "T00:00Z") / DAY;
const yearOf = (day) => new Date(day * DAY).getUTCFullYear();
// The value of the first line whose year has been reached. lines = [[from year, value], ...], newest first
const since = (lines, year) => lines.find(([from]) => year >= from)[1];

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
  newGainRates: dayNumber("2024-10-30"),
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
export function homeCountry({ symbol, name, fund }) {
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

export function taxes(settings, events, trades = [], toPounds = null) {
  const list = [...events].sort((a, b) => a.day - b.day || (a.type < b.type ? -1 : 1));
  if (settings.country === "de") return germany(settings, list);
  if (settings.country === "uk") return unitedKingdom(settings, list, trades, toPounds);
  if (settings.country === "own") return ownRate(settings, list);
  return new Map(list.map((x) => [x, { tax: 0, abroad: 0 }]));
}

function germany({ church, allowance }, list) {
  const k = church / 100,
    free = (year) =>
      allowance === "none" ? 0 : since(DE.allowance, year) * (allowance === "couple" ? 2 : 1),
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
      return day >= dayNumber(y + "-04-06") ? y : y - 1;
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
    const free = since(UK.gainAllowance, year),
      over = Math.max(0, a + b - free),
      used = Math.min(losses, over);
    // The allowance and old losses are taken off where the rate is higher
    const off = Math.min(b, free + used);
    return { used, a: Math.max(0, a - (free + used - off)), b: b - off };
  };
  const due = () => {
    const { a, b } = gainParts(),
      rate = since(UK.dividendRate, year)[band],
      onDividends = Math.max(0, Math.max(0, dividends - since(UK.dividendAllowance, year)) * rate - credit);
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
export function describe({ country, church, allowance, band, rate }) {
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
