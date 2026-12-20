# Data-first analysis (Phase R4, 20 Dec 2026)

Vision no longer leads. The order of truth, enforced in code for
every entry point (screenshot, multi-timeframe, session frame,
server worker — all through `analysis.finalise_structured`):

1. **Candles + structure-engine facts** — `backend/data_first.py`
   `build_fact_layer`: source (MT5 bridge / OANDA / simulated
   labelled by the worker), symbol, timeframe, candle count,
   candles start/end, freshness vs the screenshot timestamp,
   current price, ATR(14), bias, swing bias, last BOS/CHoCH,
   dealing range + premium/discount, measured candle high/low,
   swings, FVGs, order blocks, liquidity pools, sweeps, fib.
2. **News + risk facts** — calendar state, kill switch, trades
   today, daily net R vs limit, AI daily cost cap, recorded in
   the fact layer and enforced by the existing guards.
3. **AI chart reading** — validated against (1) in
   `validate_against_facts`; the prompt states measured facts are
   ground truth and the schema carries additive
   `fact_disagreements` for the model to report disagreement.
4. **Second-model agreement** — ensemble, downgrade-only,
   unchanged; it only runs when the data-first + guarded status
   still proposes ENTER/GET_READY.
5. **Hard guards** — final veto, unchanged (kill switch still
   STOP_TRADING even when a conflict also fired).

## Material conflicts => WAIT, both readings shown

Any of these downgrades ENTER/GET_READY to WAIT (management of an
open trade only warns — never abandons a position), with
`data_first.conflicts`, `engine_reading` and `ai_reading` in the
response/record and side by side in the UI:

- Direction against measured bias (BUY vs bearish, SELL vs bullish).
- Claimed BOS / CHoCH-MSS / FVG / order block / liquidity sweep
  (narrative, passed checklist, or drawn zone) the engine does not
  measure in the closed candles. An MSS claim is satisfied by any
  measured break (engine labels continuation BOS, first
  against-trend break CHoCH).
- Drawn order-block/FVG level not within **0.25 x ATR** (the
  ensemble tolerance scale) of a measured zone.
- ENTER entry further than **1.0 x ATR** from last closed price.
- Entry/stop further than **3 x ATR** outside the measured candle
  range; target further than **6 x ATR** (targets legitimately sit
  beyond the range at 1:2).
- Unreadable/missing entry, stop or target on an ENTER proposal.
- Candles stale against the screenshot/frame timestamp: last
  closed candle opened more than **2 timeframe intervals** before
  it (or ends after it). Without a timestamp, freshness is
  `unknown` — wall-clock age alone never blocks, because weekends
  and holidays make old candles correct.
- Symbol or timeframe mismatch between the AI read and the candles
  (normalised: EURUSD = EUR/USD, M15 = 15M).
- The model itself reporting `fact_disagreements`.

## Non-blocking notes (calibration)

Recorded in `data_first.notes`, never a WAIT by themselves, so the
system does not WAIT on everything: neutral measured bias, lagging
swing bias against the proposal (break-driven bias leads), BUY in
premium / SELL in discount (continuation entries exist),
support/resistance not near a measured swing on this timeframe
(may be a higher-timeframe level).

## Screenshot-only mode

No candle source => `mode: screenshot_only`, `reliability: lower`,
banner **"Screenshot-only — lower reliability"** on Analyse,
Monitoring frame results and the worker card, never styled as
data-backed. ENTER stands only when the stricter checklist passes
in full: every plan entry condition passed **with evidence**, no
excluded condition present, complete readable levels including
invalidation, nothing in `waiting_for`, no warnings, reported
timeframe bias aligned. Missing soft items (waiting/warnings/bias)
downgrade to GET_READY; missing conditions/levels downgrade to
WAIT; missing items are named in the response and UI.

## Response shape

Additive `data_first` on analysis responses and stored records:
mode, reliability, banner, order_of_truth, fact summary (source,
timeframe, candle count, freshness, price, ATR, bias, news, risk),
conflicts, notes, engine_reading, ai_reading, screenshot_checklist.
Scorecard capture shape unchanged; a conflicted ENTER is WAIT, so
nothing false is captured.

## Evidence

Backend `test_data_first.py` (27 tests): agreement enters, fact
layer shape, prompt ground-truth/screenshot-only, each conflict
case above, GET_READY downgrade, management warning, non-blocking
notes, guards final veto, screenshot-only pass/evidence/warning/
invalidation, HTTP banner + scorecard intact, worker path WAIT.
Full counts in `docs/FINAL_REPORT.md` Phase R4 section.

Not done: live proof needs feed keys (production feed/calendar
unconfigured) and OpenAI credits (429) — tests mock vision, no
live provider call was made, no data fabricated.
