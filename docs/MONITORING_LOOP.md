# Monitoring Loop

The assistant does not give one answer and stop. It instructs the
trader through the whole life of a setup: wait for it, confirm it,
enter it, manage it, exit it.

Since Phase R3 the loop is driven server-side by the session worker
(`docs/SESSION_WORKER.md`), not by a browser timer: sessions advance
tab-closed from server candles, events stream over SSE with a
polling fallback, and frames arrive through the idempotent
`POST /monitoring/sessions/{id}/frame` (the old tick route is a
deprecated wrapper). Honest limits: with no feed configured the
worker records `waiting_no_feed` and fabricates nothing (current
production state), and on Render free the worker pauses while the
instance sleeps after ~15 minutes idle.

## States

```text
        ┌────────────────────────────────────────────────┐
        │                                                ▼
   IDLE ──► WATCHING ──► WAITING ──► CONFIRMATION ──► IN_TRADE ──► MANAGING ──► EXITED
        ▲                  │  ▲                         │            │  ▲
        │                  │  │                         │            │  │
        └──────────────────┘  └──── invalidation ───────┘            │
                                  (back to WATCHING)          new setup │
                                                                        └──── (loop)
```

| State | Meaning | What the AI does |
| --- | --- | --- |
| `IDLE` | No session active. No chart being watched. | Waits for the trader to start a session and pick a plan. |
| `WATCHING` | Session active, no setup forming. | Samples frames / candles. Reports bias and key levels only. No instruction to trade. |
| `WAITING` | A setup is forming but conditions are only partial. | **Tells the trader to wait**, names the missing condition(s), and keeps monitoring. This is the most common state, and the most important one. |
| `CONFIRMATION` | All entry conditions met and the risk engine approves the levels. | Issues the instruction: **BUY** or **SELL**, with entry, stop loss, take profit, position size and risk-to-reward. |
| `IN_TRADE` | The trader has entered (confirmed by the trader or by the feed). | Switches to management mode. Sets the invalidation watch. |
| `MANAGING` | Trade is open. | Keeps monitoring and instructs: **hold**, **move the stop loss** (e.g. to breakeven after a structure shift), **take partial profit** (e.g. at the first target), **exit** (invalidation hit, or the plan's exit rule). Never moves a stop loss further away from the entry. |
| `EXITED` | Trade closed — by target, by stop loss, or by instruction. | Logs the outcome in R to the journal, updates the performance dashboard, and returns to `WATCHING` for the next setup. |

## Transitions

- `WATCHING → WAITING`: a setup from the trader's plan starts forming
  (e.g. price approaching a zone, liquidity building above/below).
- `WAITING → CONFIRMATION`: every entry condition is satisfied **and**
  the risk engine returns valid levels (RR ≥ plan minimum, SL beyond
  invalidation, risk ≤ plan maximum).
- `WAITING → WATCHING`: the forming setup is invalidated (e.g. price
  closes through the zone, liquidity sweep fails to produce a shift).
  The AI says so plainly and stops watching that setup.
- `CONFIRMATION → IN_TRADE`: the trader confirms entry, or the feed
  shows a position opened at the instructed levels.
- `CONFIRMATION → WATCHING`: the trader declines, or the entry window
  expires (price runs away, levels no longer valid). No chasing.
- `IN_TRADE → MANAGING`: continuous once the trade is open.
- `MANAGING → EXITED`: target hit, stop loss hit, or exit instructed
  (invalidation, plan exit rule, trader's decision).
- Any state → `WATCHING`: session-level reset, e.g. daily trade limit
  reached (no new setups that day), or the trader pauses monitoring.

## The WAITING state, in detail

WAITING is where the assistant earns its keep. Most of the time, the
correct instruction is "wait". While WAITING, the AI must:

1. Say **what is missing** — e.g. "Liquidity has been swept, but there
   is no market structure shift yet. Waiting for the shift."
2. Say **what it is watching for** — the exact condition that would
   move the loop to CONFIRMATION.
3. Say **what would kill the setup** — the invalidation level and what
   happens if price crosses it.
4. Keep sampling on every new frame / candle close, and re-evaluate
   from scratch each time. A condition that was true can become false.
5. Never upgrade a partial setup to CONFIRMATION because the trader is
   impatient, because time has passed, or because the move "looks good".

## Veto rules — no-trade discipline

The loop refuses a setup (stays in WAITING, or returns to WATCHING)
when **any** of these is true:

- An entry condition from the plan is not satisfied.
- The vision observation contradicts the market-data feed.
- The stop loss is not beyond the invalidation point.
- The risk-to-reward is below the plan's minimum.
- The risk amount exceeds the plan's maximum account risk.
- The daily trade limit has been reached.
- The higher timeframe bias conflicts with the lower timeframe signal.
- The instrument or timeframe cannot be identified with confidence.
- The market is in a condition the plan excludes (e.g. high-impact
  news window, if the plan says so).

A veto always carries a **reason**, shown to the trader and written to
the journal. A vetoed setup is never silently re-presented as a new
opportunity.

## Instructions the AI may give while MANAGING

| Instruction | When |
| --- | --- |
| Hold | Trade is developing as planned; no plan rule has triggered. |
| Move stop loss to breakeven | Price has made a structure shift in the trade's favour (per the plan). |
| Move stop loss (trail) | Price has reached the plan's trail trigger; new SL sits beyond the latest structure. |
| Take partial profit | Price reached the plan's partial target (e.g. first target / 1:1). |
| Exit | Invalidation hit, plan exit rule triggered, or the setup's premise is gone. |

The AI must never:

- Move a stop loss further from the entry (increasing risk).
- Recommend adding to a losing trade.
- Recommend a new entry to "recover" a loss.
- Issue an instruction without naming the rule that triggered it.
