import assert from "node:assert/strict";
import test from "node:test";

import {
  frameIdempotencyKey,
  mergeEvents,
  nextTransport,
  parseSseData,
  workerStatusLabel,
  type SessionEvent,
} from "./session-events.ts";

function event(seq: number, type = "bos"): SessionEvent {
  return {
    seq,
    type,
    instrument: "EUR/USD",
    timeframe: "15M",
    at: "2026-12-20T17:00:00+00:00",
    price: 1.09,
    reason: "BOS BUY",
    qualifying: true,
  };
}

test("mergeEvents dedupes by seq and keeps order", () => {
  const merged = mergeEvents([event(1), event(2)], [event(2), event(3)]);
  assert.deepEqual(merged.map((e) => e.seq), [1, 2, 3]);
});

test("mergeEvents caps the feed", () => {
  const many = Array.from({ length: 60 }, (_, i) => event(i + 1));
  const merged = mergeEvents([], many);
  assert.equal(merged.length, 50);
  assert.equal(merged[0].seq, 11);
});

test("parseSseData accepts objects, rejects junk", () => {
  assert.deepEqual(parseSseData('{"a":1}'), { a: 1 });
  assert.equal(parseSseData("not json"), null);
  assert.equal(parseSseData("[1,2]"), null);
});

test("workerStatusLabel is honest about unknown and no-feed", () => {
  assert.match(workerStatusLabel(null), /unknown/);
  assert.match(
    workerStatusLabel({ status: "waiting_no_feed" }),
    /no server candle feed/
  );
  assert.match(
    workerStatusLabel({ status: "wait_provider_backoff" }),
    /WAIT/
  );
});

test("transport falls back to polling on SSE error, recovers on open", () => {
  assert.equal(nextTransport("connecting", "sse_open"), "sse");
  assert.equal(nextTransport("sse", "sse_error"), "polling");
  assert.equal(nextTransport("polling", "sse_open"), "sse");
  assert.equal(nextTransport("polling", "start"), "connecting");
});

test("frame idempotency keys differ per capture", () => {
  const a = frameIdempotencyKey(1000, 1, 2048);
  const b = frameIdempotencyKey(1000, 2, 2048);
  assert.notEqual(a, b);
  assert.equal(a, frameIdempotencyKey(1000, 1, 2048));
});
