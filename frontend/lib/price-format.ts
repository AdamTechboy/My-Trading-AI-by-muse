// Shared price-level formatter.
//
// Why this exists: the Monitoring banner instruction text shows full
// pip precision ("BUY limit at 1.08500, stop 1.08300, target
// 1.08900") while raw JSX number rendering dropped trailing zeros in
// the levels grid below it (1.085 / 1.083 / 1.089). For a live
// trading co-pilot that inconsistency is a precision/readability
// flaw, not a cosmetic one. Every price level shown in the frontend
// goes through formatPrice so the grid always matches the banner.
//
// Precision rule (instrument-appropriate, trailing zeros preserved):
//   - FX majors/minors (EUR/USD, GBP/USD, AUD/NZD, ...): 5 decimals
//   - JPY pairs (USD/JPY, EUR/JPY, ...):                 3 decimals
//   - Gold and other metals (XAU/USD, XAG/USD, ...):     2 decimals
//   - Indices (US30, NAS100, SPX500, GER40, ...):         2 decimals
//   - Crypto (BTC/USD, ETH/USD, ...):                     2 decimals,
//     except small-value coins (< 10, e.g. XRP) which clearly need
//     more: 4 decimals, and sub-1 coins: 5 decimals.
//   - Unknown instrument: infer from magnitude — |value| < 10 → 5dp
//     (FX-like), < 1000 → 3dp (JPY-like), otherwise 2dp (gold/index
//     -like). This never shows fewer decimals than the banner text
//     for the same FX/JPY/gold/index level.

const CURRENCIES = new Set([
  "USD", "EUR", "GBP", "JPY", "CHF", "AUD", "NZD", "CAD",
  "SEK", "NOK", "DKK", "PLN", "CZK", "HUF", "ZAR", "MXN",
  "SGD", "HKD", "TRY", "ILS", "KRW", "CNH", "CNY",
]);

const METALS = ["XAU", "XAG", "XPT", "XPD"];
const CRYPTO = ["BTC", "ETH", "LTC", "XRP", "SOL", "ADA", "DOGE", "BNB", "DOT", "LINK"];

/** Normalise "EUR/USD", "EUR_USD", "eurusd" → "EURUSD". */
function normalise(instrument?: string | null): string {
  if (!instrument) return "";
  return instrument.toUpperCase().replace(/[^A-Z0-9]/g, "");
}

export function priceDecimals(
  value: number,
  instrument?: string | null,
): number {
  const symbol = normalise(instrument);
  if (symbol) {
    if (METALS.some((m) => symbol.startsWith(m))) return 2;
    if (CRYPTO.some((c) => symbol.startsWith(c))) {
      const abs = Math.abs(value);
      if (abs < 1) return 5;
      if (abs < 10) return 4;
      return 2;
    }
    // Indices carry digits in the name (US30, NAS100, GER40, JP225).
    if (/\d/.test(symbol)) return 2;
    const base = symbol.slice(0, 3);
    const quote = symbol.slice(3, 6);
    if (
      symbol.length >= 6 &&
      CURRENCIES.has(base) &&
      CURRENCIES.has(quote)
    ) {
      return base === "JPY" || quote === "JPY" ? 3 : 5;
    }
  }
  // Unknown instrument: magnitude fallback (see header).
  const abs = Math.abs(value);
  if (abs < 10) return 5;
  if (abs < 1000) return 3;
  return 2;
}

/**
 * Format a price level with instrument-appropriate precision,
 * preserving trailing zeros. Null/undefined/NaN render as "—",
 * matching the placeholder the tabs already used.
 */
export function formatPrice(
  value: number | null | undefined,
  instrument?: string | null,
): string {
  if (value === null || value === undefined || Number.isNaN(value)) {
    return "—";
  }
  return value.toFixed(priceDecimals(value, instrument));
}
