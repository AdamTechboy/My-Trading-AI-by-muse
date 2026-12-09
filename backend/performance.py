"""Performance metrics (Phase 6): pure functions, no I/O.

Every metric is computed ONLY from the trader's own logged trades —
closed journal entries with an outcome in R. Nothing is seeded,
simulated, or presented as a promise. Backtest trades are never
counted here (they live in the backtest store, not the journal, and
:func:`live_journal_trades` also filters out any entry whose source
is ``"backtest"``).

Definitions, written down so they can be challenged:

* **A trade counts** when its journal entry is closed and has an
  outcome in R. Open entries have no outcome yet and are not counted.
* **Win** = outcome > 0. **Loss** = outcome < 0. **Breakeven** =
  outcome == 0. A breakeven trade counts in the total but is neither
  a win nor a loss.
* **Win rate** = wins / total closed trades (breakeven trades count
  in the denominator — the conservative reading).
* **Max drawdown in R** = the largest peak-to-trough fall of the
  cumulative-R curve, as a positive magnitude. A curve that never
  falls from a peak has a drawdown of 0.
* **Max consecutive losses** = the longest run of losing trades in
  trade order.
* **Cumulative-R series** = one point per closed trade, in trade
  order (oldest first), each with the running total and the journal
  entry it came from.

No risk number is computed here. Outcomes in R arrive from the
journal (recorded by the risk engine at exit time); this module only
aggregates them.
"""

from __future__ import annotations

from datetime import datetime

# The only journal sources that count as live trading. Backtest
# trades live in the backtest store, never the journal — but an
# entry explicitly marked "backtest" is refused here as a second
# line of defence, and any other unknown source is refused too.
# Entries written before Phase 6 added the "source" field (Phase 5
# voice logs) are live trades, so a missing source counts as
# "voice_log". Paper broker closes ("broker_close") are live trades
# too: closing a paper position writes exactly one journal entry
# with that source, and it must be counted here. Feature 11 trades
# the trader took in their broker ("user_took_trade", closed in
# place) and closed themselves ("user_closed_trade", when no open
# entry existed) are live trades too — before Feature 12 they were
# journaled but invisible here, so the exact flow the co-pilot
# centres on produced no performance at all.
LIVE_SOURCES = frozenset(
    {
        "trade_plan_close",
        "monitoring_exit",
        "voice_log",
        "broker_close",
        "user_took_trade",
        "user_closed_trade",
    }
)


# Trading sessions, in UTC, for the by-session breakdown. Sessions
# overlap in reality (London and New York trade at the same time
# for hours); this mapping assigns each hour to exactly one named
# session so the breakdown is unambiguous. It is a reporting
# convention, not a market fact: Asian 00:00-08:00, London
# 08:00-13:00, New York 13:00-21:00, anything else Off-hours.
SESSION_WINDOWS = (
    ("Asian", 0, 8),
    ("London", 8, 13),
    ("New York", 13, 21),
    ("Off-hours", 21, 24),
)


def session_for_time(stamp: str | None) -> str:
    """The trading session in effect at an ISO timestamp (UTC).

    The hour is taken from the timestamp; an unparseable or missing
    timestamp is "Unknown", never guessed from the current time.
    """
    if not stamp:
        return "Unknown"
    try:
        when = datetime.fromisoformat(str(stamp).replace("Z", "+00:00"))
    except ValueError:
        return "Unknown"
    for name, start, end in SESSION_WINDOWS:
        if start <= when.hour < end:
            return name
    return "Unknown"


def live_journal_trades(entries: list[dict]) -> list[dict]:
    """Closed journal entries with an outcome, live trades only.

    Backtest trades (``source == "backtest"``) are never live
    performance, and open entries have no outcome yet — both are
    excluded. Entries are returned oldest first (trade order).
    """
    trades = [
        e
        for e in entries
        if e.get("status") == "closed"
        and e.get("outcome_r") is not None
        and (e.get("source") or "voice_log") in LIVE_SOURCES
    ]
    return sorted(trades, key=lambda e: e.get("created_at", ""))


def _round(value: float) -> float:
    return round(float(value), 2)


def _breakdown(trades: list[dict], key: str) -> dict[str, dict]:
    """Per-key aggregates (strategy or instrument)."""
    groups: dict[str, list[dict]] = {}
    for trade in trades:
        name = trade.get(key) or "Unknown"
        groups.setdefault(str(name), []).append(trade)
    out: dict[str, dict] = {}
    for name in sorted(groups):
        group = groups[name]
        wins = sum(1 for t in group if t["outcome_r"] > 0)
        losses = sum(1 for t in group if t["outcome_r"] < 0)
        total_r = sum(t["outcome_r"] for t in group)
        out[name] = {
            "trades": len(group),
            "wins": wins,
            "losses": losses,
            "win_rate": round(wins / len(group), 4) if group else 0.0,
            "total_r": _round(total_r),
            "average_r": _round(total_r / len(group)) if group else 0.0,
        }
    return out


def compute_metrics(trades: list[dict]) -> dict:
    """Metrics for one list of closed trades (each with outcome_r).

    ``trades`` must already be in trade order (oldest first) — the
    cumulative-R curve and the drawdown depend on order. Returns the
    metrics dict (no note, no open-trade count — see
    :func:`performance_summary` for the full dashboard payload).
    """
    ordered = sorted(trades, key=lambda t: t.get("created_at", ""))
    # The session is stored on the entry at write time (Feature 12);
    # older entries predate the field, so derive it from the entry's
    # timestamp instead of dropping them from the breakdown. The
    # copies keep the caller's dicts untouched.
    ordered = [
        {
            **t,
            "session": t.get("session")
            or session_for_time(t.get("created_at")),
        }
        for t in ordered
    ]
    outcomes = [float(t["outcome_r"]) for t in ordered]

    total = len(outcomes)
    wins = sum(1 for r in outcomes if r > 0)
    losses = sum(1 for r in outcomes if r < 0)
    breakeven = total - wins - losses
    total_r = sum(outcomes)
    win_values = [r for r in outcomes if r > 0]
    loss_values = [r for r in outcomes if r < 0]

    cumulative: list[dict] = []
    running = 0.0
    peak = 0.0
    max_drawdown = 0.0
    for index, trade in enumerate(ordered, start=1):
        running += float(trade["outcome_r"])
        running = round(running, 2)
        peak = max(peak, running)
        max_drawdown = max(max_drawdown, peak - running)
        cumulative.append(
            {
                "trade": index,
                "cumulative_r": running,
                "journal_entry_id": trade.get("id"),
            }
        )

    max_consecutive_losses = 0
    run = 0
    for r in outcomes:
        if r < 0:
            run += 1
            max_consecutive_losses = max(max_consecutive_losses, run)
        else:
            run = 0

    return {
        "total_trades": total,
        "wins": wins,
        "losses": losses,
        "breakeven": breakeven,
        "win_rate": round(wins / total, 4) if total else 0.0,
        "total_r": _round(total_r),
        "average_r": _round(total_r / total) if total else 0.0,
        "average_win_r": (
            _round(sum(win_values) / len(win_values)) if win_values else 0.0
        ),
        "average_loss_r": (
            _round(sum(loss_values) / len(loss_values))
            if loss_values
            else 0.0
        ),
        "max_drawdown_r": _round(max_drawdown),
        "max_consecutive_losses": max_consecutive_losses,
        "cumulative_r": cumulative,
        "by_strategy": _breakdown(ordered, "strategy_name"),
        "by_instrument": _breakdown(ordered, "instrument"),
        "by_session": _breakdown(ordered, "session"),
    }


def performance_summary(entries: list[dict]) -> dict:
    """The full dashboard payload for GET /performance.

    ``entries`` is the whole journal (any source, any status). Only
    closed live trades feed the metrics; everything else is counted
    separately so the trader can see what was left out and why.
    """
    trades = live_journal_trades(entries)
    metrics = compute_metrics(trades)
    open_trades = sum(1 for e in entries if e.get("status") == "open")
    return {
        **metrics,
        "open_trades": open_trades,
        "note": (
            "No trades logged yet — performance is computed only from "
            "your own closed journal entries."
            if not trades
            else (
                "Computed only from your own closed journal entries. "
                "Backtest results are never counted here, and nothing "
                "here is a promise about future results."
            )
        ),
    }
