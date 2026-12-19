// Price-precision fix: levels grid must match banner precision.
// Plain node: `node --test lib/price-format.test.ts`.

import test from "node:test";
import assert from "node:assert/strict";
import { formatPrice, priceDecimals } from "./price-format.ts";

test("EUR/USD trailing zeros preserved at 5dp (banner parity)", () => {
  assert.equal(formatPrice(1.085, "EUR/USD"), "1.08500");
  assert.equal(formatPrice(1.083, "EURUSD"), "1.08300");
  assert.equal(formatPrice(1.089, "EUR_USD"), "1.08900");
  assert.equal(formatPrice(1.08523, "GBP/USD"), "1.08523");
});

test("JPY pairs at 3dp", () => {
  assert.equal(formatPrice(155.123, "USD/JPY"), "155.123");
  assert.equal(formatPrice(168.5, "EUR/JPY"), "168.500");
});

test("gold/metals at 2dp", () => {
  assert.equal(formatPrice(2650.5, "XAU/USD"), "2650.50");
  assert.equal(formatPrice(31.2, "XAG/USD"), "31.20");
});

test("indices at 2dp", () => {
  assert.equal(formatPrice(39123.4, "US30"), "39123.40");
  assert.equal(formatPrice(18250, "NAS100"), "18250.00");
  assert.equal(formatPrice(19400.1, "GER40"), "19400.10");
});

test("crypto at 2dp, small-value coins get more", () => {
  assert.equal(formatPrice(97400.5, "BTC/USD"), "97400.50");
  assert.equal(formatPrice(2.5, "XRP/USD"), "2.5000");
});

test("unknown instrument falls back by magnitude", () => {
  assert.equal(formatPrice(1.085), "1.08500");
  assert.equal(formatPrice(1.085, null), "1.08500");
  assert.equal(formatPrice(155.123, "???"), "155.123");
  assert.equal(formatPrice(2650.5, ""), "2650.50");
  assert.equal(priceDecimals(0.85, "not-a-symbol"), 5);
});

test("null/undefined/NaN render as dash", () => {
  assert.equal(formatPrice(null, "EUR/USD"), "—");
  assert.equal(formatPrice(undefined, "EUR/USD"), "—");
  assert.equal(formatPrice(Number.NaN, "EUR/USD"), "—");
});
