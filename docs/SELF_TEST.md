# Provider self-test (Step 7)

One real analysis call on a **synthetic sample chart** through the
configured primary provider, showing verdict, latency and estimated
cost. It proves the pipeline end to end — key + model env vars,
image accepted, structured tool-call answer parsed, spend tracked.
The verdict is on synthetic data: **pipeline proof only, never a
live signal, never traded on.** Nothing is journalled,
scorecard-captured or turned into a trade plan.

## Two ways to run it

1. **In the app:** Settings → "Provider self-test" (collapsed
   card at the bottom) → **Run self-test**. Auth-gated like every
   API route (`POST /analysis/self-test`).
2. **CLI** (Render shell or local, env vars set — the backend does
   not auto-load `.env`, export them first):

   ```bash
   cd backend
   python scripts/selftest.py
   ```

   Exit codes: `0` success · `2` unconfigured (names the exact
   missing env var, no call made) · `3` blocked by
   `AI_DAILY_COST_CAP` (no call made) · `4` provider error ·
   `5` unreadable structured verdict. The model name (from env) is
   printed — it is not a secret and knowing which model answered is
   the point; keys are never printed.

## The sample chart

Deterministic fixture candles (abstract units, not a real
instrument) rendered in code as a 960×540 PNG with pure stdlib —
no binary asset in the repo, no new dependency, same bytes every
run (`backend/selftest.py: render_sample_chart_png`). The image
itself is banner-labelled "SYNTHETIC SAMPLE CHART - NOT A LIVE
SIGNAL", and the prompt tells the model the same.

## Money and safety rules

- **Cost cap respected:** `AI_DAILY_COST_CAP` is checked *before*
  the call with the Step 4 mechanism; a blocked self-test makes no
  call (HTTP 429 / CLI exit 3). A diagnostic that bypassed the cap
  would be a hole in the cap.
- **Tracked like a real call:** recorded in the daily spend counter
  with `role="self-test"`, counts against today's spend. Cost is
  an estimate, never the provider's exact bill.
- **Primary provider only**, even when `ANALYSIS_SECOND_PROVIDER`
  is configured: a second opinion on a synthetic chart would
  double the cost to confirm a verdict nobody may trade on. The
  ensemble still applies to real ENTER/GET_READY proposals.
- **Rate limit stricter than analysis:** 3/minute default
  (`SELF_TEST_RATE_LIMIT_PER_MINUTE`), because each run spends
  real API credit and there is no legitimate burst.
- **Kill switch does not block it:** the switch blocks new-entry
  instructions; this verdict never becomes an instruction, and
  verifying the provider while trading is stopped is the point of
  a diagnostic. The response reports the kill-switch state so it
  is never hidden.
- **Unconfigured is honest:** HTTP 503 / CLI exit 2 naming the
  exact missing variable (e.g. `OPENAI_VISION_MODEL` — required
  since Step 4, no hard-coded fallback), distinct from a provider
  error (502 / exit 4) and an unreadable verdict (502 / exit 5).

## Live verification — what actually happened (20 Dec 2026)

Production env is set and the self-test ran live: it reached OpenAI
and failed HTTP 429 `credit_balance_exhausted` ("You have no
credits remaining"). That proved auth, database, pipeline and spend
recording; analysis completion is blocked on OpenAI credits.
`AI_DAILY_COST_CAP` is not yet set on Render — set it before the
next run once credits are added. The plan-survives-redeploy demo
below was confirmed by the owner on 20 Dec 2026 (R0 evidence); it
is kept as a repeatable check, not a pending task.

## Live verification checklist (repeatable)

These are the exact checks that close the "built and mock-tested,
never run live" items. Never paste keys into chat or commit them;
set them in the Render dashboard (or `backend/.env` locally,
exported before starting the backend).

### AI provider (primary, then second opinion)

```bash
cd backend
python scripts/selftest.py
# expect: exit 0, verdict + latency + estimated cost printed
```

Then upload a real chart screenshot in the cockpit Analyse segment and record
the verdict/checklist/levels (closes the Feature 3/4 open items).
For the second opinion: set `ANTHROPIC_API_KEY`, `ANTHROPIC_MODEL`,
`ANALYSIS_PRIMARY_PROVIDER`, `ANALYSIS_SECOND_PROVIDER` and
`AI_DAILY_COST_CAP`, run a real analysis that proposes ENTER, and
confirm both readings + the spend counter (cockpit Live segment / Settings). See
`docs/MULTI_MODEL.md`.

### OANDA practice feed

Full checklist in `backend/README.md` ("Live-practice verification
checklist"). Short form, from `backend/` with env loaded:

```bash
python3 -c "from feed import get_oanda_feed; q = get_oanda_feed().latest_price('EUR/USD'); print(q.bid, q.price, q.ask, q.label)"
python3 -c "from feed import get_oanda_feed; f = get_oanda_feed(); print(f.recent_candles('EUR/USD', '15M', 3))"
curl -s -b cookies.txt "http://localhost:8000/feed/status"
```

### News calendar

Needs a paid key (neither free tier includes the calendar — see
`docs/NEWS_CALENDAR.md`). After setting `CALENDAR_PROVIDER=fmp` +
`CALENDAR_API_KEY`:

```bash
curl -s -b cookies.txt "http://localhost:8000/news/events?instrument=EUR/USD"
# expect: status ok/blackout with real events; check one event
# time against the provider
```

Until then the guard fails closed unless the plan sets
`news_filter=off` (per-plan setting in the plan editor — apply it
on the deployed plan once production is running).

### No data loss on restart (production demo)

1. Log in to the deployed app; create a plan (Plans) and a
   journal entry (or note an existing plan/journal entry id).
2. Redeploy/restart the Render backend service.
3. Log in again: the plan and journal entry must still be there,
   the AI spend counter (cockpit Live segment / Settings) must not have reset, and
   the kill-switch state must be unchanged.

What is already proven without production: repository round-trip
and reload-from-repository tests for plans, journal, AI usage and
kill switch (`backend/test_postgres_storage.py`,
`test_multimodel.py`, `test_step6_hardening.py`), the same tests
against live Postgres when `TEST_DATABASE_URL` is set (they skip
honestly without it), and Step 1's verification against local
Postgres 16 (10 Dec 2026). The Render demo above is the remaining
production proof; it needs `DATABASE_URL` set first.
