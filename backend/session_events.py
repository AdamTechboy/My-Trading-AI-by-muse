"""Deterministic market-event detection for the session worker (R3).

The worker polls closed candles, runs the existing structure engine
(``structure.analyse_structure``) and diffs successive snapshots.
Every event here is measured from candles / calendar facts — never
from a model, never fabricated:

* liquidity sweep, BOS, CHoCH/MSS, FVG formed, order-block tapped —
  new entries in the structure engine's own output;
* FVG filled — an FVG present in the previous snapshot, absent now,
  AND the latest close through its far edge (the engine's own fill
  rule), so a sliding candle window cannot fake a fill;
* tick-volume spike — latest closed bar's volume z-score > 2 against
  the previous 50 bars. OANDA/MT5 volume is tick count, so the label
  is always "tick volume (broker)", never real traded volume. Bars
  without volume produce no event and say so in the worker status;
* ATR expansion — ATR(14) now >= 1.5x ATR(14) measured 14 bars ago
  (both from ``structure.compute_atr``);
* killzone start — entering a rulebook killzone window (New York
  time: London 02:00-05:00, NY AM 07:00-10:00, silver bullets
  03:00-04:00, 10:00-11:00, 14:00-15:00; see rulebook.py);
* news approaching — a high-impact (plan minimum) calendar event for
  the instrument's currencies starts within the plan's blackout
  window; sourced from the news guard's own upcoming list.

The first snapshot for a session is a baseline: it records state and
emits nothing, so starting the worker never fires a burst of stale
events (or a paid analysis) for structure that formed hours ago.

Qualifying events (worth one analysis, throttled by the worker):
sweep, BOS, CHoCH, FVG formed, order-block tapped, tick-volume
spike, ATR expansion. Informational only (recorded + pushed to the
browser, no AI spend): FVG filled, killzone start, news approaching
— context/risk facts; the news guard itself still blocks entries
through the shared state machine.
"""

from __future__ import annotations

import math
import statistics
from datetime import datetime, time, timezone
from zoneinfo import ZoneInfo

from feed import Candle
from structure import compute_atr

# Named thresholds (docs/SESSION_WORKER.md catalogue).
TICK_VOLUME_Z_THRESHOLD = 2.0
TICK_VOLUME_BASELINE_BARS = 50
ATR_EXPANSION_RATIO = 1.5
ATR_PERIOD = 14

QUALIFYING_EVENT_TYPES = frozenset(
    {
        "liquidity_sweep",
        "bos",
        "choch",
        "fvg_formed",
        "order_block_tapped",
        "tick_volume_spike",
        "atr_expansion",
    }
)

# Rulebook killzones, New York time (rulebook.py ICT section).
KILLZONES: tuple[tuple[str, time, time], ...] = (
    ("London killzone", time(2, 0), time(5, 0)),
    ("New York AM killzone", time(7, 0), time(10, 0)),
    ("Silver bullet 03:00-04:00 NY", time(3, 0), time(4, 0)),
    ("Silver bullet 10:00-11:00 NY", time(10, 0), time(11, 0)),
    ("Silver bullet 14:00-15:00 NY", time(14, 0), time(15, 0)),
)
_NEW_YORK = ZoneInfo("America/New_York")


def active_killzones(now: datetime) -> list[str]:
    """Killzone windows containing ``now`` (converted to NY time)."""
    ny = now.astimezone(_NEW_YORK).time()
    return [name for name, start, end in KILLZONES if start <= ny < end]


def tick_volume_spike(candles: list[Candle]) -> dict | None:
    """Z-score spike on the latest closed bar, or None.

    Needs the latest bar plus ``TICK_VOLUME_BASELINE_BARS`` prior
    bars, all carrying volume. Missing volume (simulated feed,
    some providers) returns None — no event is invented.
    """
    needed = TICK_VOLUME_BASELINE_BARS + 1
    if len(candles) < needed:
        return None
    window = candles[-needed:]
    volumes = [c.volume for c in window]
    if any(v is None for v in volumes):
        return None
    baseline = [float(v) for v in volumes[:-1]]
    latest = float(volumes[-1])
    mean = statistics.fmean(baseline)
    stdev = statistics.pstdev(baseline)
    if stdev <= 0:
        return None
    z_score = (latest - mean) / stdev
    if z_score <= TICK_VOLUME_Z_THRESHOLD:
        return None
    return {
        "volume": latest,
        "baseline_mean": round(mean, 2),
        "z_score": round(z_score, 2),
        "baseline_bars": TICK_VOLUME_BASELINE_BARS,
    }


def atr_expansion(candles: list[Candle]) -> dict | None:
    """ATR(14) expansion vs ATR(14) 14 bars ago, or None."""
    if len(candles) < ATR_PERIOD * 2:
        return None
    current = compute_atr(candles, ATR_PERIOD)
    previous = compute_atr(candles[:-ATR_PERIOD], ATR_PERIOD)
    if not current or not previous or previous <= 0:
        return None
    ratio = current / previous
    if ratio < ATR_EXPANSION_RATIO:
        return None
    return {
        "atr": current,
        "previous_atr": previous,
        "ratio": round(ratio, 2),
        "period": ATR_PERIOD,
    }


def _event(
    event_type: str,
    *,
    instrument: str,
    timeframe: str,
    at: str,
    price: float | None,
    reason: str,
    details: dict | None = None,
) -> dict:
    return {
        "type": event_type,
        "instrument": instrument,
        "timeframe": timeframe,
        "at": at,
        "price": price,
        "reason": reason,
        "qualifying": event_type in QUALIFYING_EVENT_TYPES,
        "details": details or {},
    }


def _sweep_key(item: dict) -> tuple:
    return (item.get("time"), item.get("level"), item.get("direction"))


def _structure_key(item: dict) -> tuple:
    return (
        item.get("time"),
        item.get("kind"),
        item.get("level"),
        item.get("direction"),
    )


def _fvg_key(item: dict) -> tuple:
    return (
        item.get("time"),
        item.get("direction"),
        item.get("low"),
        item.get("high"),
    )


def _ob_key(item: dict) -> tuple:
    return (
        item.get("time"),
        item.get("direction"),
        item.get("low"),
        item.get("high"),
    )


def detect_events(
    *,
    previous_structure: dict | None,
    structure: dict,
    candles: list[Candle],
    instrument: str,
    timeframe: str,
    now: datetime,
    previous_killzones: list[str] | None = None,
    news_upcoming: list[dict] | None = None,
    previous_news_keys: list[str] | None = None,
    news_approaching_minutes: int = 30,
) -> tuple[list[dict], dict]:
    """Diff two structure snapshots into events.

    Returns ``(events, baseline_state)`` where baseline_state carries
    the killzone/news keys to persist for the next diff. With
    ``previous_structure=None`` this is the baseline pass: no events.
    """
    at = now.astimezone(timezone.utc).isoformat()
    killzones_now = active_killzones(now)
    news_keys_now: list[str] = []
    approaching: list[dict] = []
    for item in news_upcoming or []:
        starts_raw = item.get("starts_at_utc") or item.get("starts_at")
        if not starts_raw:
            continue
        try:
            starts = datetime.fromisoformat(
                str(starts_raw).replace("Z", "+00:00")
            )
        except ValueError:
            continue
        if starts.tzinfo is None:
            starts = starts.replace(tzinfo=timezone.utc)
        minutes = (starts - now).total_seconds() / 60.0
        if 0 <= minutes <= news_approaching_minutes:
            key = f"{item.get('currency')} {item.get('name')} {starts_raw}"
            news_keys_now.append(key)
            approaching.append({**item, "_key": key, "_minutes": minutes})
    baseline_state = {
        "killzones": killzones_now,
        "news_keys": news_keys_now,
    }
    if previous_structure is None:
        return [], baseline_state

    events: list[dict] = []
    last_close = candles[-1].close if candles else None
    last_time = candles[-1].time if candles else at

    prev_sweeps = {_sweep_key(s) for s in previous_structure.get("sweeps", [])}
    for sweep in structure.get("sweeps", []):
        if _sweep_key(sweep) in prev_sweeps:
            continue
        direction = sweep.get("direction")
        events.append(
            _event(
                "liquidity_sweep",
                instrument=instrument,
                timeframe=timeframe,
                at=str(sweep.get("time") or at),
                price=sweep.get("level"),
                reason=(
                    f"Liquidity sweep {'of the lows (bullish)' if direction == 'BUY' else 'of the highs (bearish)'} "
                    f"at {sweep.get('level')} on {timeframe} — wick beyond "
                    "the swing, close back inside (structure engine)."
                ),
                details={"direction": direction, "level": sweep.get("level")},
            )
        )

    prev_breaks = {
        _structure_key(e) for e in previous_structure.get("bos_choch", [])
    }
    for item in structure.get("bos_choch", []):
        if _structure_key(item) in prev_breaks:
            continue
        kind = str(item.get("kind") or "").upper()
        if kind not in ("BOS", "CHOCH"):
            continue
        events.append(
            _event(
                "bos" if kind == "BOS" else "choch",
                instrument=instrument,
                timeframe=timeframe,
                at=str(item.get("time") or at),
                price=item.get("close"),
                reason=(
                    f"{'BOS' if kind == 'BOS' else 'CHoCH/MSS'} "
                    f"{item.get('direction')} on {timeframe}: body close "
                    f"{item.get('close')} beyond swing level "
                    f"{item.get('level')} (structure engine)."
                ),
                details={
                    "direction": item.get("direction"),
                    "level": item.get("level"),
                    "close": item.get("close"),
                },
            )
        )

    prev_fvgs = {
        _fvg_key(f): f for f in previous_structure.get("fair_value_gaps", [])
    }
    now_fvgs = {
        _fvg_key(f): f for f in structure.get("fair_value_gaps", [])
    }
    for key, fvg in now_fvgs.items():
        if key in prev_fvgs:
            continue
        events.append(
            _event(
                "fvg_formed",
                instrument=instrument,
                timeframe=timeframe,
                at=str(fvg.get("time") or at),
                price=fvg.get("ce"),
                reason=(
                    f"{str(fvg.get('direction')).capitalize()} fair value "
                    f"gap formed on {timeframe}: {fvg.get('low')}–"
                    f"{fvg.get('high')}, consequent encroachment "
                    f"{fvg.get('ce')} (structure engine)."
                ),
                details={
                    "direction": fvg.get("direction"),
                    "low": fvg.get("low"),
                    "high": fvg.get("high"),
                    "ce": fvg.get("ce"),
                },
            )
        )
    for key, fvg in prev_fvgs.items():
        if key in now_fvgs or last_close is None:
            continue
        # Engine fill rule: close through the far edge. Without it
        # the FVG merely left the candle window — not a fill.
        filled = (
            fvg.get("direction") == "bullish" and last_close < fvg.get("low", math.inf)
        ) or (
            fvg.get("direction") == "bearish" and last_close > fvg.get("high", -math.inf)
        )
        if not filled:
            continue
        events.append(
            _event(
                "fvg_filled",
                instrument=instrument,
                timeframe=timeframe,
                at=str(last_time),
                price=last_close,
                reason=(
                    f"{str(fvg.get('direction')).capitalize()} fair value "
                    f"gap {fvg.get('low')}–{fvg.get('high')} filled on "
                    f"{timeframe}: close {last_close} through the far "
                    "edge (structure engine)."
                ),
                details={
                    "direction": fvg.get("direction"),
                    "low": fvg.get("low"),
                    "high": fvg.get("high"),
                },
            )
        )

    # The engine can emit duplicate zones (same candle, several
    # displacements); aggregate touches per zone so identical
    # snapshots never re-fire a tap.
    def _ob_touches(items):
        grouped: dict[tuple, dict] = {}
        for item in items:
            key = _ob_key(item)
            if key not in grouped or int(item.get("touches") or 0) > int(
                grouped[key].get("touches") or 0
            ):
                grouped[key] = item
        return grouped

    prev_obs = _ob_touches(previous_structure.get("order_blocks", []))
    for ob in _ob_touches(structure.get("order_blocks", [])).values():
        previous = prev_obs.get(_ob_key(ob))
        if previous is None:
            continue  # newly formed OB is not a tap
        if int(ob.get("touches") or 0) <= int(previous.get("touches") or 0):
            continue
        events.append(
            _event(
                "order_block_tapped",
                instrument=instrument,
                timeframe=timeframe,
                at=str(last_time),
                price=last_close,
                reason=(
                    f"{str(ob.get('direction')).capitalize()} order block "
                    f"{ob.get('low')}–{ob.get('high')} tapped on "
                    f"{timeframe} (touch {ob.get('touches')}, structure "
                    "engine)."
                ),
                details={
                    "direction": ob.get("direction"),
                    "low": ob.get("low"),
                    "high": ob.get("high"),
                    "touches": ob.get("touches"),
                },
            )
        )

    # Candle-statistic detectors fire on the latest closed bar only;
    # the worker dedupes by bar time so a spike is one event, not one
    # per poll while the same bar is latest.
    spike = tick_volume_spike(candles)
    if spike is not None:
        events.append(
            _event(
                "tick_volume_spike",
                instrument=instrument,
                timeframe=timeframe,
                at=str(last_time),
                price=last_close,
                reason=(
                    f"Tick volume (broker) spike on {timeframe}: "
                    f"{spike['volume']:.0f} vs {spike['baseline_bars']}-bar "
                    f"mean {spike['baseline_mean']:.0f} "
                    f"(z-score {spike['z_score']}, threshold "
                    f">{TICK_VOLUME_Z_THRESHOLD}). Tick count, not traded "
                    "volume."
                ),
                details={**spike, "label": "tick volume (broker)"},
            )
        )

    expansion = atr_expansion(candles)
    if expansion is not None:
        events.append(
            _event(
                "atr_expansion",
                instrument=instrument,
                timeframe=timeframe,
                at=str(last_time),
                price=last_close,
                reason=(
                    f"ATR expansion on {timeframe}: ATR({ATR_PERIOD}) "
                    f"{expansion['atr']:.5f} is {expansion['ratio']}x the "
                    f"ATR {ATR_PERIOD} bars ago "
                    f"({expansion['previous_atr']:.5f}); threshold "
                    f">={ATR_EXPANSION_RATIO}x."
                ),
                details=expansion,
            )
        )

    for name in killzones_now:
        if name in (previous_killzones or []):
            continue
        events.append(
            _event(
                "killzone_start",
                instrument=instrument,
                timeframe=timeframe,
                at=at,
                price=last_close,
                reason=f"{name} started (New York time, rulebook killzone).",
                details={"killzone": name},
            )
        )

    for item in approaching:
        if item["_key"] in (previous_news_keys or []):
            continue
        events.append(
            _event(
                "news_approaching",
                instrument=instrument,
                timeframe=timeframe,
                at=at,
                price=last_close,
                reason=(
                    f"News approaching: {item.get('currency')} "
                    f"{item.get('name')} ({item.get('impact')} impact) in "
                    f"{item['_minutes']:.0f} minutes — inside the plan's "
                    f"{news_approaching_minutes}-minute blackout window. "
                    "The news guard blocks new entries in the blackout."
                ),
                details={
                    "currency": item.get("currency"),
                    "name": item.get("name"),
                    "impact": item.get("impact"),
                    "starts_at_utc": item.get("starts_at_utc"),
                    "minutes_until": round(item["_minutes"], 1),
                },
            )
        )

    return events, baseline_state
