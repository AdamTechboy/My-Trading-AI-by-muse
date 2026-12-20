# Scorecard — measured ENTER-call accuracy (Step 5)

Every final `ENTER_BUY` / `ENTER_SELL` call the app presents —
after the hard guards, the news guard and the multi-model
ensemble have had their say — is captured automatically, whether
or not the trader took it, and resolved later against subsequent
closed candles. A model proposal downgraded to WAIT was never
presented as an entry and is not scored.

This measured scorecard is the **only** definition of "higher
probability" the app displays. There is no predicted win rate
anywhere in the app, and the analysis prompt forbids the model
from stating one. (Journal performance and backtest win rates are
separate measured/historical figures over trades actually logged
or replayed — also never predictions.)

## What is captured at call time

Strategy keys the plan had selected + plan name/id, trading
session (UTC convention: Asian 00–08, London 08–13, New York
13–21, Off-hours otherwise), instrument, entry timeframe,
direction/status, entry / stop / TP1 / TP2, primary and second
provider+model, whether the second model agreed (`null` =
single-model), HTF and LTF bias and whether both aligned with
the call (`null` = unknown, never guessed), structure source,
analysis id, monitoring session id when present, timestamp, the
resolution timeframe (= entry timeframe) and the expiry window
snapshotted from `SCORECARD_EXPIRY_BARS` (default **100 bars**).

Persistence: the Step 1 Postgres store layer — `scorecard_calls`
collection/table (migration `002_scorecard.sql`), in-memory fake
in dev. One record per analysis; re-capture never double-counts.

## Resolution rules (deterministic code, `backend/scorecard.py`)

- **Fill assumption:** ENTER means "enter now" — filled at the
  stated entry at the call timestamp, the same assumption the
  monitoring loop makes on confirm. Not a pending limit/stop
  order. Spread, slippage and fees are **not** modelled
  (mid-price candles), so measured R is optimistic by roughly
  the spread.
- **Candles:** closed bars only, on the entry timeframe, opening
  at or after the call timestamp. The bar already forming at
  call time is excluded — it contains pre-call price action.
- **Management** mirrors the app: 50% partial at TP1, stop to
  breakeven from the next bar, then the Step 6 trailing stop
  behind confirmed LTF swings (shared `trailing.trailed_stop`,
  updated at bar close, effective next bar; `stop_path`
  recorded), remainder to TP2 or the trailed stop. One target
  only → TP1 is the full exit. `first_hit` records which of
  TP1 / TP2 / SL came first. See docs/HARDENING.md.
- **Same-bar ambiguity is pessimistic:** a bar touching both the
  stop and a target resolves stop-first (`sl`, or
  `tp1_then_stop` after a partial).
- **Gaps fill at the open:** opening beyond the stop exits at
  the open (worse than −1R); opening beyond a target fills that
  target at the open.
- **R** is against planned risk `|entry − stop|`: plain
  stop-out −1.0R; TP1-then-breakeven `0.5 × R(TP1)` (trailed: + `0.5 × R(trailed stop)`);
  TP2 `0.5 × R(TP1) + 0.5 × R(TP2)`; single-target TP1 `R(TP1)`.
  Time to resolution is recorded in bars and seconds (to the
  resolving bar's close).
- **Expiry:** no final outcome within the expiry window
  (default 100 eligible closed bars) → `expired`. A partial
  banked before expiry is recorded but not counted in
  expectancy.
- **No candles, no resolution:** OANDA unconfigured, bridge
  offline, history not reaching back to the call, or an
  unsupported timeframe leaves the call `unresolved` with the
  reason recorded. A resolution is never invented.

## When resolution runs

Both: on **Scorecard load** (`GET /scorecard` attempts OANDA
resolution first), on **monitoring tick** (unresolved calls for
the session's instrument, best-effort, never fails the tick),
and on demand via `POST /scorecard/resolve` — with no body it
uses OANDA candles fetched server-side (`candles_from`, from the
call timestamp, so old calls still resolve); with
`candles_json` it uses MT5 bridge candles the browser fetched
(the backend cannot reach the bridge). The Review route scorecard does
the bridge fetch automatically when a bridge URL is configured.
Bridge history counts as complete only when the payload starts
at or before the call.

## Reading the numbers

- **Hit** = TP1 reached before the stop (`tp1`, `tp2`,
  `tp1_then_stop`).
- **Denominator** for hit rate and expectancy = finally-resolved
  calls only. Expired and unresolved calls are counted and
  shown separately; they neither inflate nor deflate the rate.
- Every slice (strategy, session, instrument, model,
  second-model agreement, HTF/LTF alignment) shows sample size
  (resolved count), a Wilson 95% interval for the hit rate, and
  a **"too few to judge"** label under 30 resolved calls.
- Strategy slices count a call under every selected strategy,
  so they can sum to more than the overall count.
- A disagreed ENTER is downgraded to WAIT and never captured,
  so the second-model slice is agreed vs single-model by
  construction.
- Consecutive ENTER calls on the same setup (the monitor can
  repeat a call) each count as a call — the sample is calls
  presented, not distinct setups.

## API (additive)

- `GET /scorecard` — attempts OANDA resolution, returns
  `{overall, outcome_counts, by_strategy, by_session,
  by_instrument, by_model, by_second_model,
  by_htf_ltf_alignment, min_sample_for_judgement,
  default_expiry_bars, note, calls, resolution_attempt}`.
  Each group: `{calls, resolved, expired, unresolved, hits,
  hit_rate, hit_rate_wilson_95, expectancy_r, total_r,
  sample_size, too_few_to_judge, sample_label}` with
  `hit_rate`/`expectancy_r` null when nothing has resolved.
- `POST /scorecard/resolve` — body `{}` (OANDA) or
  `{"candles_json": "..."}` (MT5 bridge payload, same shape as
  analysis calls; malformed = 422). Returns the same payload.
- Analysis responses gain `scorecard_call_id` (the captured
  call's id on a final ENTER, else `null`). No existing field
  changed.

## Live status

Built and fixture-tested. `DATABASE_URL` is set in production
(20 Dec 2026, R0). Live resolution is still **unproven** until the
OANDA env vars (`OANDA_API_KEY`, `OANDA_ACCOUNT_ID`) are set on
Render — or the MT5 bridge is running locally — and a real ENTER
call has been seen to resolve in Review. OpenAI credits are also
exhausted (429, 20 Dec 2026), so no live ENTER can be produced
until credits are added and `AI_DAILY_COST_CAP` is set.
