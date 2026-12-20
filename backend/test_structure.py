"""Tests for Feature 8: the structure engine (backend/structure.py).

The engine measures market structure from MT5 candles with code,
never with a model: fractal swings, BOS/CHoCH by body close,
liquidity sweeps, displacement, FVGs with consequent encroachment,
unmitigated order blocks, equal highs/lows liquidity, the dealing
range with premium/discount, and Fibonacci levels anchored to the
swing that caused the latest BOS/displacement.

Each series below is hand-built so the expected structure can be
worked out by hand — the tests pin exact bars, levels and statuses,
not just "something happened". Causality is proven the same way
Phase 6 proved it: truncating or appending the series must not
change the events that already happened.

Run with:  python3 -m pytest backend/ -v
"""

import base64
import json

import pytest
from fastapi.testclient import TestClient

import main
from analysis import build_vision_prompt
from feed import Candle
from models import DEFAULT_PLAN
from rulebook import fib_levels_for_anchor
from store import AnalysisStore, NotificationStore, StrategyStore
from structure import (
    analyse_structure,
    candles_from_dicts,
    format_structure_for_prompt,
    parse_candles_json,
)
from vision_mock import MockVisionProvider

# A real 1x1 transparent PNG (valid bytes, tiny).
PNG_1X1 = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mP8z8BQDwAEhQGAhKmMIQAAAABJRU5ErkJggg=="
)

# Minimal structured WAIT answer for the prompt-wiring tests.
WAIT_READING = {
    "status": "WAIT",
    "symbol": "EUR/USD",
    "direction": "NONE",
    "timeframe": "15M",
    "timeframe_bias": [],
    "narrative": "Nothing confirmed yet.",
    "waiting_for": ["a sweep of the lows, then displacement"],
    "checklist": [
        {
            "rule": "liquidity_sweep",
            "passed": False,
            "evidence": "No sweep of the lows yet.",
        },
        {
            "rule": "market_structure_shift",
            "passed": False,
            "evidence": "No break of the last swing high yet.",
        },
    ],
    "levels_to_draw": [],
    "fib_anchors": [],
    "trade": None,
    "management": "",
    "spoken_instruction": "Wait — the sweep has not happened yet.",
    "confidence": 50,
    "next_check_seconds": 60,
    "warnings": [],
}


def candle(time, open_, high, low, close):
    return Candle(
        time=time, open=open_, high=high, low=low, close=close
    )


def candle_dict(time, open_, high, low, close):
    return {
        "time": time,
        "open": open_,
        "high": high,
        "low": low,
        "close": close,
    }


# ----------------------------------------------------------------------
# Series S1 — uptrend: swing low, displacement, two BOS breaks
#
# bars 0-2 build a swing low at 1.0870 (confirmed at bar 4);
# bar 6 displaces up (range 0.0020, body 0.0014) and closes above
# the swing high 1.0900 (BOS at bar 6); bar 9 closes above the
# swing high 1.0905 (BOS at bar 9). The last opposite candle
# before the bar-6 displacement is bar 2, so the order block is
# bar 2's range 1.0870-1.0885. Two bullish FVGs open (bars 7, 10).
# ----------------------------------------------------------------------

S1 = [
    candle("2026-12-09T09:00", 1.0900, 1.0900, 1.0890, 1.0895),
    candle("2026-12-09T09:15", 1.0895, 1.0895, 1.0880, 1.0885),
    candle("2026-12-09T09:30", 1.0885, 1.0885, 1.0870, 1.0875),
    candle("2026-12-09T09:45", 1.0875, 1.0880, 1.0872, 1.0878),
    candle("2026-12-09T10:00", 1.0878, 1.0885, 1.0875, 1.0882),
    candle("2026-12-09T10:15", 1.0882, 1.0890, 1.0880, 1.0888),
    candle("2026-12-09T10:30", 1.0888, 1.0905, 1.0885, 1.0902),
    candle("2026-12-09T10:45", 1.0902, 1.0903, 1.0898, 1.0900),
    candle("2026-12-09T11:00", 1.0900, 1.0900, 1.0895, 1.0898),
    candle("2026-12-09T11:15", 1.0898, 1.0910, 1.0896, 1.0908),
    candle("2026-12-09T11:30", 1.0908, 1.0915, 1.0905, 1.0912),
    candle("2026-12-09T11:45", 1.0912, 1.0912, 1.0908, 1.0910),
]

# S1 plus a reversal bar: close 1.0865 below the swing low 1.0870
# (CHoCH, trend flips bearish), a bearish displacement, and a
# bearish order block from bar 10. The bullish FVGs fill and the
# bullish order block is mitigated.
S1_CHOCH = S1 + [
    candle("2026-12-09T12:00", 1.0910, 1.0910, 1.0860, 1.0865),
]

# S1 plus a bar that dips into the bullish order block (low 1.0880
# inside 1.0870-1.0885) without breaking anything.
S1_OB_TOUCH = S1 + [
    candle("2026-12-09T12:00", 1.0910, 1.0910, 1.0880, 1.0900),
]

# Mirror of S1 around 2.20: every up move becomes a down move.
# (Mirrored high = 2.20 - original low, mirrored low = 2.20 -
# original high; open/close swap roles, so a bullish candle
# becomes bearish.)
S2 = [
    candle(
        c.time,
        round(2.20 - c.close, 5),
        round(2.20 - c.low, 5),
        round(2.20 - c.high, 5),
        round(2.20 - c.open, 5),
    )
    for c in S1
]

# ----------------------------------------------------------------------
# Series S3 — FVGs with consequent encroachment
#
# Bar 3 gaps up over bar 1's high (bull FVG 1.0802-1.0805, CE
# 1.08035); bar 4 gaps again (bull FVG 1.0803-1.0806, CE 1.08045).
# Bar 5 closes at 1.0803 — past both CEs, above both bottoms:
# both FVGs are ce_breached but still listed. Bar 6 closes at
# 1.0802 — below the bar-4 FVG's bottom, so that one fills — and
# bar 6 also gaps down below bar 4's low, opening a bearish FVG
# (1.0804-1.0806). Bar 7 closes at 1.0799 — below the bar-3 FVG's
# bottom, so it fills too — and gaps down below bar 5's low,
# opening a second bearish FVG (1.0802-1.0803). No displacement,
# no OBs, no sweeps.
# ----------------------------------------------------------------------

S3 = [
    candle("2026-12-09T09:00", 1.0800, 1.0805, 1.0795, 1.0800),
    candle("2026-12-09T09:15", 1.0800, 1.0802, 1.0798, 1.0801),
    candle("2026-12-09T09:30", 1.0801, 1.0803, 1.0799, 1.0802),
    candle("2026-12-09T09:45", 1.0802, 1.0808, 1.0805, 1.0807),
    candle("2026-12-09T10:00", 1.0807, 1.0809, 1.0806, 1.0808),
    candle("2026-12-09T10:15", 1.0808, 1.0808, 1.0803, 1.0803),
    candle("2026-12-09T10:30", 1.0803, 1.0804, 1.0802, 1.0802),
    candle("2026-12-09T10:45", 1.0802, 1.0802, 1.0799, 1.0799),
]

# ----------------------------------------------------------------------
# Series S5 — equal highs / equal lows (liquidity pools)
#
# Swing highs at 1.0860 (bars 1 and 6), swing lows at 1.0820
# (bars 3 and 8). Bar 11 sweeps the equal lows (wick to 1.0815,
# closes back at 1.0825).
# ----------------------------------------------------------------------

S5 = [
    candle("2026-12-09T09:00", 1.0850, 1.0850, 1.0840, 1.0845),
    candle("2026-12-09T09:15", 1.0845, 1.0860, 1.0845, 1.0855),
    candle("2026-12-09T09:30", 1.0855, 1.0855, 1.0830, 1.0835),
    candle("2026-12-09T09:45", 1.0835, 1.0835, 1.0820, 1.0830),
    candle("2026-12-09T10:00", 1.0830, 1.0840, 1.0825, 1.0838),
    candle("2026-12-09T10:15", 1.0838, 1.0845, 1.0830, 1.0842),
    candle("2026-12-09T10:30", 1.0842, 1.0860, 1.0840, 1.0858),
    candle("2026-12-09T10:45", 1.0858, 1.0858, 1.0845, 1.0850),
    candle("2026-12-09T11:00", 1.0850, 1.0850, 1.0820, 1.0825),
    candle("2026-12-09T11:15", 1.0825, 1.0835, 1.0822, 1.0830),
    candle("2026-12-09T11:30", 1.0830, 1.0835, 1.0828, 1.0832),
]

S5_SWEPT = S5 + [
    candle("2026-12-09T11:45", 1.0832, 1.0835, 1.0815, 1.0825),
]

# ----------------------------------------------------------------------
# Series S6 — displacement with no BOS (fib fallback)
#
# Bar 5 displaces up (range 0.0030, body 0.0016) but closes at
# 1.0898, below the swing high 1.0900 — no break of structure.
# The Fibonacci anchor falls back to the displacement leg: swing
# low 1.0870 (bar 2) to the displacement high 1.0910.
# ----------------------------------------------------------------------

S6 = [
    candle("2026-12-09T09:00", 1.0900, 1.0900, 1.0890, 1.0895),
    candle("2026-12-09T09:15", 1.0895, 1.0895, 1.0880, 1.0885),
    candle("2026-12-09T09:30", 1.0885, 1.0885, 1.0870, 1.0875),
    candle("2026-12-09T09:45", 1.0875, 1.0880, 1.0872, 1.0878),
    candle("2026-12-09T10:00", 1.0878, 1.0885, 1.0875, 1.0882),
    candle("2026-12-09T10:15", 1.0882, 1.0910, 1.0880, 1.0898),
    candle("2026-12-09T10:30", 1.0898, 1.0900, 1.0890, 1.0895),
    candle("2026-12-09T10:45", 1.0895, 1.0898, 1.0892, 1.0896),
]


def analyse(candles, **kwargs):
    return analyse_structure(
        list(candles), symbol="EUR/USD", timeframe="15M", **kwargs
    )


# ----------------------------------------------------------------------
# Swings
# ----------------------------------------------------------------------


def test_swings_are_fractal_and_confirmed():
    result = analyse(S1)
    assert result["swings"]["highs"] == [
        {"bar": 0, "time": "2026-12-09T09:00", "price": 1.09},
        {"bar": 6, "time": "2026-12-09T10:30", "price": 1.0905},
    ]
    assert result["swings"]["lows"] == [
        {"bar": 2, "time": "2026-12-09T09:30", "price": 1.087},
    ]


def test_structure_carries_exact_candles_for_chart():
    # Phase R6: the chart draws the exact candles measured —
    # additive field, values verbatim, volume only when present.
    result = analyse(S1)
    assert len(result["candles"]) == len(S1) == result["candle_count"]
    for sent, source in zip(result["candles"], S1):
        assert sent == {
            "time": source.time,
            "open": source.open,
            "high": source.high,
            "low": source.low,
            "close": source.close,
        }
    with_volume = [
        Candle(c.time, c.open, c.high, c.low, c.close, volume=42)
        for c in S1
    ]
    assert analyse(with_volume)["candles"][0]["volume"] == 42


def test_swing_needs_two_bars_after_it_to_confirm():
    # Through bar 6 the swing low at bar 2 is confirmed (bars 3-4
    # closed), but the swing high at bar 6 is NOT yet (bars 7-8
    # have not closed) — it must not appear in the swings.
    result = analyse(S1[:7])
    assert result["swings"]["lows"] == [
        {"bar": 2, "time": "2026-12-09T09:30", "price": 1.087}
    ]
    assert result["swings"]["highs"] == [
        {"bar": 0, "time": "2026-12-09T09:00", "price": 1.09}
    ]


def test_flat_series_has_no_structure():
    # A flat series has no breaks, no FVGs, no pools, no range, no
    # fib — but the inherited Phase 6 detector does record the
    # first bar as a swing high AND a swing low (it has no bars
    # before it to be lower than, and the bars after it are equal).
    # That first-bar behaviour is load-bearing: the Phase 6
    # scripted trade breaks the bar-0 swing high at bar 6, so the
    # engine keeps it rather than special-casing flat series.
    flat = [
        candle(f"2026-12-09T09:{i:02d}", 1.0850, 1.0850, 1.0850, 1.0850)
        for i in range(10)
    ]
    result = analyse(flat)
    assert result["swings"] == {
        "highs": [
            {"bar": 0, "time": "2026-12-09T09:00", "price": 1.085}
        ],
        "lows": [{"bar": 0, "time": "2026-12-09T09:00", "price": 1.085}],
    }
    assert result["bos_choch"] == []
    assert result["sweeps"] == []
    assert result["displacement_bars"] == []
    assert result["fair_value_gaps"] == []
    assert result["order_blocks"] == []
    assert result["liquidity_pools"] == []
    assert result["dealing_range"] is None
    assert result["fibonacci"] is None
    assert result["bias"] == "neutral"


# ----------------------------------------------------------------------
# BOS / CHoCH
# ----------------------------------------------------------------------


def test_bos_by_body_close():
    result = analyse(S1)
    assert result["bos_choch"] == [
        {
            "kind": "BOS",
            "direction": "BUY",
            "level": 1.09,
            "bar": 6,
            "time": "2026-12-09T10:30",
            "close": 1.0902,
        },
        {
            "kind": "BOS",
            "direction": "BUY",
            "level": 1.0905,
            "bar": 9,
            "time": "2026-12-09T11:15",
            "close": 1.0908,
        },
    ]
    # Later closes beyond the same level are NOT new breaks.
    assert result["bias"] == "bullish"


def test_wick_only_break_is_not_a_bos():
    # A wick above the swing high with a close back below it is a
    # liquidity grab, not a BOS — no event, trend stays neutral.
    series = S1[:9] + [
        candle("2026-12-09T11:15", 1.0898, 1.0912, 1.0896, 1.0899),
        candle("2026-12-09T11:30", 1.0899, 1.0900, 1.0895, 1.0897),
        candle("2026-12-09T11:45", 1.0897, 1.0899, 1.0894, 1.0896),
    ]
    result = analyse(series)
    events = [e for e in result["bos_choch"] if e["bar"] == 9]
    assert events == []
    assert result["bias"] == "bullish"  # from the bar-6 BOS only


def test_choch_flips_the_trend():
    result = analyse(S1_CHOCH)
    events = result["bos_choch"]
    assert events[-1] == {
        "kind": "CHoCH",
        "direction": "SELL",
        "level": 1.087,
        "bar": 12,
        "time": "2026-12-09T12:00",
        "close": 1.0865,
    }
    assert result["bias"] == "bearish"
    # The CHoCH bar is also a bearish displacement, with its own
    # bearish order block from the last up candle (bar 10).
    assert result["displacement_bars"][-1] == 12
    bear_obs = [
        o for o in result["order_blocks"] if o["direction"] == "bearish"
    ]
    assert bear_obs[-1]["low"] == 1.0905
    assert bear_obs[-1]["high"] == 1.0915
    assert bear_obs[-1]["bar"] == 10
    assert bear_obs[-1]["source_bar"] == 12


def test_bearish_series_mirrors_bullish():
    # The mirror swaps open/close, so the break closes one bar
    # later than in S1: bar 6's close (1.1112) is still above the
    # swing low 1.11; bar 7's close (1.1098) breaks it.
    result = analyse(S2)
    assert result["bos_choch"] == [
        {
            "kind": "BOS",
            "direction": "SELL",
            "level": 1.11,
            "bar": 7,
            "time": "2026-12-09T10:45",
            "close": 1.1098,
        },
        {
            "kind": "BOS",
            "direction": "SELL",
            "level": 1.1095,
            "bar": 10,
            "time": "2026-12-09T11:30",
            "close": 1.1092,
        },
    ]
    assert result["bias"] == "bearish"
    assert result["swings"]["lows"] == [
        {"bar": 0, "time": "2026-12-09T09:00", "price": 1.11},
        {"bar": 6, "time": "2026-12-09T10:30", "price": 1.1095},
    ]


# ----------------------------------------------------------------------
# Sweeps, displacement, order blocks
# ----------------------------------------------------------------------


def test_sweep_recorded_on_backtest_fixture():
    # The Phase 6 scripted series: bar 5 sweeps the swing low
    # 1.0820 (wick to 1.0815, closes back at 1.0825).
    from test_backtest import SCRIPTED

    result = analyse(SCRIPTED)
    assert {"bar": 5, "time": "2026-12-08T10:15", "level": 1.082,
            "direction": "BUY"} in result["sweeps"]
    # And the bar-6 close above the swing high 1.0850 is a BOS.
    assert {
        "kind": "BOS",
        "direction": "BUY",
        "level": 1.085,
        "bar": 6,
        "time": "2026-12-08T10:30",
        "close": 1.0855,
    } in result["bos_choch"]


def test_displacement_and_order_block_from_last_opposite_candle():
    result = analyse(S1)
    assert result["displacement_bars"] == [6]
    bull_obs = [
        o for o in result["order_blocks"] if o["direction"] == "bullish"
    ]
    # The rulebook order block: the last DOWN candle before the
    # displacement is bar 2 — not the displacement candle itself.
    assert len(bull_obs) == 1
    ob = bull_obs[0]
    assert ob["low"] == 1.087
    assert ob["high"] == 1.0885
    assert ob["bar"] == 2
    assert ob["source_bar"] == 6
    assert ob["touches"] == 0
    assert ob["status"] == "unmitigated"


def test_order_block_mitigated_by_return():
    result = analyse(S1_OB_TOUCH)
    bull_obs = [
        o for o in result["order_blocks"] if o["direction"] == "bullish"
    ]
    assert len(bull_obs) == 1
    assert bull_obs[0]["touches"] == 1
    assert bull_obs[0]["status"] == "mitigated"


def test_order_block_falls_back_to_displacement_candle():
    # A displacement with NO opposite candle before it in the
    # series: bars 0-2 are all up candles, then bar 3 displaces
    # up. The rulebook fallback is the displacement candle itself.
    series = [
        candle("2026-12-09T09:00", 1.0800, 1.0802, 1.0798, 1.0801),
        candle("2026-12-09T09:15", 1.0801, 1.0803, 1.0799, 1.0802),
        candle("2026-12-09T09:30", 1.0802, 1.0804, 1.0800, 1.0803),
        candle("2026-12-09T09:45", 1.0803, 1.0830, 1.0801, 1.0828),
        # Bar 4 gaps above the whole displacement candle, so it
        # never trades back into the zone — the block stays
        # unmitigated.
        candle("2026-12-09T10:00", 1.0831, 1.0835, 1.0831, 1.0834),
    ]
    result = analyse(series)
    assert result["displacement_bars"] == [3]
    bull_obs = [
        o for o in result["order_blocks"] if o["direction"] == "bullish"
    ]
    assert len(bull_obs) == 1
    assert bull_obs[0]["low"] == 1.0801
    assert bull_obs[0]["high"] == 1.083
    assert bull_obs[0]["bar"] == 3
    assert bull_obs[0]["source_bar"] == 3
    assert bull_obs[0]["status"] == "unmitigated"


# ----------------------------------------------------------------------
# FVGs + consequent encroachment
# ----------------------------------------------------------------------


def test_fvg_opens_with_ce():
    result = analyse(S3[:4])
    fvgs = result["fair_value_gaps"]
    assert len(fvgs) == 1
    fvg = fvgs[0]
    assert fvg["direction"] == "bullish"
    assert fvg["low"] == 1.0802
    assert fvg["high"] == 1.0805
    assert fvg["ce"] == 1.08035
    assert fvg["bar"] == 3
    assert fvg["status"] == "open"


def test_fvg_ce_breached_but_not_filled():
    # Bar 5 closes at 1.0803: past both CEs (1.08035, 1.08045),
    # above both bottoms — invalidated as entry zones, still listed.
    result = analyse(S3[:6])
    fvgs = result["fair_value_gaps"]
    assert len(fvgs) == 2
    assert all(f["status"] == "ce_breached" for f in fvgs)
    assert {f["bar"] for f in fvgs} == {3, 4}


def test_fvg_fills_on_close_through_the_far_edge():
    # Bar 6 closes at 1.0802: below the bar-4 FVG's bottom (1.0803),
    # so that one is filled; the bar-3 FVG survives (1.0802 is its
    # bottom, not below it). Bar 6 also gaps down below bar 4's
    # low, so a bearish FVG (1.0804-1.0806, bar 6) opens — the
    # engine catches gaps in both directions.
    result = analyse(S3[:7])
    fvgs = result["fair_value_gaps"]
    assert len(fvgs) == 2
    assert fvgs[0]["bar"] == 3
    assert fvgs[0]["direction"] == "bullish"
    assert fvgs[0]["status"] == "ce_breached"
    assert fvgs[1] == {
        "direction": "bearish",
        "low": 1.0804,
        "high": 1.0806,
        "ce": 1.0805,
        "bar": 6,
        "time": "2026-12-09T10:30",
        "status": "open",
    }
    # Bar 7 closes at 1.0799: below the bar-3 FVG's bottom, so it
    # fills — but bar 7 also gaps down below bar 5's low, opening
    # a second bearish FVG. Both bear FVGs stay open (a bear FVG
    # only fills on a close ABOVE its high).
    result = analyse(S3)
    assert result["fair_value_gaps"] == [
        {
            "direction": "bearish",
            "low": 1.0804,
            "high": 1.0806,
            "ce": 1.0805,
            "bar": 6,
            "time": "2026-12-09T10:30",
            "status": "open",
        },
        {
            "direction": "bearish",
            "low": 1.0802,
            "high": 1.0803,
            "ce": 1.08025,
            "bar": 7,
            "time": "2026-12-09T10:45",
            "status": "open",
        },
    ]


def test_choch_fills_the_open_fvgs():
    # The S1 reversal bar closes below both bullish FVG bottoms.
    result = analyse(S1_CHOCH)
    assert result["fair_value_gaps"] == []


# ----------------------------------------------------------------------
# Liquidity pools
# ----------------------------------------------------------------------


def test_equal_highs_and_lows_are_unswept_pools():
    result = analyse(S5)
    pools = result["liquidity_pools"]
    assert pools == [
        {
            "kind": "equal_highs",
            "level": 1.086,
            "bars": [1, 6],
            "count": 2,
            "status": "unswept",
        },
        {
            "kind": "equal_lows",
            "level": 1.082,
            "bars": [3, 8],
            "count": 2,
            "status": "unswept",
        },
    ]


def test_swept_pool_changes_status():
    result = analyse(S5_SWEPT)
    pools = {
        (p["kind"], p["level"]): p for p in result["liquidity_pools"]
    }
    assert pools[("equal_lows", 1.082)]["status"] == "swept"
    assert pools[("equal_highs", 1.086)]["status"] == "unswept"
    # The sweep itself is recorded as a BUY sweep at bar 11.
    assert {"bar": 11, "time": "2026-12-09T11:45", "level": 1.082,
            "direction": "BUY"} in result["sweeps"]


def test_liquidity_tolerance_groups_near_equal_levels():
    # Bar 6's high is 1.0861, not 1.0860: with tolerance 0 the
    # highs do not pool; with 0.0001 they do.
    variant = [
        candle(c.time, c.open, 1.0861 if i == 6 else c.high, c.low, c.close)
        for i, c in enumerate(S5)
    ]
    assert analyse(variant)["liquidity_pools"] == [
        {
            "kind": "equal_lows",
            "level": 1.082,
            "bars": [3, 8],
            "count": 2,
            "status": "unswept",
        }
    ]
    pooled = analyse(variant, liquidity_tolerance=0.0001)[
        "liquidity_pools"
    ]
    assert pooled[0] == {
        "kind": "equal_highs",
        "level": 1.086,
        "bars": [1, 6],
        "count": 2,
        "status": "unswept",
    }


def test_single_swing_is_not_a_pool():
    result = analyse(S1)
    # Only one swing high at each level — no pool forms.
    assert result["liquidity_pools"] == []


# ----------------------------------------------------------------------
# Dealing range + premium / discount
# ----------------------------------------------------------------------


def test_dealing_range_and_premium():
    result = analyse(S1)
    assert result["dealing_range"] == {
        "low": 1.087,
        "high": 1.0905,
        "low_bar": 2,
        "high_bar": 6,
        "equilibrium": 1.08875,
        "current_price": 1.091,
        "position": "premium",
    }


def test_dealing_range_discount_after_reversal():
    result = analyse(S1_CHOCH)
    assert result["dealing_range"]["position"] == "discount"
    assert result["dealing_range"]["current_price"] == 1.0865


def test_dealing_range_mirrored_is_discount():
    result = analyse(S2)
    assert result["dealing_range"] == {
        "low": 1.1095,
        "high": 1.113,
        "low_bar": 6,
        "high_bar": 2,
        "equilibrium": 1.11125,
        "current_price": 1.1088,
        "position": "discount",
    }


# ----------------------------------------------------------------------
# Fibonacci anchoring
# ----------------------------------------------------------------------


def test_fib_anchored_to_latest_bos_swing():
    result = analyse(S1)
    fib = result["fibonacci"]
    assert fib is not None
    assert fib["direction"] == "uptrend"
    assert fib["low"] == 1.087
    assert fib["high"] == 1.0905
    assert fib["anchor"]["from"] == 1.087
    assert fib["anchor"]["to"] == 1.0905
    assert "BOS at bar 9" in fib["anchor"]["note"]
    # The levels match the rulebook formulas exactly.
    expected = fib_levels_for_anchor(1.087, 1.0905)
    for key in ("retracements", "extensions"):
        assert fib[key] == expected[key]
    assert fib["golden_pocket"] == expected["golden_pocket"]
    # Literal values, allowing float noise (1.0883369999999999).
    assert fib["retracements"]["0.618"] == pytest.approx(1.088337)
    assert fib["retracements"]["0.5"] == pytest.approx(1.08875)


def test_fib_downtrend_mirror():
    result = analyse(S2)
    fib = result["fibonacci"]
    assert fib is not None
    assert fib["direction"] == "downtrend"
    assert fib["low"] == 1.1095
    assert fib["high"] == 1.113
    assert fib["anchor"]["from"] == 1.113
    assert fib["anchor"]["to"] == 1.1095
    expected = fib_levels_for_anchor(1.113, 1.1095)
    assert fib["retracements"] == expected["retracements"]
    # Downtrend levels are measured from the low up (rulebook
    # fib_level): 1.1095 + 0.0035 x 0.618 = 1.111663.
    assert fib["retracements"]["0.618"] == pytest.approx(1.111663)


def test_fib_falls_back_to_displacement_without_bos():
    result = analyse(S6)
    assert result["bos_choch"] == []
    assert result["displacement_bars"] == [5]
    fib = result["fibonacci"]
    assert fib is not None
    assert fib["direction"] == "uptrend"
    assert fib["anchor"]["from"] == 1.087
    assert fib["anchor"]["to"] == 1.091
    assert "displacement at bar 5" in fib["anchor"]["note"]
    assert fib["retracements"]["0.618"] == 1.088528


def test_fib_follows_latest_event_after_reversal():
    # After the CHoCH, the latest event is the bar-12 bearish
    # displacement, not the bar-9 bullish BOS — the anchor flips
    # to the down leg. The swing high is bar 10's 1.0915: bar 10
    # only becomes a confirmed swing once bar 12 closes (two bars
    # after it), so the 12-bar run never sees it but the 13-bar
    # run does.
    result = analyse(S1_CHOCH)
    fib = result["fibonacci"]
    assert fib is not None
    assert fib["direction"] == "downtrend"
    assert fib["anchor"]["from"] == 1.0915
    assert fib["anchor"]["to"] == 1.086
    assert (
        fib["anchor"]["note"]
        == "displacement at bar 12; leg from swing high 1.0915 "
        "(bar 10) to displacement low 1.086"
    )
    expected = fib_levels_for_anchor(1.0915, 1.086)
    assert fib["retracements"] == expected["retracements"]
    # Downtrend: 1.086 + 0.0055 x 0.618 = 1.089399.
    assert fib["retracements"]["0.618"] == pytest.approx(1.089399)


def test_fib_none_without_bos_or_displacement():
    result = analyse(S3)
    assert result["fibonacci"] is None


# ----------------------------------------------------------------------
# No look-ahead + determinism
# ----------------------------------------------------------------------


def test_no_lookahead_truncate_and_append():
    full = analyse(S1)
    truncated = analyse(S1[:7])
    appended = analyse(
        S1
        + [
            candle("2026-12-09T12:00", 1.0910, 1.0912, 1.0908, 1.0910),
            candle("2026-12-09T12:15", 1.0910, 1.0911, 1.0909, 1.0910),
        ]
    )
    # Everything decided by bar 6 is identical in the truncated run.
    assert truncated["bos_choch"] == [
        e for e in full["bos_choch"] if e["bar"] <= 6
    ]
    assert truncated["sweeps"] == [
        s for s in full["sweeps"] if s["bar"] <= 6
    ]
    assert truncated["swings"] == {
        "highs": [
            {"bar": 0, "time": "2026-12-09T09:00", "price": 1.09}
        ],
        "lows": [
            {"bar": 2, "time": "2026-12-09T09:30", "price": 1.087}
        ],
    }
    # Appending bars never rewrites the events that happened: no
    # new break, no new sweep, no FVG or OB rewritten, same fib.
    assert appended["bos_choch"] == full["bos_choch"]
    assert appended["sweeps"] == full["sweeps"]
    assert appended["fair_value_gaps"] == full["fair_value_gaps"]
    assert appended["order_blocks"] == full["order_blocks"]
    assert appended["fibonacci"] == full["fibonacci"]
    # One legitimate change: bar 10's high (1.0915) only becomes a
    # confirmed swing once two bars close after it, so the
    # appended run confirms it and the 12-bar run does not. The
    # swing list and the dealing range update to the newly
    # confirmed swing — that is the confirmation lag, not
    # look-ahead: no event with bar <= 11 changed.
    assert appended["swings"] == {
        "highs": [
            {"bar": 0, "time": "2026-12-09T09:00", "price": 1.09},
            {"bar": 6, "time": "2026-12-09T10:30", "price": 1.0905},
            {"bar": 10, "time": "2026-12-09T11:30", "price": 1.0915},
        ],
        "lows": [
            {"bar": 2, "time": "2026-12-09T09:30", "price": 1.087}
        ],
    }
    assert appended["dealing_range"] == {
        "low": 1.087,
        "high": 1.0915,
        "low_bar": 2,
        "high_bar": 10,
        "equilibrium": 1.08925,
        "current_price": 1.091,
        "position": "premium",
    }


def test_deterministic():
    assert analyse(S1) == analyse(S1)
    assert analyse(S5_SWEPT) == analyse(S5_SWEPT)


def test_too_few_candles_is_an_error():
    with pytest.raises(ValueError, match="at least 3 candles"):
        analyse(S1[:2])
    with pytest.raises(ValueError, match="at least 3 candles"):
        analyse([])
    with pytest.raises(ValueError, match="tolerance"):
        analyse(S1, liquidity_tolerance=-0.1)


# ----------------------------------------------------------------------
# Candle parsing
# ----------------------------------------------------------------------


def test_candles_from_dicts_validates_shape():
    good = [
        candle_dict("2026-12-09T09:00", 1.08, 1.081, 1.079, 1.0805),
        candle_dict("2026-12-09T09:15", 1.0805, 1.081, 1.080, 1.0808),
        candle_dict("2026-12-09T09:30", 1.0808, 1.0812, 1.0805, 1.081),
    ]
    candles = candles_from_dicts(good)
    assert len(candles) == 3
    assert candles[0].close == 1.0805
    with pytest.raises(ValueError, match="not an object"):
        candles_from_dicts(["not a candle"])
    with pytest.raises(ValueError, match="no readable 'time'"):
        candles_from_dicts([{"open": 1.0}])
    with pytest.raises(ValueError, match="high below low"):
        candles_from_dicts(
            [dict(good[0], high=1.07), good[1], good[2]]
        )
    with pytest.raises(ValueError, match="high below the open/close"):
        candles_from_dicts(
            [dict(good[0], high=1.0801), good[1], good[2]]
        )
    with pytest.raises(ValueError, match="low above the open/close"):
        candles_from_dicts(
            [dict(good[0], low=1.0801), good[1], good[2]]
        )
    with pytest.raises(ValueError, match="non-finite"):
        candles_from_dicts(
            [dict(good[0], open=float("nan")), good[1], good[2]]
        )
    with pytest.raises(ValueError, match="must be a list"):
        candles_from_dicts({"time": "t"})


def test_parse_candles_json():
    payload = json.dumps(
        {
            "symbol": "EUR/USD",
            "timeframe": "15M",
            "candles": [
                candle_dict("2026-12-09T09:00", 1.08, 1.081, 1.079, 1.0805),
                candle_dict("2026-12-09T09:15", 1.0805, 1.081, 1.080, 1.0808),
                candle_dict("2026-12-09T09:30", 1.0808, 1.0812, 1.0805, 1.081),
            ],
        }
    )
    parsed = parse_candles_json(payload)
    assert parsed["symbol"] == "EUR/USD"
    assert parsed["timeframe"] == "15M"
    assert len(parsed["candles"]) == 3
    assert parse_candles_json(None) is None
    assert parse_candles_json("   ") is None
    with pytest.raises(ValueError, match="not valid JSON"):
        parse_candles_json("{not json")
    with pytest.raises(ValueError, match="must be a JSON object"):
        parse_candles_json("[1, 2]")
    with pytest.raises(ValueError, match="no 'candles' list"):
        parse_candles_json(json.dumps({"symbol": "EUR/USD"}))
    with pytest.raises(ValueError, match="must be a string"):
        parse_candles_json(
            json.dumps(
                {
                    "symbol": 42,
                    "candles": [
                        candle_dict(
                            "2026-12-09T09:00", 1.08, 1.081, 1.079, 1.0805
                        )
                    ],
                }
            )
        )


# ----------------------------------------------------------------------
# Prompt block
# ----------------------------------------------------------------------


def test_format_structure_for_prompt():
    block = format_structure_for_prompt(analyse(S1))
    assert block.startswith("MEASURED MARKET STRUCTURE")
    assert "Bias: bullish" in block
    assert "Dealing range 1.087–1.0905" in block
    assert "premium" in block
    assert "BOS BUY at 1.0905 (bar 9)" in block
    assert "Unfilled FVGs" in block
    assert "1.089–1.0898" in block
    assert "Unmitigated order blocks" in block
    assert "1.087–1.0885" in block
    assert "Fibonacci" in block
    assert "0.618 at 1.08834" in block
    assert "golden pocket 1.08822–1.08834" in block
    assert "a fib level alone is never an entry" in block
    assert format_structure_for_prompt({}) == ""
    assert format_structure_for_prompt(None) == ""  # type: ignore[arg-type]


def test_prompt_builder_includes_structure_block():
    block = format_structure_for_prompt(analyse(S1))
    prompt = build_vision_prompt(
        DEFAULT_PLAN, structure_text=block
    )
    assert "MEASURED MARKET STRUCTURE" in prompt
    assert "0.618 at 1.08834" in prompt
    plain = build_vision_prompt(DEFAULT_PLAN)
    assert "MEASURED MARKET STRUCTURE" not in plain


# ----------------------------------------------------------------------
# Endpoint: POST /structure/analyse
# ----------------------------------------------------------------------


@pytest.fixture()
def client(tmp_path):
    """A TestClient with temp stores and a WAIT mock provider."""
    store = StrategyStore(
        seed_path=tmp_path / "seed.json",
        runtime_path=tmp_path / "runtime" / "strategies.json",
    )
    analysis_store = AnalysisStore(
        runtime_path=tmp_path / "runtime" / "analyses.json"
    )
    notification_store = NotificationStore(
        runtime_path=tmp_path / "runtime" / "notifications.json"
    )
    provider = MockVisionProvider(WAIT_READING)
    main.app.dependency_overrides[main.get_store] = lambda: store
    main.app.dependency_overrides[main.get_analysis_store] = (
        lambda: analysis_store
    )
    main.app.dependency_overrides[main.get_notification_store] = (
        lambda: notification_store
    )
    main.app.dependency_overrides[main.get_vision_provider_dep] = (
        lambda: provider
    )
    with TestClient(main.app) as test_client:
        yield test_client, provider
    main.app.dependency_overrides.clear()


def _s1_dicts():
    return [
        candle_dict(c.time, c.open, c.high, c.low, c.close)
        for c in S1
    ]


def test_structure_endpoint_returns_exact_structure(client):
    test_client, _ = client
    resp = test_client.post(
        "/structure/analyse",
        json={
            "symbol": "EUR/USD",
            "timeframe": "15M",
            "candles": _s1_dicts(),
        },
    )
    assert resp.status_code == 200, resp.text
    body = resp.json()
    assert body["symbol"] == "EUR/USD"
    assert body["timeframe"] == "15M"
    assert body["candle_count"] == 12
    assert body["bias"] == "bullish"
    assert len(body["bos_choch"]) == 2
    assert body["bos_choch"][-1]["level"] == 1.0905
    assert body["dealing_range"]["position"] == "premium"
    assert body["fibonacci"]["anchor"]["from"] == 1.087
    assert body["fibonacci"]["retracements"]["0.618"] == pytest.approx(
        1.088337
    )
    assert body["candles_start"] == "2026-12-09T09:00"
    assert body["candles_end"] == "2026-12-09T11:45"


def test_structure_endpoint_validation(client):
    test_client, _ = client
    # Too few candles: 422.
    resp = test_client.post(
        "/structure/analyse",
        json={"symbol": "EUR/USD", "candles": _s1_dicts()[:2]},
    )
    assert resp.status_code == 422, resp.text
    # Malformed candle (high below low): 422.
    bad = _s1_dicts()
    bad[0]["high"] = 1.07
    resp = test_client.post(
        "/structure/analyse",
        json={"candles": bad},
    )
    assert resp.status_code == 422, resp.text
    # Missing field: 422.
    bad = _s1_dicts()
    del bad[0]["close"]
    resp = test_client.post(
        "/structure/analyse",
        json={"candles": bad},
    )
    assert resp.status_code == 422, resp.text
    # Negative tolerance: 422.
    resp = test_client.post(
        "/structure/analyse",
        json={"candles": _s1_dicts(), "liquidity_tolerance": -1.0},
    )
    assert resp.status_code == 422, resp.text
    # More than 1000 candles: 422.
    many = [
        candle_dict(f"2026-12-09T09:{i % 60:02d}", 1.08, 1.08, 1.08, 1.08)
        for i in range(1001)
    ]
    resp = test_client.post(
        "/structure/analyse",
        json={"candles": many},
    )
    assert resp.status_code == 422, resp.text


# ----------------------------------------------------------------------
# Analysis endpoints carry the structure into the AI prompt
# ----------------------------------------------------------------------


def test_screenshot_endpoint_sends_structure_to_the_ai(client):
    test_client, provider = client
    payload = json.dumps(
        {"symbol": "EUR/USD", "timeframe": "15M", "candles": _s1_dicts()}
    )
    resp = test_client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={"candles_json": payload},
    )
    assert resp.status_code == 200, resp.text
    assert provider.last_prompt is not None
    assert "MEASURED MARKET STRUCTURE" in provider.last_prompt
    assert "0.618 at 1.08834" in provider.last_prompt
    assert "BOS BUY at 1.0905 (bar 9)" in provider.last_prompt
    body = resp.json()
    assert body["structure"] is not None
    assert body["structure"]["bias"] == "bullish"
    assert body["structure"]["fibonacci"]["anchor"]["from"] == 1.087


def test_screenshot_endpoint_without_candles_has_no_structure(client):
    test_client, provider = client
    resp = test_client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
    )
    assert resp.status_code == 200, resp.text
    assert provider.last_prompt is not None
    assert "MEASURED MARKET STRUCTURE" not in provider.last_prompt
    assert resp.json()["structure"] is None


def test_screenshot_endpoint_malformed_candles_is_422(client):
    test_client, provider = client
    resp = test_client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={"candles_json": "{not json"},
    )
    assert resp.status_code == 422, resp.text
    # The provider was never called for a malformed payload.
    assert provider.last_prompt is None
    resp = test_client.post(
        "/analysis/screenshot",
        files={"file": ("chart.png", PNG_1X1, "image/png")},
        data={"candles_json": json.dumps({"candles": _s1_dicts()[:2]})},
    )
    assert resp.status_code == 422, resp.text
    assert provider.last_prompt is None


def test_multi_timeframe_endpoint_sends_structure_to_the_ai(client):
    test_client, provider = client
    payload = json.dumps(
        {"symbol": "EUR/USD", "timeframe": "15M", "candles": _s1_dicts()}
    )
    # The default plan lists 15M then 5M, so those are the frames
    # the endpoint will accept; the live frame is 15M.
    resp = test_client.post(
        "/analysis/multi-timeframe",
        files=[
            ("files", ("m15.png", PNG_1X1, "image/png")),
            ("files", ("m5.png", PNG_1X1, "image/png")),
        ],
        data={
            "timeframes": ["15M", "5M"],
            "age_seconds": ["0", "30"],
            "live_timeframe": "15M",
            "candles_json": payload,
        },
    )
    assert resp.status_code == 200, resp.text
    assert provider.last_prompt is not None
    assert "MEASURED MARKET STRUCTURE" in provider.last_prompt
    assert resp.json()["structure"] is not None
    assert resp.json()["structure"]["bias"] == "bullish"
