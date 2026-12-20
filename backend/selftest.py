"""Provider self-test (Step 7): one real analysis call, synthetic chart.

Purpose: prove the whole pipeline end to end — provider configured
(key + model from env), image accepted, structured tool-call answer
parsed, tokens/latency/cost tracked — without needing a real chart
screenshot. The chart is SYNTHETIC: deterministic fixture candles
rendered in code (pure-stdlib PNG, no binary asset in the repo, no
new dependency), banner-labelled "SYNTHETIC SAMPLE CHART - NOT A
LIVE SIGNAL" in the image itself.

The verdict on a synthetic chart proves the PIPELINE, never trading
quality. It is not a signal: no plan, no guards, no journal, no
scorecard capture, no trade plan can be made from it. The result is
reported with that warning attached everywhere it is shown.

Money rules are the same as a real analysis call, deliberately:

* ``AI_DAILY_COST_CAP`` is checked BEFORE the call (Step 4
  mechanism, ``ai_usage.check_daily_cap``) — a self-test that
  bypassed the cap would be a hole in the cap.
* The call is recorded in the daily spend counter like a real call,
  with ``role="self-test"`` in the call log, so self-tests count
  against today's spend and are identifiable afterwards.
* Only the PRIMARY provider is called, even when a second provider
  is configured: the point is "is the pipeline alive", and a second
  opinion on a synthetic chart would double the cost to confirm a
  verdict nobody may trade on. The ensemble still applies to real
  ENTER/GET_READY proposals exactly as before (Step 4).

The kill switch does NOT block the self-test: it blocks new-entry
instructions, and this verdict never becomes an instruction. Being
able to verify the provider while trading is stopped is the point of
a diagnostic. The endpoint reports the kill-switch state alongside
the result so the state is never hidden. Rate limiting DOES apply
(stricter than analysis — see ``hardening.self_test_rate_limit``)
because each run spends real API credit.
"""

from __future__ import annotations

import struct
import time
import zlib

from ai_usage import (
    ESTIMATE_NOTE,
    AiCostCapError,
    check_daily_cap,
    daily_cap_from_env,
    estimate_cost_usd,
    estimated_call_cost_usd,
)
from analysis import STRUCTURED_ANALYSIS_TOOL, parse_structured_analysis
from vision import VisionImage, VisionParseError, VisionProviderError

SYNTHETIC_WARNING = (
    "Synthetic sample chart — pipeline test only. This verdict "
    "proves the provider/analysis pipeline works; it is NOT a live "
    "signal and must never be traded on."
)

SELF_TEST_PROMPT = """You are running a PIPELINE SELF-TEST, not a trade analysis.

The attached chart is SYNTHETIC: fixture candles generated in code,
banner-labelled "SYNTHETIC SAMPLE CHART - NOT A LIVE SIGNAL". It is
not a real instrument, not real market data, and no trade will ever
be taken from your answer.

Read the chart as you would a real one and answer with the forced
trading_analysis tool call, exactly in the required schema:
- symbol: "SYNTHETIC"
- timeframe: the timeframe you judge the candles to represent, or
  "15M" if unsure
- status: WAIT or NO_SETUP unless the synthetic structure is
  unambiguously clear; when in doubt, WAIT. Never invent price
  levels you cannot read from the image.
- spoken_instruction: one short sentence saying this is a self-test
  on a synthetic chart.
- confidence: your honest confidence in reading this synthetic chart.

This proves the pipeline (provider, image, structured output), not
trading quality."""

# ------------------------------------------------------------------
# Deterministic synthetic chart (fixture candles, rendered in code)
# ------------------------------------------------------------------

# Fixture closes in abstract units (~100, deliberately not a real
# instrument's quote). Fixed list -> same chart bytes every run.
_FIXTURE_CLOSES = [
    100.0, 100.4, 100.2, 100.7, 101.1, 100.8, 101.3, 101.0,
    100.6, 100.9, 101.4, 101.8, 101.5, 101.2, 101.6, 102.0,
    101.7, 102.2, 102.6, 102.3, 101.9, 102.4, 102.8, 102.5,
    102.1, 101.8, 102.2, 101.7, 101.3, 101.6, 101.1, 100.8,
    101.2, 100.9, 101.4, 101.0, 100.7, 101.1, 101.5, 101.3,
]

CHART_WIDTH = 960
CHART_HEIGHT = 540
_BANNER_HEIGHT = 44

_BG = (4, 7, 13)
_GRID = (30, 41, 59)
_UP = (34, 197, 94)
_DOWN = (239, 68, 68)
_BANNER_BG = (120, 53, 15)
_BANNER_INK = (255, 237, 213)
_AXIS = (100, 116, 139)

# Minimal 5x7 bitmap font for the banner text only. Each glyph is
# 7 rows of 5 pixels, '#' = ink. Only the characters the banner
# needs are defined; anything else renders blank.
_FONT: dict[str, list[str]] = {
    "A": [".###.", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "C": [".####", "#....", "#....", "#....", "#....", "#....", ".####"],
    "E": ["#####", "#....", "#....", "####.", "#....", "#....", "#####"],
    "G": [".####", "#....", "#....", "#.###", "#...#", "#...#", ".###."],
    "H": ["#...#", "#...#", "#...#", "#####", "#...#", "#...#", "#...#"],
    "I": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "#####"],
    "L": ["#....", "#....", "#....", "#....", "#....", "#....", "#####"],
    "M": ["#...#", "##.##", "#.#.#", "#.#.#", "#...#", "#...#", "#...#"],
    "N": ["#...#", "##..#", "#.#.#", "#..##", "#...#", "#...#", "#...#"],
    "O": [".###.", "#...#", "#...#", "#...#", "#...#", "#...#", ".###."],
    "P": ["####.", "#...#", "#...#", "####.", "#....", "#....", "#...."],
    "R": ["####.", "#...#", "#...#", "####.", "#.#..", "#..#.", "#...#"],
    "S": [".####", "#....", "#....", ".###.", "....#", "....#", "####."],
    "T": ["#####", "..#..", "..#..", "..#..", "..#..", "..#..", "..#.."],
    "V": ["#...#", "#...#", "#...#", "#...#", "#...#", ".#.#.", "..#.."],
    "Y": ["#...#", "#...#", ".#.#.", "..#..", "..#..", "..#..", "..#.."],
    "-": [".....", ".....", ".....", "#####", ".....", ".....", "....."],
    " ": ["....."] * 7,
}

_BANNER_TEXT = "SYNTHETIC SAMPLE CHART - NOT A LIVE SIGNAL"


def fixture_candles() -> list[dict]:
    """Deterministic synthetic OHLC fixture (abstract units)."""
    candles = []
    prev_close = _FIXTURE_CLOSES[0] - 0.3
    for close in _FIXTURE_CLOSES:
        open_ = prev_close
        high = max(open_, close) + 0.18
        low = min(open_, close) - 0.18
        candles.append(
            {"open": open_, "high": high, "low": low, "close": close}
        )
        prev_close = close
    return candles


def _encode_png(width: int, height: int, pixels: bytearray) -> bytes:
    """Encode an RGB buffer as PNG with stdlib only (zlib+struct)."""
    raw = bytearray()
    stride = width * 3
    for y in range(height):
        raw.append(0)  # filter: none
        raw.extend(pixels[y * stride:(y + 1) * stride])

    def chunk(kind: bytes, data: bytes) -> bytes:
        return (
            struct.pack(">I", len(data))
            + kind
            + data
            + struct.pack(">I", zlib.crc32(kind + data) & 0xFFFFFFFF)
        )

    ihdr = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    return (
        b"\x89PNG\r\n\x1a\n"
        + chunk(b"IHDR", ihdr)
        + chunk(b"IDAT", zlib.compress(bytes(raw), level=9))
        + chunk(b"IEND", b"")
    )


def render_sample_chart_png() -> bytes:
    """Render the synthetic candlestick chart. Same bytes every call."""
    width, height = CHART_WIDTH, CHART_HEIGHT
    pixels = bytearray(bytes(_BG) * width * height)

    def put(x: int, y: int, colour: tuple[int, int, int]) -> None:
        if 0 <= x < width and 0 <= y < height:
            offset = (y * width + x) * 3
            pixels[offset:offset + 3] = bytes(colour)

    def rect(x0: int, y0: int, x1: int, y1: int, colour) -> None:
        for y in range(max(0, y0), min(height, y1)):
            for x in range(max(0, x0), min(width, x1)):
                put(x, y, colour)

    # Banner with the synthetic warning, in the image itself.
    rect(0, 0, width, _BANNER_HEIGHT, _BANNER_BG)
    scale = 3
    text_width = len(_BANNER_TEXT) * 6 * scale
    tx = max(8, (width - text_width) // 2)
    ty = (_BANNER_HEIGHT - 7 * scale) // 2
    for char in _BANNER_TEXT:
        glyph = _FONT.get(char, _FONT[" "])
        for row, line in enumerate(glyph):
            for col, mark in enumerate(line):
                if mark == "#":
                    rect(
                        tx + col * scale, ty + row * scale,
                        tx + (col + 1) * scale, ty + (row + 1) * scale,
                        _BANNER_INK,
                    )
        tx += 6 * scale

    candles = fixture_candles()
    plot_top = _BANNER_HEIGHT + 24
    plot_bottom = height - 32
    plot_left, plot_right = 48, width - 24
    lo = min(c["low"] for c in candles)
    hi = max(c["high"] for c in candles)
    pad = (hi - lo) * 0.08
    lo, hi = lo - pad, hi + pad

    def y_for(price: float) -> int:
        frac = (price - lo) / (hi - lo)
        return int(plot_bottom - frac * (plot_bottom - plot_top))

    # Gridlines + axes (no price numbers: abstract units, nothing
    # that could be mistaken for a real instrument's levels).
    for i in range(6):
        gy = plot_top + i * (plot_bottom - plot_top) // 5
        for x in range(plot_left, plot_right):
            put(x, gy, _GRID)
    for y in range(plot_top, plot_bottom):
        put(plot_left, y, _AXIS)
    for x in range(plot_left, plot_right):
        put(x, plot_bottom, _AXIS)

    slot = (plot_right - plot_left) // len(candles)
    body_w = max(4, slot * 3 // 5)
    for i, candle in enumerate(candles):
        cx = plot_left + i * slot + slot // 2
        colour = _UP if candle["close"] >= candle["open"] else _DOWN
        for y in range(y_for(candle["high"]), y_for(candle["low"]) + 1):
            put(cx, y, colour)
        top = y_for(max(candle["open"], candle["close"]))
        bottom = y_for(min(candle["open"], candle["close"]))
        rect(cx - body_w // 2, top, cx - body_w // 2 + body_w,
             max(bottom, top + 2), colour)

    return _encode_png(width, height, pixels)


# ------------------------------------------------------------------
# The self-test run
# ------------------------------------------------------------------


def run_self_test(provider, usage_store) -> dict:
    """One cap-checked, tracked analysis call on the synthetic chart.

    Raises:
        AiCostCapError: cap would be exceeded — NO call was made.
        VisionProviderError: the provider call itself failed.
        VisionParseError: the model answered but the structured
            output was unreadable (pipeline reached the model; the
            answer did not match the schema). The call is still
            recorded — it still cost money.

    Returns the result dict shown by the UI / printed by the CLI:
    verdict status, provider, model (from env, via the provider),
    tokens, latency, cost estimate + estimate note, today's spend
    summary, and the synthetic warning.
    """
    provider_name = getattr(provider, "provider_name", "unknown")
    cap = daily_cap_from_env()
    # Cap check BEFORE the call, same mechanism as real analysis.
    check_daily_cap(
        spent_today_usd=usage_store.today_summary(cap)[
            "estimated_cost_usd"
        ],
        estimated_call_usd=estimated_call_cost_usd(
            provider_name, prompt=SELF_TEST_PROMPT, image_count=1
        ),
        cap_usd=cap,
    )
    image = VisionImage(
        render_sample_chart_png(), "image/png",
        label="SYNTHETIC sample chart (pipeline self-test)",
    )
    started = time.monotonic()
    ok = True
    try:
        raw = provider.analyse_multi(
            [image], SELF_TEST_PROMPT, [STRUCTURED_ANALYSIS_TOOL]
        )
        structured = parse_structured_analysis(raw)
    except (VisionProviderError, VisionParseError):
        ok = False
        raise
    finally:
        # Recorded even on failure, like a real call: tokens may be
        # unknown then (estimate floor), but the attempt is in the
        # log with role="self-test" and counts toward the day.
        last = getattr(provider, "last_call", None) or {}
        input_tokens = last.get("input_tokens")
        output_tokens = last.get("output_tokens")
        call = {
            "role": "self-test",
            "provider": last.get("provider") or provider_name,
            "model": last.get("model")
            or getattr(provider, "model", None),
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "latency_ms": last.get("latency_ms")
            if last.get("latency_ms") is not None
            else round((time.monotonic() - started) * 1000),
            "estimated_cost_usd": estimate_cost_usd(
                provider_name, input_tokens, output_tokens
            ),
            "ok": ok and bool(last.get("ok", True)),
        }
        usage_store.record_call(call)

    return {
        "ok": True,
        "synthetic": True,
        "warning": SYNTHETIC_WARNING,
        "verdict": structured.status,
        "direction": structured.direction,
        "symbol": structured.symbol,
        "timeframe": structured.timeframe,
        "spoken_instruction": structured.spoken_instruction,
        "confidence": structured.confidence,
        "provider": call["provider"],
        "model": call["model"],
        "input_tokens": call["input_tokens"],
        "output_tokens": call["output_tokens"],
        "latency_ms": call["latency_ms"],
        "estimated_cost_usd": call["estimated_cost_usd"],
        "estimate_note": ESTIMATE_NOTE,
        "second_provider": (
            "not called — self-test runs the primary provider only "
            "(pipeline proof; a second opinion on a synthetic chart "
            "would double the cost to confirm a verdict nobody may "
            "trade on)"
        ),
        "ai_usage_today": usage_store.today_summary(cap),
    }
