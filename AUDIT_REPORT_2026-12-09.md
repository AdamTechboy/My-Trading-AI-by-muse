# My Trading AI by Muse — Technical Audit and Knowledge-Transfer Report

> **HISTORICAL SNAPSHOT — 9 Dec 2026, superseded.** Everything below describes the system as audited that day (no auth, JSON stores, paper-order execution, 160 tests). None of it is current. Current system: docs/ARCHITECTURE.md; final state: docs/FINAL_REPORT.md.


**Date:** 9 December 2026
**Auditor:** Muse (read-only investigation)
**Repository:** https://github.com/AdamTechboy/My-Trading-AI-by-muse (branch `main`)
**Local source examined:** `/home/hatch/workspace/trading-ai/`
**Production URLs examined:** https://my-trading-ai-by-muse-adamtechboy.vercel.app (frontend), https://my-trading-ai-by-muse.onrender.com (backend), [supabase project url removed in R7] (Supabase)

## Audit basis and limits

- This audit was conducted read-only. Nothing was modified, deleted, deployed or committed. No push to GitHub was made. No secret value was printed, copied or stored anywhere; only variable names and configured/not-configured status are reported.
- The local copy was read file by file (all of `backend/`, `frontend/`, `supabase/`, `docs/`). The remote repository was checked with read-only GitHub API calls. Live production endpoints were checked with read-only HTTP GETs only.
- **Remote/local drift found:** the remote head is `243bca6` ("Fix CORS preflight methods for deployed frontend", 9 Dec 2026 08:50 UTC). The local tree matches the previous commit `63d6754` ("Phase 7: broker integration"). A diff of remote vs local `backend/main.py` shows exactly one changed line: `allow_methods=["GET", "POST", "PUT", "DELETE"]` (local) vs `allow_methods=["*"]` (remote head). The local directory is not a git checkout (no `.git` directory), so local branch/commit state could not be verified with git.
- **Test run performed by the auditor:** `python3 -m pytest backend/ -q` using the project venv (`backend/.venv/bin/python`): **160 passed, 1 warning** (a pre-existing anyio deprecation warning). Runtime directory `backend/data/runtime/` was empty before and after the run.
- Items marked **Not verified** are things that could not be established from source, tests, or public HTTP checks (notably: environment variables set in the Render/Vercel dashboards, the health of the Vercel build behind its login gate, and any live-provider behaviour).

---

## 1. PROJECT OVERVIEW

### What is My Trading AI by Muse?

My Trading AI by Muse is a personal AI trading assistant, built as a full-stack web application. The trader saves a structured trading plan (their own rules), uploads a chart screenshot or runs a monitoring session, and the system analyses the market against that plan and returns a verdict — BUY, SELL, or NO TRADE — with the reasoning and the risk numbers. After a verdict it keeps monitoring: waiting for confirmation, then managing an open trade with ongoing instructions (hold, move stop loss, take partial profit, exit). It also has voice interaction, a trade journal, a performance dashboard, a backtesting engine, and broker integration with paper trading. See `README.md` and `docs/ARCHITECTURE.md`.

### What problem does it solve?

Retail traders, particularly discretionary traders using ICT/SMC-style concepts (liquidity sweeps, market structure shifts, order blocks, fair value gaps), struggle with discipline: taking trades that do not meet their own rules, risking inconsistent amounts, and managing open trades emotionally. The product's answer is to make the trader's own rules machine-enforceable: the rules are stored as structured data, every setup is checked against them, all risk numbers are computed by deterministic code that can veto a setup, and the monitoring loop says "wait" most of the time rather than manufacturing trades.

### Who is it designed for?

A single retail trader (the owner-operator, "Techboy") in the first instance, trading forex (EUR/USD is the worked example throughout) on TradingView or MT5, using scalping-style plans (15M/5M timeframes in the default plan). The product scope as written in `docs/ARCHITECTURE.md` and `README.md` aspires to a public SaaS sold to retail traders, but the implementation as audited is single-user: there is no authentication, no multi-user support, and no billing. See sections 3, 9 and 12.

### What is its intended workflow?

1. The trader creates and activates a plan on the Strategy tab (`frontend/components/StrategyTab.tsx`, `POST /strategies`).
2. The trader uploads a chart screenshot on the Analyse tab (`POST /analysis/screenshot`) or starts a monitoring session (`POST /monitoring/sessions`).
3. A vision model reads the chart against the active plan's rules; the deterministic risk engine validates the levels (`backend/risk_engine.py`, `calculate_trade`). A vetoed setup can never become a trade.
4. An approved analysis can become an executable trade plan (`POST /trade-plans`) with deterministic management rules (breakeven at +1R, 50% partial at TP1). **Correction (addendum):** the "trailing after TP1" rule exists only as text in `derive_management_rules` (`backend/trade_plans.py:44`); no code ever moves the stop loss beyond entry after TP1 — the only stop-loss move implemented is to breakeven.
5. The monitoring loop (`backend/monitoring.py`) watches the setup through its state machine and issues instructions; confirming an entry can optionally place a paper order (`backend/execution.py`, `backend/broker.py`).
6. Closing a trade writes one journal entry with the outcome in R; performance metrics are computed only from those logged trades (`GET /performance`).
7. Plans can be tested against history with the backtesting engine (`POST /backtests`), and the trader can talk to the assistant by voice (`frontend/components/VoiceTab.tsx`).

### What makes it different from a conventional trading dashboard?

- **Rules are data, not vibes.** The plan is a structured record (`backend/models.py`, `TradingPlan`; `backend/strategy_schema.json`); verdicts are produced by checking the plan's rules, not by a generic signal.
- **Deterministic risk engine.** Position size, stop loss, take profit, account risk and risk-to-reward are computed by pure arithmetic in `backend/risk_engine.py`. The AI model never invents a risk figure, and the engine's veto always wins over the model.
- **No-trade discipline as a feature.** The monitoring loop's WAITING state is explicitly the most common and most important state (`docs/MONITORING_LOOP.md`); the system is designed to say "wait" and to refuse setups.
- **Honest failure modes.** Missing provider keys produce HTTP 503 with a plain message, never a fabricated analysis, transcript, price or fill. Simulated data is labelled simulated everywhere.
- **Paper by default.** Broker integration defaults to a deterministic paper broker; live execution requires credentials plus explicit enablement plus per-order confirmation.

---

## 2. COMPLETE FEATURE INVENTORY

Status key: **Working** (implemented and verified by tests or a live check) · **Partially working** (implemented but with a known gap) · **Broken** (implemented but failing) · **Mock/demo only** (simulated or placeholder behaviour) · **Not implemented** · **Not verified** (could not be established).

### 2.1 Strategy management and activation

- **What it does:** Create, read, update, delete and activate trading plans. One plan is active at a time; the active plan's rules drive analysis, risk enforcement and monitoring.
- **How it is supposed to work:** `frontend/components/StrategyTab.tsx` (404 lines) posts to `POST /strategies`, `GET /strategies`, `GET /strategies/active`, `PUT /strategies/{id}`, `DELETE /strategies/{id}`, `POST /strategies/{id}/activate`. Backend: `backend/main.py` lines 393–460, store `StrategyStore` (`backend/store.py:1016`), model `TradingPlan` (`backend/models.py`). A plan carries style, market, timeframes, strategy, entry conditions, excluded conditions, stop-loss rule, minimum RR, max account risk %, max trades/day. Deliberate rule: `minimum_rr` must be ≥ 1.0.
- **Status: Working.** Covered by `backend/test_strategies.py` (14 test functions) and the full suite (160 passed). The frontend form is fully wired, including an ACTIVE badge and delete confirmation.
- **Gap:** plans are single-user records with no owner field in the JSON store; the Supabase schema has a `user_id` column that the JSON store does not.

### 2.2 Chart screenshot analysis and computer vision

- **What it does:** The trader uploads a PNG/JPEG chart screenshot (max 10 MB); the vision model reads structure, zones, liquidity, order blocks and fair value gaps against the active plan, and returns BUY / SELL / NO TRADE with a per-rule checklist and engine-validated levels.
- **How it is supposed to work:** `frontend/components/AnalyseTab.tsx` → `POST /analysis/screenshot` (multipart, `backend/main.py:464`). `backend/analysis.py` builds the prompt from the active plan (`build_vision_prompt`, line 87), `backend/vision.py` calls an OpenAI-compatible `/chat/completions` endpoint (`OpenAICompatibleVisionProvider.analyse`, line 86) with model `OPENAI_VISION_MODEL` (default `gpt-4o`, `backend/vision.py:29`). The model must return strict JSON, parsed by `parse_vision_reading` into the Pydantic `VisionReading` model (`backend/analysis.py:136`); malformed output raises `VisionParseError` (HTTP 502). `evaluate_reading` (`backend/analysis.py:173`) checks the plan's entry and excluded conditions; proposed levels are then re-run through `risk_engine.calculate_trade`, and the engine veto always wins. Image bytes are never stored; only metadata is logged (`AnalysisStore`, `backend/store.py:63`).
- **Status: Partially working.** The pipeline, prompt construction, strict parsing, rule evaluation and engine veto are all implemented and tested (`backend/test_analysis.py`, 14 tests). **But no end-to-end analysis against a real vision provider has been run through the backend**: with no `OPENAI_API_KEY` the endpoint returns HTTP 503, and the real-provider path is exercised only through mock tests (`backend/vision_mock.py`, `MockVisionProvider`, used by tests only). The operator reports the OpenAI key was verified working on 8 Dec 2026 via a direct models-list call (100 models, including `gpt-4o`), but that verification did not go through the backend endpoint.
- **Files:** `backend/analysis.py`, `backend/vision.py`, `backend/vision_mock.py` (test-only), `frontend/components/AnalyseTab.tsx`.

### 2.3 Trading rules and risk management

- **What it does:** Every setup is checked against the active plan's rules, and every risk figure is computed by deterministic code.
- **How it is supposed to work:** `backend/risk_engine.py`: `validate_levels` (lines 99–113) vetoes geometrically impossible levels (SL/TP on the wrong side of entry for the direction); `calculate_trade` (lines 116–162) computes risk pips, reward pips, risk-to-reward, risk amount and position size in lots, and vetoes when RR is below the plan minimum or risk % exceeds the plan maximum. `POST /risk/calculate` (`backend/main.py:336`) accepts an optional `strategy_id`; when supplied, the named plan's minimum RR and maximum risk override the request values and the response names `strategy_enforced`.
- **Status: Working.** Covered by `backend/test_risk_engine.py` (9 tests) and `backend/test_strategies.py`. The worked example from the brief reproduces exactly (EUR/USD 1.08500 / 1.08300 / 1.08900 → 20 pips risk, 40 reward, RR 1:2, $100 risk, 0.50 lots on $10,000 at 1%).
- **Files:** `backend/risk_engine.py`, `frontend/components/RiskCalcTab.tsx`.

### 2.4 AI trading assistant

- **What it does:** The assistant is the monitoring loop plus grounded voice/text answers about what it is seeing, why there is no trade, and what it is waiting for. There is no free-form chat endpoint: the assistant's replies are generated from live state, not from an open-ended language-model conversation.
- **How it is supposed to work:** Voice commands are handled by `backend/voice_commands.py:handle_command` (line 442), which answers from a `VoiceContext` built from the live monitoring session, plan and risk numbers. Text instructions come from the monitoring loop's instruction log.
- **Status: Partially working.** The grounded command handler and the monitoring instruction log are implemented and tested. There is no general-purpose chat interface, and no WebRTC live voice/screen session (see 2.5 and the gaps in section 10). The "assistant" is therefore the loop plus a fixed command set, not a conversational agent.
- **Files:** `backend/voice_commands.py`, `backend/monitoring.py`, `frontend/components/MonitoringTab.tsx`.

### 2.5 Voice input and spoken responses

- **What it does:** Push-to-talk voice sessions: the trader speaks, the audio is transcribed (STT), a grounded command handler replies in text, and the reply can be spoken back (TTS). Sessions can record audio + transcript (opt-in, off by default) and link to journal entries.
- **How it is supposed to work:** `frontend/components/VoiceTab.tsx` records with MediaRecorder (webm/opus) and posts to `POST /voice/sessions/{id}/turns` (multipart audio, max 10 MB); `POST /voice/sessions/{id}/commands` handles text quick-commands; `POST /voice/speak` synthesises speech from instruction text. Backend: `backend/voice.py` (`OpenAIVoiceProvider`, STT default `whisper-1`, TTS default `tts-1`, voice default `alloy`, reusing `OPENAI_API_KEY`). With no key, turns, commands and `/voice/speak` return HTTP 503 and never fabricate a transcript. `backend/voice_commands.py` grounds the commands: "what are you seeing?", "why no trade?", "what are you waiting for?", "explain the setup", pause/resume, "log this trade" / "mark exit". The risky-command check (`_check_risky`, line 127) runs first and always wins: "widen my stop", "double my size", "enter now anyway", "remove the stop loss", "risk more" are refused, naming the rule and offering a compliant alternative. Audio is stored only when recording is on, under gitignored `backend/data/runtime/voice/<session_id>/`.
- **Status: Partially working.** Implemented and tested (`backend/test_voice.py`, 21 tests, including six parametrised risky-command cases). **Gaps:** (a) no real STT/TTS call has been exercised against the provider through the backend — the provider path is mock-tested only (`backend/voice_mock.py`, test-only); (b) the design docs (`docs/VOICE.md`) describe WebRTC streaming voice with continuous mode, voice-activity detection and barge-in — none of that is implemented. The implementation is HTTP-based browser recording plus provider STT/TTS, push-to-talk only. The `voice_sessions` table in the schema has a `mode` check (`push_to_talk`, `continuous`), but the frontend only offers push-to-talk.
- **Files:** `backend/voice.py`, `backend/voice_commands.py`, `backend/voice_mock.py` (test-only), `frontend/components/VoiceTab.tsx`.

### 2.6 Trading journal

- **What it does:** One record of every live trade: entry, stop loss, take profit, strategy/plan, outcome in R, source, and links to the related trade plan, monitoring session, voice session or analysis.
- **How it is supposed to work:** `JournalStore` (`backend/store.py:575`) is first-class. Entries are written only by real closes: trade-plan closes (`source: trade_plan_close`), monitoring EXITED outcomes (`source: monitoring_exit`), voice "log this trade" / "mark exit" (`source: voice_log`), and broker position closes (`source: broker_close`). A close observed by two paths is recorded exactly once (`find_closed_for_trade_plan`, `backend/store.py:681`). There is no endpoint that invents a journal entry. Endpoints: `GET /journal` (filters `?strategy=`, `?instrument=`), `GET /journal/{id}`, `DELETE /journal/{id}`. Frontend: `frontend/components/JournalTab.tsx` (list, filters, detail, delete).
- **Status: Working.** Covered by tests, including the exactly-once journaling tests. The journal starts empty; nothing is seeded.
- **Files:** `backend/store.py` (`JournalStore`), `backend/main.py:2109–2156`, `frontend/components/JournalTab.tsx`.

### 2.7 Backtesting

- **What it does:** Replays a saved plan over historical candles and reports what would have happened: trades, signals, metrics.
- **How it is supposed to work:** `backend/backtest.py` (719 lines). Deterministic, causal structure detection: swing highs/lows (2-bar lookback, confirmed only after the lookback bars close), liquidity sweeps (wick beyond a prior swing level, close back inside), market structure shifts, displacement (range ≥ 1.5× median of prior 10 bars, body ≥ half the range), fair value gaps, order blocks. Signals are evaluated per bar using only candles up to that bar (no lookahead — tested by truncation/append tests). Invalidation is the swept swing level, SL 2 pips beyond it, **fill at the next bar's open**, TP at the plan's minimum RR. Every proposal goes through `risk_engine.calculate_trade`; a veto means no trade and the veto is recorded on the signal. Management follows the Phase 3 rules (breakeven at +1R, 50% partial at TP1 moving SL to entry, exit at SL/TP/invalidation, checked against bar high/low). One trade at a time; a trade open at the last candle closes at the last close (`end_of_data`). Conditions the engine cannot detect are reported as unevaluated and can never trigger a trade. Backtest trades are stored separately (`BacktestStore`, `backend/store.py:753`) and are never counted in `GET /performance`. Endpoints: `POST /backtests` (candle limit 20–500, source `simulated` or `live`), `GET /backtests`, `GET /backtests/{id}`. Frontend: `frontend/components/BacktestTab.tsx`.
- **Status: Partially working.** The engine is implemented, deterministic and tested (`backend/test_backtest.py`, 14 tests, including an exact hand-worked trade: BUY, signal bar 6, fill 1.0855, TP1 partial, exit at breakeven stop, +1.0R). **Gaps:** (a) no backtest has been run against real feed candles — the live path is exercised only through the 503 and the `RestFeedAdapter` contract, because no real provider is wired for candles (see 2.8); (b) no slippage or commission model — fills are exactly at the next bar's open, and the run record says so; (c) the daily trade limit is not enforced in backtests (documented as a live-session rule).
- **Files:** `backend/backtest.py`, `backend/performance.py`, `frontend/components/BacktestTab.tsx`.

### 2.8 Market data and OANDA integration

- **What it does:** Supplies prices and candles to the monitoring loop and the backtester, from either a simulated feed or a live provider.
- **How it is supposed to work:** `backend/feed.py` defines the `PriceFeed` protocol (`latest_price`, `recent_candles`), a deterministic `SimulatedFeed` (seeded random walk; candles derived from the walk with deterministic wicks; every quote labelled `SIMULATED — not live market data`), and a generic `RestFeedAdapter` that expects `GET {base}/price?instrument=...` → `{"price": ...}` and `GET {base}/candles?instrument=...&timeframe=...&limit=...` → `{"candles": [...]}` with Bearer `FEED_API_KEY`. Live mode with no key refuses with HTTP 503 and never silently falls back to simulation. Configuration: `FEED_PROVIDER`, `FEED_API_KEY`, `FEED_BASE_URL`.
- **Status: Partially working.** The simulated feed and the generic adapter skeleton are implemented and tested. **No real provider is wired for candles:** the adapter expects generic shapes that no real provider returns, and there is no OANDA candles adapter. OANDA is integrated only for account lookup, pricing and (in skeleton form) orders via `backend/broker.py` — not as a candle feed. The operator reports live OANDA practice prices were fetched on 8 Dec 2026 via a separate connector helper (EUR/USD bid 1.08694 / ask 1.08708, GBP/USD bid 1.30055 / ask 1.30071, both tradeable), but that check did not go through the backend feed code. Until the adapter is adapted to OANDA's `GET /v3/accounts/{id}/candles` shape, live monitoring and live backtests cannot run on real candles.
- **Files:** `backend/feed.py`, `backend/broker.py` (pricing only), `frontend/components/MonitoringTab.tsx` (simulated/live radio).

### 2.9 Broker connection and order execution

- **What it does:** Places, cancels and closes orders, and lists orders and positions, through either a paper broker or the OANDA v20 practice API.
- **How it is supposed to work:** `backend/broker.py` (1,008 lines). `PaperBroker` (line 262): deterministic, persisted via `BrokerStore` (`backend/store.py:844`); market orders fill immediately at the requested price (documented simulation assumption); limit orders fill only when a price tick crosses them (`process_price`, via `POST /broker/tick`); positions track entry/SL/TP, last price and unrealised P&L in R; closing computes outcome in R and moves the paper account by outcome × risk amount. Every paper order/position is labelled `PAPER — simulated execution, not a real broker`. `OandaBroker` (line 534): adapter skeleton for OANDA v20 on the practice host (`api-fxpractice.oanda.com`), configured only by `OANDA_API_KEY` / `OANDA_ACCOUNT_ID`; maps onto `POST /v3/accounts/{id}/orders`, `PUT …/orders/{id}/cancel`, `GET …/orders`, `GET …/openPositions`, `PUT …/positions/{instrument}/close`, `GET …/summary`; units are signed lots × 100,000, `EUR/USD` ↔ `EUR_USD`. The code and `backend/README.md` document exactly which v20 shapes it expects and what still needs a live practice run. Endpoints: `GET /broker/status`, `GET /broker/account`, `POST /broker/orders`, `GET /broker/orders`, `GET /broker/orders/{id}`, `POST /broker/orders/{id}/cancel`, `GET /broker/positions`, `POST /broker/positions/{id}/close`, `POST /broker/tick` (`backend/main.py:2332–2710`). Frontend: `frontend/components/BrokerTab.tsx` (10th tab; status card, paper account, positions, orders, place-order form with two-step live confirmation; paper and live visually distinct).
- **Status: Partially working.** Paper execution is implemented and tested (`backend/test_broker.py`, 16 tests; `backend/test_execution.py`, 7 tests). **The OANDA adapter has never executed a live call through the backend**: no live OANDA order has been placed, so the v20 response parsing (especially `orderCreateTransaction` / `orderFillTransaction`) is unverified against a real practice account. The operator reports the token and account (`101-001-41233579-001`) were verified live on 8 Dec 2026 via account lookup and pricing calls made outside the backend.
- **Files:** `backend/broker.py`, `backend/execution.py`, `frontend/components/BrokerTab.tsx`.

### 2.10 Practice / paper trading

- **What it does:** Simulated execution with a paper account (default balance $10,000, `PAPER_ACCOUNT_BALANCE`) so the trader can practise without risking money.
- **Status: Working.** See 2.9. Paper is the default everywhere: the Broker tab loads paper account/orders/positions on mount and never lists live ones; monitoring confirm places a paper order only when the trader ticks the checkbox (default off).
- **Files:** `backend/broker.py` (`PaperBroker`), `backend/store.py` (`BrokerStore`).

### 2.11 Live trading safety controls

- **What it does:** Prevents accidental live trading through layered gates.
- **Gates, in order, as implemented:**
  1. **Execution gate is the only path from plan to order.** `backend/execution.py`: `place_order_from_plan` / `place_order_from_levels` — nothing else places an order.
  2. **Idempotency first.** An existing non-cancelled order linked to a trade plan is returned, never duplicated; a closed plan returns HTTP 409.
  3. **Risk-engine re-validation.** Levels are re-run through `calculate_trade` under the enforcing plan's minimum RR and maximum risk before routing; a veto returns HTTP 422 and no order is placed.
  4. **Live requires credentials.** `OandaBroker.from_env` (`backend/broker.py:560`) raises `BrokerNotConfiguredError` (HTTP 503) without `OANDA_API_KEY` and `OANDA_ACCOUNT_ID`.
  5. **Live requires explicit enablement.** `LIVE_TRADING_ENABLED=true` on the backend, checked by `_require_live_enabled` (`backend/broker.py:588`); otherwise HTTP 403.
  6. **Live requires per-order confirmation.** Each live order must carry `live_trading_confirmed=true`; otherwise HTTP 403. The frontend enforces a two-step review plus an explicit confirmation checkbox for live orders.
  7. **No silent downgrade.** A refused live order is never executed as paper; the caller gets the error.
  8. **No auto-execution.** The monitoring loop never places an order on a mere tick; confirm-entry places a paper order only with an explicit `place_order` flag (default false), and never a live order from confirm.
  9. **Paper/live visual separation.** The frontend never lists live orders/positions and labels everything paper.
- **Status: Working (as designed, tested).** Covered by `backend/test_execution.py` and `backend/test_broker.py`.
- **Known design choice (flagged, not a bug):** `OandaBroker.close_position` calls the live gate with the per-order confirmation hardcoded to `True`, so closing a live position checks only the `LIVE_TRADING_ENABLED` flag, not a fresh per-action confirmation. Closing reduces risk, so this is defensible, but it is a deliberate choice the second partner should know before the first live practice run.
- **Files:** `backend/execution.py`, `backend/broker.py`, `frontend/components/BrokerTab.tsx`, `frontend/components/MonitoringTab.tsx`.

### 2.12 Monitoring sessions

- **What it does:** The continuous loop: IDLE → WATCHING → WAITING → CONFIRMATION → IN_TRADE → MANAGING → EXITED, then back to WATCHING.
- **How it is supposed to work:** `backend/monitoring.py` (945 lines). `advance()` (line 303) is the state machine; `check_vetoes` (line 203) distinguishes fatal vetoes (abandon setup back to WATCHING: excluded condition, unidentifiable instrument/timeframe, invalidation hit) from hold vetoes (stay in WAITING with reasons: condition unmet, HTF/LTF conflict, vision contradicting feed, engine rejecting levels, SL not beyond invalidation). CONFIRMATION requires every entry condition and engine approval. Management order: stop-loss hit → invalidation → TP2 → partial at TP1 → breakeven at +1R → hold; when breakeven/partial fires the stop loss really moves to entry; the stop loss never moves further from entry. Every instruction names its triggering rule in an append-only log. EXITED outcome in R is computed from the exit price and the linked trade plan closes with it. Daily trade limit blocks new setups but never abandons an open trade. Ticks arrive via `POST /monitoring/sessions/{id}/tick` with an inline observation or one pulled from a Phase 2 screenshot analysis; a screenshot for a different instrument than the session watches returns 422. Wrong-state confirm/decline returns 409. Pause/resume is supported (`paused` flag; ticks return 409 while paused). Endpoints: `POST /monitoring/sessions`, `GET /monitoring/sessions`, `GET /monitoring/sessions/{id}`, `POST …/tick`, `POST …/confirm-entry`, `POST …/decline`, `POST …/stop`, `POST …/reset`. Frontend: `frontend/components/MonitoringTab.tsx` (743 lines, the largest component).
- **Status: Working (against simulated and manually-supplied ticks).** Covered by `backend/test_monitoring.py` (21 tests). **Not verified against a real feed or live frames**: live mode refuses with 503 without `FEED_API_KEY`, and no live tick has ever been driven through the loop. WebRTC frame sampling (the documented live input) does not exist; ticks are manual or screenshot-derived.
- **Files:** `backend/monitoring.py`, `docs/MONITORING_LOOP.md`, `frontend/components/MonitoringTab.tsx`.

### 2.13 Notifications

- **What it does:** In-app notifications (plus an optional webhook) for monitoring events and analysis verdicts.
- **How it is supposed to work:** `backend/notifications.py` (64 lines). Notifications are created inline in existing flows, never by polling. Triggers: CONFIRMATION tick, management instruction, EXITED outcome, every analysis verdict. Plain hold ticks do not notify. `GET /notifications` (newest first, `?unread_only=1`), `POST /notifications/{id}/read`, `POST /notifications/read-all`. Optional webhook via `NOTIFY_WEBHOOK_URL`; webhook delivery failures are caught and never break the main request. Frontend: `frontend/components/NotificationsPanel.tsx`, embedded at the bottom of the Monitoring tab.
- **Status: Working.** Covered by `backend/test_notifications.py` (11 tests). No polling, no push; the panel loads on mount.
- **Files:** `backend/notifications.py`, `frontend/components/NotificationsPanel.tsx`.

### 2.14 Trade plans and recent analyses

- **Trade plans:** a plan is an approved analysis (or manual levels) turned into a complete executable trade: entry, stop loss, take profit (plus optional TP2), position size, risk in dollars and percent, invalidation level, management rules, lifecycle `planned → active → managed → closed`. `POST /trade-plans` accepts an approved analysis or manual levels, never both; a NO TRADE analysis returns 422; levels are always re-run through the risk engine under the enforcing plan; TP2 is validated through the engine; a vetoed setup can never become a plan. Closing requires `outcome_r`; `planned → closed` is not allowed (a plan that never happens is deleted, not closed with a fake outcome); closed is terminal. Management rules are derived deterministically (`derive_management_rules`, `backend/trade_plans.py:44`): breakeven at entry ± 1R, partial (default 50%) at TP1, exit on close beyond invalidation, stop loss never moves further from entry. **Correction (addendum):** the "trailing after TP1 locks in +1R" rule exists only as text — neither `monitoring._advance_managing` nor `backtest._manage_bar` ever moves the stop loss beyond entry after TP1. Status: **Working** (`backend/test_trade_plans.py`, 19 tests). Files: `backend/trade_plans.py`, `backend/models.py`, `frontend/components/TradePlansTab.tsx`.
- **Recent analyses:** `GET /analyses` (newest first, `?limit=` up to 100) lists analysis metadata; the Analyse tab shows the recent list. Status: **Working**. Files: `backend/store.py` (`AnalysisStore`), `backend/main.py:681`.

---

## 3. TECHNICAL ARCHITECTURE

### 3.1 Stack

| Layer | Technology | Version | Evidence |
|---|---|---|---|
| Frontend framework | Next.js (App Router) | `^15.5.29` | `frontend/package.json` |
| UI library | React / React DOM | `19.0.0` | `frontend/package.json` |
| Language (frontend) | TypeScript | `5.7.2` | `frontend/package.json` |
| Backend framework | FastAPI | `0.115.6` | `backend/requirements.txt` |
| ASGI server | uvicorn (standard) | `0.34.0` | `backend/requirements.txt` |
| Language (backend) | Python | 3.12 | `backend/Dockerfile` (`python:3.12-slim`), `backend/.venv` is Python 3.12 |
| Validation | Pydantic | `2.10.4` | `backend/requirements.txt` |
| HTTP client | httpx | `0.28.1` | `backend/requirements.txt` |
| Multipart uploads | python-multipart | `0.0.20` | `backend/requirements.txt` |
| Testing | pytest | `8.3.4` | `backend/requirements.txt` |
| Backend API version | `0.8.0` | — | `backend/main.py:137` (`FastAPI(..., version="0.8.0")`); live Render `/health` also reports `0.8.0` |

No CSS framework is used on the frontend (plain inline styles, `system-ui` font, `frontend/app/layout.tsx`). No charting library is used (the Performance tab draws its cumulative-R curve with hand-rolled SVG). No frontend test framework is configured.

### 3.2 API architecture

- **Style:** REST, single FastAPI application (`backend/main.py`, 2,710 lines) with 51 routes (see section 5). No routers, no versioned prefix (`/v1` does not exist); the API version is carried only in the FastAPI metadata and in `/health`.
- **Transport:** JSON everywhere, except multipart form uploads for chart screenshots (`POST /analysis/screenshot`) and voice audio (`POST /voice/sessions/{id}/turns`). Errors use FastAPI's `HTTPException` with `{"detail": ...}` bodies.
- **Dependency injection:** FastAPI `Depends()` is used only to inject store instances (`get_store`, `get_analysis_store`, etc.) and the vision/voice providers. There is **no authentication dependency anywhere**.
- **State management (frontend):** local React `useState` per tab component plus the tab shell (`frontend/app/page.tsx`, 108 lines). There is no global store, no context provider, no caching layer, no polling: each tab fetches on mount and after mutations. The shell is a client-side tab switcher, not separate routes — there are no per-page files beyond `app/page.tsx` and `app/layout.tsx`.
- **State management (backend):** in-memory store singletons plus JSON files on disk (see section 4). No database, no cache, no message queue.

### 3.3 Authentication and authorization

**There is none.** No login, no token, no API key, no session, no user concept anywhere in the backend or frontend. Every endpoint is callable by anyone who can reach the backend URL, including `POST /broker/orders`, `DELETE` endpoints, and the publicly reachable Swagger UI at `/docs` (verified live on Render: HTTP 200). The Supabase schema defines per-user RLS policies, but the schema is not connected and no auth exists to populate `auth.uid()`. This is the single largest security finding (see section 9).

### 3.4 File and data storage

- **Runtime data:** JSON files under `backend/data/` (seed `strategies.json`) and `backend/data/runtime/` (all other stores, gitignored). Voice recordings under `backend/data/runtime/voice/<session_id>/`. See section 4.
- **Chart images:** never stored. Only analysis metadata is logged.
- **Frontend assets:** none beyond the app itself; no user uploads are stored on the frontend.

### 3.5 AI model integration

- **Vision:** OpenAI-compatible chat-completions endpoint. `backend/vision.py`, `OpenAICompatibleVisionProvider`, default base `https://api.openai.com/v1`, default model `gpt-4o` (`OPENAI_VISION_MODEL`). Configured by environment only. Strict JSON output required; malformed output is a 502, never a guessed verdict.
- **Voice:** same key, separate endpoints. STT default `whisper-1`, TTS default `tts-1`, voice `alloy` (`backend/voice.py`).
- **No other model integration exists.** There is no embeddings, fine-tuning, retrieval, or agent framework. The "AI" in the product is one vision call per analysis, one STT call per voice turn, and one TTS call per spoken reply — everything else is deterministic code.
- **Provider configuration status (operator-reported, verified outside the backend):** the OpenAI key was verified working on 8 Dec 2026 via a direct `GET /v1/models` call returning 100 models including `gpt-4o`, `whisper-1`, `tts-1`. Whether `OPENAI_API_KEY` is set in the Render dashboard is **Not verified**.

### 3.6 External APIs and services

| Service | Purpose | Integration state |
|---|---|---|
| OpenAI API (`api.openai.com`) | Vision, STT, TTS | Client code complete; key verified outside the backend; backend env status Not verified |
| OANDA v20 API (`api-fxpractice.oanda.com`) | Practice account, pricing, orders | Adapter skeleton in `backend/broker.py`; token and account verified outside the backend (account `101-001-41233579-001`; live prices fetched 8 Dec 2026); no live call made through the backend |
| Supabase (`yvvxxawevbygbjnplrwk.supabase.co`) | Planned database/auth/storage | Schema file only; no client code; host reachable (see section 7) |
| Vercel | Frontend hosting | Deployed; Deployment Protection (SSO login) enabled; build health Not verified |
| Render | Backend hosting | Deployed; `/health` 200, version `0.8.0` |

### 3.7 Background processes and scheduled tasks

**None exist.** No cron, no scheduler, no worker, no websocket, no streaming endpoint, no polling loop in the frontend. The monitoring "loop" is not a running process: it advances only when a tick is posted (`POST /monitoring/sessions/{id}/tick`). Live screen-sharing/WebRTC frame sampling, which the design docs describe as the live input, does not exist. Notifications are created inline during requests, never by a background job.

### 3.8 Directory structure (actual, local tree)

```text
trading-ai/
├── README.md                      # Project README (current; 10 tabs, run-locally, env vars)
├── backend/
│   ├── main.py                    # FastAPI app, 51 routes, version 0.8.0 (2,710 lines)
│   ├── models.py                  # Pydantic models (679 lines)
│   ├── risk_engine.py             # Deterministic risk math + vetoes (163 lines)
│   ├── store.py                   # JSON-file stores (1,137 lines)
│   ├── strategy_schema.json       # Strategy/plan schema
│   ├── analysis.py                # Vision prompt, parsing, rule evaluation (218 lines)
│   ├── vision.py                  # OpenAI-compatible vision provider (187 lines)
│   ├── vision_mock.py             # MockVisionProvider — tests only (41 lines)
│   ├── trade_plans.py             # Plan lifecycle + management rules (229 lines)
│   ├── monitoring.py              # Monitoring state machine (945 lines)
│   ├── feed.py                    # Simulated feed + generic REST adapter (316 lines)
│   ├── voice.py                   # STT/TTS provider (201 lines)
│   ├── voice_commands.py          # Grounded voice commands + risk refusals (491 lines)
│   ├── voice_mock.py              # MockVoiceProvider — tests only (44 lines)
│   ├── notifications.py           # Inline notifications + optional webhook (64 lines)
│   ├── backtest.py                # Deterministic backtest engine (719 lines)
│   ├── performance.py             # Metrics from journal only (181 lines)
│   ├── broker.py                  # PaperBroker + OandaBroker v20 skeleton (1,008 lines)
│   ├── execution.py               # Execution gate (238 lines)
│   ├── requirements.txt           # Pinned deps (fastapi, uvicorn, pydantic, pytest, httpx, multipart)
│   ├── Dockerfile                 # python:3.12-slim, uvicorn on 8000
│   ├── README.md                  # Backend README (endpoint table, broker contract, practice checklist)
│   ├── .env.example               # Placeholder env vars only
│   ├── data/
│   │   ├── strategies.json        # Seed plan (committed)
│   │   └── runtime/               # Gitignored runtime JSON + voice audio (empty at audit time)
│   ├── .venv/                     # Local test venv (gitignored)
│   └── test_*.py                  # 11 test files, 160 tests
├── frontend/
│   ├── package.json               # Next.js 15.5.29, React 19, TS 5.7.2
│   ├── app/
│   │   ├── layout.tsx             # Metadata ("Trading AI"), plain styles
│   │   └── page.tsx               # 10-tab client shell (108 lines)
│   ├── components/                # 11 components, one per tab + NotificationsPanel
│   │   ├── AnalyseTab.tsx  StrategyTab.tsx  RiskCalcTab.tsx  TradePlansTab.tsx
│   │   ├── MonitoringTab.tsx  BrokerTab.tsx  VoiceTab.tsx  JournalTab.tsx
│   │   ├── PerformanceTab.tsx  BacktestTab.tsx  NotificationsPanel.tsx
│   ├── lib/api.ts                 # Typed API client, 1,104 lines, no risk maths
│   ├── README.md                  # STALE: says 8-tab shell, Journal/Performance "not here yet"
│   └── .next/                     # Local build output (gitignored)
├── docs/
│   ├── ARCHITECTURE.md            # Design: ingest, vision, MTF, strategy library, risk, loop, voice
│   ├── MONITORING_LOOP.md         # State machine spec
│   ├── STRATEGIES.md              # ICT/SMC strategy concepts
│   └── VOICE.md                   # Voice design: WebRTC, modes, commands, recording, privacy
└── supabase/
    └── schema.sql                 # 5 tables + RLS policies (144 lines, not applied by any code)
```

Notable: there is **no** `render.yaml`, `vercel.json`, `.dockerignore`, `Procfile`, CI configuration, or `next.config.*` anywhere in the repo. There is no `.git` directory in the local copy.

### 3.9 Important files to read first (for the second partner)

1. `backend/main.py` — all 51 routes and the store/provider wiring.
2. `backend/risk_engine.py` — the one place risk numbers are computed.
3. `backend/monitoring.py` — the state machine (`advance`, `check_vetoes`, `_advance_managing`).
4. `backend/execution.py` + `backend/broker.py` — the only path to an order and the live-trading gates.
5. `backend/store.py` — the storage layer that Supabase must replace.
6. `backend/feed.py` — the feed interface and the (unwired) live adapter.
7. `backend/analysis.py` + `backend/vision.py` — prompt construction and strict parsing.
8. `frontend/lib/api.ts` — the complete frontend-to-backend contract.
9. `supabase/schema.sql` — the target schema (5 tables, RLS).
10. `backend/README.md` — the broker practice-run checklist and endpoint table.

---

## 4. DATABASE AND STORAGE

### 4.1 What database is currently implemented?

**None. The backend uses JSON files.** There is no database client, no ORM, no SQLite, and no Supabase client anywhere in `backend/` or `frontend/`. The only Supabase references in code are comments in `backend/store.py` and `backend/main.py` saying the JSON store "is replaced by Supabase when the database is connected", and two mentions in frontend components (`StrategyTab.tsx:398`, `VoiceTab.tsx:358`) describing Supabase as the production destination. A grep for `supabase` / `create_client` across `backend/` and `frontend/` (excluding `node_modules`) returns only those comments and doc strings.

### 4.2 Storage classes in `backend/store.py` (1,137 lines)

Every store is a JSON-file store with `_load` / `_save` methods that rewrite the whole file on every write. All runtime files live under `backend/data/runtime/` (gitignored); the seed `backend/data/strategies.json` is committed.

| Class | Location | Manages | Backing file |
|---|---|---|---|
| `StrategyStore` | `store.py:1016` | Saved trading plans + active plan | `backend/data/strategies.json` (seed) / runtime copy |
| `AnalysisStore` | `store.py:63` | Chart analysis metadata (never image bytes) | runtime `analyses.json` |
| `TradePlanStore` | `store.py:147` | Executable trade plans + status history | runtime `trade_plans.json` |
| `MonitoringSessionStore` | `store.py:239` | Monitoring sessions, states, instruction logs | runtime `monitoring.json` |
| `VoiceSessionStore` | `store.py:339` | Voice sessions, transcripts, recording paths | runtime `voice.json` + `voice/<session_id>/` audio files |
| `NotificationStore` | `store.py:465` | In-app notifications, read/unread | runtime `notifications.json` |
| `JournalStore` | `store.py:575` | Journal entries, incl. `find_closed_for_trade_plan` idempotency guard | runtime `journal.json` |
| `BacktestStore` | `store.py:753` | Backtest runs (separate from the journal) | runtime `backtests.json` |
| `BrokerStore` | `store.py:844` | Paper account, orders, positions | runtime `broker.json` |

Each store's docstring states it "is replaced by a Supabase [table]" behind the same method names — the intended migration seam — but no Supabase implementation exists.

### 4.3 Existing Supabase schema (`supabase/schema.sql`, 144 lines)

Applied manually in the Supabase SQL editor (per the file header comment). No migration runner, deploy step or code applies it.

| Table | Columns (key points) | Relationships | RLS |
|---|---|---|---|
| `strategies` | `id` uuid PK, `user_id` uuid → `auth.users`, `name`, `trading_style`, `market`, `timeframes text[]`, `strategy`, `entry_conditions text[]`, `excluded_conditions text[]`, `stop_loss_rule`, `minimum_rr numeric`, `max_account_risk_percent numeric`, `max_trades_per_day int`, `is_active bool`, timestamps | `user_id` → `auth.users (id)` on delete cascade | Enabled; policy "users manage own strategies" `for all using (user_id = auth.uid()) with check (user_id = auth.uid())` |
| `analyses` | `id` uuid PK, `user_id`, `strategy_id` → `strategies` (set null), `instrument`, `timeframe`, `source` check (`screenshot`, `live_screen`), `loop_state` check (7 states), `verdict` check (`BUY`, `SELL`, `NO_TRADE`, `WAIT`), `rules_checked jsonb`, `veto_reasons text[]`, entry/SL/TP/risk numbers | `strategy_id` → `strategies` | Enabled; "users manage own analyses" |
| `journal_entries` | `id` uuid PK, `user_id`, `analysis_id` → `analyses` (set null), `voice_session_id` → `voice_sessions` (set null), `instrument`, `direction` check (`BUY`, `SELL`), `entry`, `stop_loss`, `take_profit`, `outcome_r` (null while open), `status` check (`open`, `won`, `lost`, `breakeven`, `cancelled`), `notes`, `closed_at` | `analysis_id`, `voice_session_id` | Enabled; "users manage own journal entries" |
| `voice_sessions` | `id` uuid PK, `user_id`, `mode` check (`push_to_talk`, `continuous`), `recording_enabled bool default false`, `audio_path text` (private storage path), `transcript jsonb`, `started_at`, `ended_at` | `user_id` only | Enabled; "users manage own voice sessions" |
| `performance_snapshots` | `id` uuid PK, `user_id`, `snapshot_date date`, `trades_closed`, `wins`, `losses`, `total_r`, `average_r`, `win_rate`, `max_drawdown_r`, `unique (user_id, snapshot_date)` | `user_id` only | Enabled; "users manage own performance snapshots" |

**Missing tables** (features that exist in the JSON stores but have no table): `trade_plans`, `monitoring_sessions`, `notifications`, `backtests`, `broker_orders`, `broker_positions` (or a `paper_accounts` table). **Missing relationships:** `journal_entries` has no `trade_plan_id` and no `monitoring_session_id` (the JSON journal records both links); `analyses` has no `monitoring_session_id`; there is no table for the monitoring instruction log. **Missing indexes:** there are no indexes beyond primary keys and the one unique constraint — no index on `user_id`, `strategy_id`, `created_at`, or `status`, so list queries will scan. **Missing mechanics:** no `updated_at` trigger (the column exists on `strategies` but nothing maintains it); no storage bucket definition for voice recordings (`audio_path` is just text — the bucket must be created separately with its own policies); no `pgcrypto`/`gen_random_uuid` extension statement (relies on Supabase defaults). **RLS assessment:** RLS is enabled on all five tables with one `for all` policy each, correctly scoped to `auth.uid()`. That is a sound starting point, but it protects nothing today because the schema is not connected to any running code and there is no auth system to populate `auth.uid()`.

### 4.4 What must change to migrate to Supabase

1. **Add the missing tables** (`trade_plans`, `monitoring_sessions`, `notifications`, `backtests`, `broker_orders`, `broker_positions`) with `user_id`, foreign keys to `strategies`/`analyses`/`journal_entries` where the JSON stores record links, and RLS policies matching the existing pattern. Add indexes on `(user_id, created_at)` for every list endpoint and on `trade_plan_id` for the journal idempotency lookup.
2. **Add a Supabase client layer** implementing the same method names as the nine store classes in `backend/store.py` (that is the documented seam), or replace the stores with direct Supabase calls behind an identical interface. The backend needs `supabase-py` (not in `requirements.txt` today) or raw `httpx` calls to the PostgREST endpoint, plus `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY` in the environment.
3. **Add authentication.** The schema assumes `auth.uid()`. Today there is no auth at all, so either Supabase Auth must be wired into both the frontend (login) and the backend (JWT verification on every endpoint), or the migration must use the service-role key server-side with the backend enforcing per-user scoping itself. Using the service-role key from the browser would bypass RLS entirely.
4. **Move voice recordings to Supabase Storage** (private per-user bucket), replacing the local `backend/data/runtime/voice/<session_id>/` files, and implement the delete path that removes both the row and the storage object.
5. **Change the deployment model.** The JSON stores live on the Render instance's local disk, which is ephemeral: a redeploy or restart loses all runtime data. Supabase is therefore not just a nice-to-have; it is required for the deployed product to retain anything.
6. **Decide the performance model.** The schema has `performance_snapshots` (daily aggregates), but the backend computes performance live from the journal on every `GET /performance` call. Either keep live computation (and drop or ignore the snapshots table) or add a job that writes snapshots — there is no job runner today.

### 4.5 Existing data that needs migration

**Effectively none in production.** The local `backend/data/runtime/` directory was empty at audit time, and `backend/data/strategies.json` contains only the committed seed plan. The deployed Render instance may hold runtime JSON created by live use, but that data lives on Render's ephemeral disk, cannot be inspected from here, and would be lost on redeploy. Before any migration, the seed plan in `strategies.json` should be preserved as the default plan. No user data migration is possible to verify from this audit.

---

## 5. API DOCUMENTATION

All 51 endpoints live in `backend/main.py`. **Authentication: none on any endpoint.** Every endpoint is callable by anyone who can reach the backend URL. "Works" below means: covered by the local test suite (160 passed) unless stated otherwise. Only `GET /health` was verified live on Render (HTTP 200, version `0.8.0`); all other endpoints are **Not verified** against the deployed backend. Endpoints that require a provider key return HTTP 503 without it (by design).

| Method | Path | Purpose | Request | Response | Auth | Works |
|---|---|---|---|---|---|---|
| GET | `/health` | Liveness + version | — | `{"status":"ok","service":"trading-ai-backend","version":"0.8.0"}` | None | **Verified live on Render (200)** |
| POST | `/risk/calculate` | Risk math for given levels, enforcing a plan when `strategy_id` is supplied | JSON `RiskRequest`: direction, entry, stop_loss, take_profit, account_balance, risk_percent, optional `strategy_id`, pip size/value | `RiskResult`: risk/reward pips, RR, risk amount, lots, `strategy_enforced`, `vetoes[]` | None | Tested locally |
| GET | `/strategies` | List plans | — | `{"strategies":[...]}` | None | Tested locally |
| POST | `/strategies` | Create plan (201) | JSON `TradingPlanCreate` | Created plan | None | Tested locally |
| GET | `/strategies/active` | Get the active plan | — | Plan or 404 | None | Tested locally |
| GET | `/strategies/{plan_id}` | Get one plan | — | Plan or 404 | None | Tested locally |
| PUT | `/strategies/{plan_id}` | Replace a plan | JSON `TradingPlanCreate` | Updated plan | None | Tested locally |
| DELETE | `/strategies/{plan_id}` | Delete a plan (204) | — | Empty | None | Tested locally |
| POST | `/strategies/{plan_id}/activate` | Activate a plan | — | Activated plan | None | Tested locally |
| POST | `/analysis/screenshot` | Analyse a chart image | Multipart: image file (PNG/JPEG, ≤10 MB), optional `strategy_id`, balance, risk% | Verdict BUY/SELL/NO_TRADE, checklist, zones, levels, engine numbers, vetoes, reasons | None | Tested locally with mocks; **real-provider path Not verified**; 503 without `OPENAI_API_KEY` |
| GET | `/analyses` | List recent analyses | `?limit=` (1–100, default 20) | `{"analyses":[...]}` newest first | None | Tested locally |
| POST | `/trade-plans` | Create a trade plan from an approved analysis or manual levels (201) | JSON `TradePlanCreateRequest` (analysis id XOR manual levels) | Created plan with management rules | None | Tested locally |
| GET | `/trade-plans` | List trade plans | `?status=` optional | `{"trade_plans":[...]}` | None | Tested locally |
| GET | `/trade-plans/{plan_id}` | Get one trade plan | — | Plan with status history | None | Tested locally |
| POST | `/trade-plans/{plan_id}/status` | Advance lifecycle (planned→active→managed→closed) | JSON `TradePlanStatusUpdate` (new status, `outcome_r` required to close) | Updated plan | None | Tested locally |
| DELETE | `/trade-plans/{plan_id}` | Delete a planned plan (204) | — | Empty; only `planned` plans deletable | None | Tested locally |
| POST | `/monitoring/sessions` | Start a monitoring session (201) | JSON `MonitoringSessionCreate`: plan, instrument, timeframe, feed mode, linked trade plan | Session in WATCHING | None | Tested locally |
| GET | `/monitoring/sessions` | List sessions | `?limit=` (default 20) | `{"sessions":[...]}` | None | Tested locally |
| GET | `/monitoring/sessions/{session_id}` | Get one session | — | Session + instruction log | None | Tested locally |
| POST | `/monitoring/sessions/{session_id}/tick` | Feed one observation into the loop | JSON `MonitoringTickRequest`: price, per-rule checks, direction, levels, HTF bias, invalidation, or analysis id | Updated session, new state + instruction | None | Tested locally; **live-tick path Not verified**; 503 in live mode without `FEED_API_KEY` |
| POST | `/monitoring/sessions/{session_id}/confirm-entry` | CONFIRMATION → IN_TRADE; optional `?place_order=true` places a PAPER order | Query `place_order` (default false) | Updated session (+ order if placed) | None | Tested locally; live order never from confirm |
| POST | `/monitoring/sessions/{session_id}/decline` | CONFIRMATION → WATCHING | — | Updated session | None | Tested locally |
| POST | `/monitoring/sessions/{session_id}/stop` | Stop a session | — | Updated session | None | Tested locally |
| POST | `/monitoring/sessions/{session_id}/reset` | Reset a session to WATCHING | — | Updated session | None | Tested locally |
| POST | `/voice/sessions` | Start a voice session (201) | JSON `VoiceSessionCreate`: optional monitoring session link, recording opt-in | Session (recording off by default) | None | Tested locally |
| GET | `/voice/sessions` | List voice sessions | `?limit=` (default 20) | `{"sessions":[...]}` | None | Tested locally |
| GET | `/voice/sessions/{session_id}` | Get one voice session | — | Session + transcript | None | Tested locally |
| POST | `/voice/sessions/{session_id}/turns` | Submit audio, get transcript + spoken reply | Multipart audio (webm/mp3/wav/ogg/m4a, ≤10 MB) | `{transcript, reply_text, audio_base64}` | None | Tested locally with mocks; **real STT/TTS Not verified**; 503 without `OPENAI_API_KEY` |
| POST | `/voice/sessions/{session_id}/commands` | Text quick-command (same core as turns) | JSON `{command}` | `{reply_text, audio_base64?}` | None | Tested locally |
| POST | `/voice/sessions/{session_id}/end` | End a session (idempotent) | — | Ended session | None | Tested locally |
| DELETE | `/voice/sessions/{session_id}` | Delete session + transcript + recordings + journal link (204); journal entries survive | — | Empty | None | Tested locally |
| POST | `/voice/speak` | Synthesise speech from instruction text | JSON `{text}` | `{audio_base64, mime_type}` | None | Tested locally with mocks; 503 without key |
| GET | `/notifications` | List notifications, newest first | `?unread_only=1`, `?limit=` | `{"notifications":[...]}` | None | Tested locally |
| POST | `/notifications/{notification_id}/read` | Mark one read | — | Updated notification | None | Tested locally |
| POST | `/notifications/read-all` | Mark all read | — | `{read: n}` | None | Tested locally |
| GET | `/journal` | List journal entries, newest first | `?strategy=`, `?instrument=` | `{"entries":[...]}` | None | Tested locally |
| GET | `/journal/{entry_id}` | Get one entry | — | Entry | None | Tested locally |
| DELETE | `/journal/{entry_id}` | Delete one entry (204) | — | Empty | None | Tested locally |
| GET | `/performance` | Metrics computed from closed live journal entries only | — | Metrics + cumulative-R series + breakdowns; zeros + "No trades logged yet" when empty | None | Tested locally |
| POST | `/backtests` | Run a backtest (201) | JSON `BacktestCreateRequest`: plan, instrument, timeframe, source `simulated`/`live`, candle limit 20–500 | Run record: trades, signals, metrics, unevaluated conditions, note | None | Tested locally (simulated); **live-candle path Not verified**; 503 without `FEED_API_KEY` |
| GET | `/backtests` | List backtest runs | `?limit=` (default 20) | `{"backtests":[...]}` | None | Tested locally |
| GET | `/backtests/{run_id}` | Get one run | — | Run record | None | Tested locally |
| GET | `/broker/status` | Broker status: paper/live, configured, live-enabled | — | Status object | None | Tested locally |
| GET | `/broker/account` | Account summary | `?broker=paper` (default) or `live` | Paper balances by default; live 503 without credentials | None | Tested locally (paper); live Not verified |
| POST | `/broker/orders` | Place an order from a plan or manual levels (201) | JSON `BrokerOrderCreate` (plan id XOR manual levels; `broker`, `live_trading_confirmed`) | Created order (or existing order if idempotent hit) | None | Tested locally (paper); **live order Not verified** |
| GET | `/broker/orders` | List orders | `?broker=paper` | `{"orders":[...]}` | None | Tested locally |
| GET | `/broker/orders/{order_id}` | Get one order | `?broker=paper` | Order | None | Tested locally |
| POST | `/broker/orders/{order_id}/cancel` | Cancel an order | `?broker=paper` | Cancelled order | None | Tested locally |
| GET | `/broker/positions` | List positions | `?broker=paper` | `{"positions":[...]}` | None | Tested locally |
| POST | `/broker/positions/{position_id}/close` | Close a position (writes journal entry, closes linked plan) | JSON `BrokerPositionCloseRequest`, `?broker=paper` | Closed position + outcome in R | None | Tested locally (paper) |
| POST | `/broker/tick` | Feed a price tick to the paper broker (fills crossing limit orders) | JSON `BrokerTickRequest` | Affected fills | None | Tested locally |

There is no `GET /` route (live Render returns 404 `{"detail":"Not Found"}`), no `/v1` prefix, no auth endpoints, and no admin endpoints.

---

## 6. AI AND TRADING LOGIC

### 6.1 How chart images reach the AI model

1. The trader uploads a PNG/JPEG (≤10 MB) in the Analyse tab, or a monitoring tick references an earlier analysis.
2. `POST /analysis/screenshot` (`backend/main.py:464`) validates the upload, loads the active plan, and calls `build_vision_prompt(plan)` (`backend/analysis.py:87`), which turns the plan's entry conditions, excluded conditions, stop-loss rule and minimum RR into a prompt that instructs the model to return strict JSON only.
3. `OpenAICompatibleVisionProvider.analyse` (`backend/vision.py:86`) POSTs to `{base}/chat/completions` with the image (base64 data URL) and the prompt.
4. The reply is parsed strictly: `parse_vision_text` / `parse_vision_reading` (`backend/analysis.py:151`, `:136`) validate it against the Pydantic `VisionReading` model (direction, zones, checklist items). Malformed JSON or a wrong shape raises `VisionParseError` → HTTP 502. The model is never allowed to return a verdict by free text.
5. `evaluate_reading` (`backend/analysis.py:173`) checks each plan condition against the reading; excluded conditions veto the setup.
6. Proposed levels are passed through `risk_engine.calculate_trade` under the plan's minimum RR and maximum risk. The engine veto always wins: a vetoed setup returns NO TRADE with reasons and no valid levels.
7. The analysis metadata (never the image bytes) is stored in `AnalysisStore`, and a notification is emitted for the verdict.

### 6.2 Which AI provider and models are configured

- Provider: any OpenAI-compatible chat-completions endpoint. Default base `https://api.openai.com/v1` (`OPENAI_BASE_URL`).
- Vision model: `OPENAI_VISION_MODEL`, default `gpt-4o`.
- STT model: `VOICE_STT_MODEL`, default `whisper-1`. TTS model: `VOICE_TTS_MODEL`, default `tts-1`; voice `alloy` (`VOICE_TTS_VOICE`).
- All configuration is by environment variable only. With no `OPENAI_API_KEY`, vision and voice refuse with HTTP 503.

### 6.3 How trading rules are supplied to the model

Rules are supplied as prompt text generated from the active plan record — the plan's entry conditions, excluded conditions, stop-loss rule and minimum RR are interpolated into the prompt (`build_vision_prompt`). The model is asked to report observations (structure, zones, sweeps, order blocks, FVGs) and a per-rule checklist, not to produce trade numbers. All numbers are derived downstream by `risk_engine.py`.

### 6.4 How risk/reward calculations work

`calculate_trade` (`backend/risk_engine.py:116`) takes direction, entry, stop loss, take profit, account balance, risk %, pip size and pip value per lot. It validates level geometry (`validate_levels`, lines 99–113), computes risk pips = |entry − SL| / pip size, reward pips = |TP − entry| / pip size, RR = reward / risk, risk amount = balance × risk %, and position size in lots = risk amount / (risk pips × pip value per lot). It vetoes when RR < plan minimum or risk % > plan maximum. `minimum_rr` must be ≥ 1.0 at plan creation. The daily trade limit (`max_trades_per_day`) is enforced by the monitoring loop, not by the risk engine.

### 6.5 How the application validates AI-generated analysis

Four layers: (1) strict JSON parsing into a Pydantic model — malformed output is a 502, never a guessed verdict; (2) rule evaluation against the plan — the model's checklist is checked condition by condition, and unknown condition keys are reported as unevaluated rather than assumed; (3) engine re-validation of every proposed level — a veto means no trade; (4) feed cross-check in the monitoring loop — a vision observation that contradicts the market-data feed is a hold veto. In the backtest engine, conditions the engine cannot detect are reported as unevaluated and can never trigger a trade.

### 6.6 How OANDA market data is obtained

- **Pricing (verified outside the backend):** `GET /v3/accounts/{id}/pricing` on `api-fxpractice.oanda.com` via the stored token; the operator reports live prices fetched on 8 Dec 2026.
- **Candles (not wired):** the backend feed adapter (`RestFeedAdapter`, `backend/feed.py:192`) expects generic `GET {base}/price` and `GET {base}/candles` shapes that OANDA does not return. OANDA's candle endpoint is `GET /v3/accounts/{id}/candles?instrument=EUR_USD&granularity=M15&count=N`, which returns `{"candles": [...]}` with a different candle shape (mid/open/high/low/close, `complete` flag, `time`, `volume`). No adapter for this shape exists in the repo. Until one is written, live monitoring ticks and live backtests cannot consume real OANDA candles through the backend.
- **Account lookup:** `GET /v3/accounts` (verified outside the backend; account `101-001-41233579-001`).

### 6.7 How backtesting works

See section 2.7. In brief: causal structure detection over a candle list, per-bar signal evaluation with no lookahead, fill at the next bar's open, engine veto on every proposal, Phase 3 management rules, one trade at a time, results stored separately from the journal and never counted in live performance. The run record carries the note: "Backtest results describe the tested history only — past performance is not a promise of future results. Fills are at the next bar's open with no slippage or commission modelled."

### 6.8 How orders are created, validated and executed

1. The trader places an order from a trade plan (`POST /broker/orders` with a plan id) or from manual levels, or confirms a monitoring entry with `place_order=true` (paper only).
2. `backend/execution.py` is the only path: idempotency check → risk-engine re-validation under the plan's rules → routing.
3. Paper: `PaperBroker` fills market orders at the requested price and limit orders on a crossing tick (`POST /broker/tick` or a crossing `current_price`).
4. Live (practice): `OandaBroker.place_order` (`backend/broker.py:634`) checks `_require_live_enabled` (credentials + `LIVE_TRADING_ENABLED=true` + per-order confirmation), then POSTs to `/v3/accounts/{id}/orders` and parses `orderCreateTransaction` for the order id. Cancels and closes map to the corresponding v20 endpoints.
5. Closing a position computes the outcome in R, writes exactly one journal entry (`source: broker_close`), and closes the linked trade plan with that outcome.

### 6.9 What prevents accidental live trading

The nine gates enumerated in section 2.11. The strongest structural facts: live trading is off by default (`LIVE_TRADING_ENABLED=false`), the code path cannot be reached without credentials in the environment, a refused live order is never downgraded to paper, and the monitoring loop cannot place a live order at all.

### 6.10 Missing safeguards (important)

1. **No authentication.** Anyone who can reach the backend URL can place orders (paper or, if the deployment has live credentials and the flag on, live). This dwarfs the in-code gates: the gates assume a trusted single user.
2. **No rate limiting or request throttling** on any endpoint, including order placement and the vision endpoint (which spends real API money per call).
3. **No per-order value cap beyond the plan's max risk %.** The plan's max risk is the only monetary bound; there is no global daily loss limit, no account-balance guard, and no kill-switch endpoint.
4. **No confirmation on closing a live position** beyond the enable flag (see 2.11, design choice).
5. **No idempotency key on the HTTP layer.** Idempotency is enforced only per trade plan (`find_order_for_trade_plan`); a double-submitted manual-levels order (no plan id) could create two orders if the client retries.
6. **No reconciliation.** Paper positions and OANDA positions are never reconciled against the broker; if OANDA rejects or partially fills an order, the backend's parsing raises `BrokerError`, but there is no retry, no state reconciliation, and no alerting beyond the error response.
7. **Vision output is trusted after schema validation.** The model could hallucinate levels that pass schema validation; the only downstream checks are the plan's rule evaluation and the risk engine's geometry/RR checks. There is no sanity check against the live feed price for analysis screenshots (the feed cross-check exists only in the monitoring loop).
8. **No audit log of who did what.** The journal records trade outcomes, but there is no request log, no admin log, and no record of key/order actions beyond the stores themselves.
9. **JSON-file storage has no locking.** Concurrent writes rewrite whole files; two simultaneous writes can lose data (see section 8).

---

## 7. DEPLOYMENT AND INFRASTRUCTURE

### 7.1 Vercel project (frontend)

- **URL:** https://my-trading-ai-by-muse-adamtechboy.vercel.app
- **Live check (9 Dec 2026, ~09:40 WAT, two separate requests):** HTTP **302** → `Location: https://vercel.com/sso-api?...`, then the Vercel login page (HTTP 200, title "Login – Vercel"). The body contains **zero occurrences of "Trading AI"**.
- **Interpretation:** the deployment exists but has **Vercel Deployment Protection (SSO) enabled** — only logged-in Vercel team members can reach it. The app is **not publicly served**. Whether the underlying build is healthy **cannot be determined without logging in** (out of scope for this audit; no browser/login was used). This was consistent across two requests with different nonces, so it is not transient.
- **Repo config:** none. No `vercel.json` exists; Vercel would use Next.js defaults (`npm run build` / `next start`). The frontend's API base is `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`); for the deployed frontend this must be set in the Vercel dashboard to the Render URL — **not verifiable from the repo**.

### 7.2 Render service (backend)

- **URL:** https://my-trading-ai-by-muse.onrender.com
- **Live checks (9 Dec 2026, ~09:40 WAT):**
  - `GET /health` → HTTP **200**, 0.77 s, body `{"status":"ok","service":"trading-ai-backend","version":"0.8.0"}` — **exactly matches the local code version**. Headers confirm the stack (`x-render-origin-server: uvicorn`, `Server: cloudflare`).
  - `GET /` → HTTP **404**, body `{"detail":"Not Found"}` — expected; no root route exists in `main.py`.
  - `GET /docs` → HTTP **200**, title "Trading AI API - Swagger UI" — the interactive API docs are publicly reachable with no auth.
  - A `HEAD` request to `/health` returns 405 (GET-only), as expected.
- **Runtime: Docker or native Python — Not verified.** The repo contains `backend/Dockerfile` (`FROM python:3.12-slim`, `COPY requirements.txt`, `pip install`, `COPY . .`, `EXPOSE 8000`, `CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]`) but **no `render.yaml`**, so the Render service must have been configured in the dashboard. Whether Render runs the Dockerfile or a native Python environment is not observable from the repo or from public HTTP.
- **Port note:** the Dockerfile hard-codes port 8000 and does not read Render's `$PORT` environment variable. The service answers on its public URL, so whatever is deployed works; but if the service is ever re-created from the Dockerfile without dashboard port mapping, this is a likely failure point. **Not verified** either way.
- **Build/start commands (from the Dockerfile):** build `pip install --no-cache-dir -r requirements.txt`; start `uvicorn main:app --host 0.0.0.0 --port 8000`. Single-stage image, no healthcheck, no non-root user.
- **Environment variables (names only; values never inspected, dashboard-side and Not verified):** `CORS_ORIGINS`, `OPENAI_API_KEY`, `OPENAI_BASE_URL`, `OPENAI_VISION_MODEL`, `VOICE_STT_MODEL`, `VOICE_TTS_MODEL`, `VOICE_TTS_VOICE`, `FEED_PROVIDER`, `FEED_API_KEY`, `FEED_BASE_URL`, `OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, `OANDA_BASE_URL`, `LIVE_TRADING_ENABLED`, `PAPER_ACCOUNT_BALANCE`, `NOTIFY_WEBHOOK_URL`, `SUPABASE_URL`, `SUPABASE_ANON_KEY`, `SUPABASE_SERVICE_ROLE_KEY`, `API_HOST`, `API_PORT`. Whether any of these are actually set on Render is **Not verified**. If `OPENAI_API_KEY` is unset, the deployed `/analysis/screenshot` and voice endpoints return 503; if `CORS_ORIGINS` is unset, the deployed frontend cannot call the backend from the browser at all (see 7.3).

### 7.3 CORS configuration

- Local code (`backend/main.py:142–153`): origins from `CORS_ORIGINS` env var, default `http://localhost:3000`; `allow_headers=["*"]`; `allow_methods=["GET", "POST", "PUT", "DELETE"]` locally, `allow_methods=["*"]` at the remote head `243bca6` (the 9 Dec CORS-preflight fix — the only difference between the local tree and the remote head).
- **The production Vercel origin is not in the code default.** For the live frontend to call the live backend, `CORS_ORIGINS` must include `https://my-trading-ai-by-muse-adamtechboy.vercel.app` in the Render dashboard. That setting is **Not verified**. If it was never set, browser calls from the Vercel app would be blocked by CORS even though both services are up.

### 7.4 Frontend-to-backend communication

- The frontend calls `NEXT_PUBLIC_API_URL` (default `http://localhost:8000`). The deployed frontend must have this set to `https://my-trading-ai-by-muse.onrender.com` in the Vercel dashboard — **Not verified**.
- **End-to-end communication between the deployed frontend and backend is Not verified**: the Vercel app is behind SSO login, so no public check of the frontend calling the backend is possible, and the CORS setting that would allow it is dashboard-side.

### 7.5 Supabase connection status

- **Not connected.** No Supabase client exists in the code. The project host is live: `GET [supabase project url removed in R7]/` → HTTP 404 `{"error":"requested path is invalid"}` (Cloudflare), and `GET /auth/v1/health` → HTTP 401 `{"message":"No API key found in request"}` — confirming the Supabase Auth service for this project is up. No key was supplied and no data was accessed. Whether the schema in `supabase/schema.sql` has been applied to this project is **Not verified** (it cannot be checked without credentials, which were not requested).

### 7.6 Known deployment errors and their causes

- **CORS preflight failure (fixed 9 Dec 2026):** the remote head commit `243bca6` ("Fix CORS preflight methods for deployed frontend") widened `allow_methods` to `["*"]`. Cause: the restricted method list did not cover the browser's preflight for some frontend request. The fix is deployed (it is the remote head) but the local tree does not contain it.
- **Vercel SSO login gate (current):** the frontend URL redirects to Vercel login. Cause: Vercel Deployment Protection is enabled on the project. This is a setting, not a build failure — but it means the "production frontend" is not production-public.
- **No other deployment errors could be established from evidence.** Render logs, Vercel build logs and dashboard settings were not accessible to this audit.

---

## 8. TESTING AND RELIABILITY

### 8.1 Existing automated tests

- **Backend:** 11 test files, **160 tests, all passing** (verified by the auditor, `pytest backend/ -q`, 3.17 s, 1 pre-existing anyio deprecation warning). Test counts by file (grep of `def test_`): `test_analysis.py` 14, `test_backtest.py` 14, `test_broker.py` 16, `test_execution.py` 7, `test_monitoring.py` 21, `test_notifications.py` 11, `test_performance.py` 9, `test_risk_engine.py` 9, `test_strategies.py` 14, `test_trade_plans.py` 19, `test_voice.py` 21 (sum 155 by grep; pytest reports 160 because of parametrised cases).
- **Frontend:** **no tests at all.** No test framework, no test files, no test script in `frontend/package.json`. The frontend was verified only by `next build` (which has been run locally at least once — a `.next/` output directory exists) and by the builder's reported checks.
- **No end-to-end tests, no load tests, no contract tests** between frontend and backend.

### 8.2 Features that have actually been tested

- All risk maths, vetoes, lifecycle transitions, monitoring state transitions, voice command grounding and risk refusals, journal exactly-once semantics, performance metric maths, backtest determinism and no-lookahead, paper broker fills and the execution gate (idempotency, veto, live refusal) — all via mocked providers (`MockVisionProvider`, `MockVoiceProvider`) or the simulated feed.
- **What has NOT been tested:** any call against a real provider through the backend (vision, STT, TTS, OANDA pricing/candles/orders); any browser click-through of the frontend tabs; the deployed frontend calling the deployed backend; CORS behaviour; concurrent access; restart/data persistence on Render.

### 8.3 Known bugs (found and fixed during development, per the build record)

- Phase 2: bad uploads initially returned 503 before validation — fixed (validate upload first, then 503 for missing key).
- Phase 4: a fully formed setup needed a second identical tick to confirm — fixed (WAITING evaluation chains in the same tick).
- Phase 5: malformed proxy env made the webhook HTTP client raise `InvalidURL` outside the catch — fixed (`trust_env=False`, broader handling); and a confirmation-notification bug reading lots from the wrong object — fixed.
- Phase 6: test fixtures wrote into the real `backend/data/runtime/` directory (16 journal entries, 15 notifications) — fixed (fixtures override stores with temp stores; polluted files deleted).
- **No open bugs were found in the current code by this audit.** The audit did not run a bug hunt beyond the test suite and source inspection.

### 8.4 Broken integrations

- **Live feed:** broken in the sense that no real provider is wired — live mode 503s by design until `FEED_API_KEY` is set, and even with a key the generic adapter shapes do not match OANDA. See 2.8.
- **Supabase:** not integrated at all (schema file only).
- **Vercel frontend:** not publicly reachable (SSO gate).
- **CORS:** the production origin is not in the code default; dashboard setting unverified.

### 8.5 Performance and reliability concerns

1. **JSON-file stores rewrite the whole file on every write with no locking.** Under concurrent requests (two tabs, two users, or a retry storm) writes can interleave and lose data. There is no WAL, no transaction, no file lock.
2. **No caching.** `GET /performance` recomputes from the full journal on every call; `GET /strategies` and list endpoints re-read whole files.
3. **Render ephemeral disk.** All runtime data lives on the instance's local disk; a redeploy, restart or scale event loses strategies, plans, sessions, journal, backtests and paper positions. The seed `strategies.json` is committed, so only the default plan survives.
4. **Vision calls are synchronous and unbounded in latency** from the client's perspective: a slow model response holds the request open with no timeout surfaced to the user beyond the HTTP client's default.
5. **No rate limiting** anywhere, so the vision/voice endpoints can be driven to spend real API money by anyone who can reach the backend.
6. **Frontend has no retry or polling.** A transient backend failure shows an error banner and the user must retry manually.

### 8.6 Missing error handling

- `backend/main.py` has no global exception handler beyond FastAPI's defaults; unexpected errors surface as 500s with default bodies.
- The OANDA adapter raises `BrokerError` on any v20 failure, but there is no retry, no circuit breaker, and no reconciliation after a partially applied order.
- Voice audio larger than 10 MB and non-image uploads are rejected with 422/413-style errors (validated), but the frontend's error text for these paths is generic.
- If a JSON store file is corrupted, `_load` behaviour is not obviously defensive — the storage investigator's report notes this as a gap to confirm (see handover notes). The auditor did not test corruption handling.

---

## 9. SECURITY REVIEW

### 9.1 API key protection

- **In code: good.** Keys are read from environment variables only (`os.environ.get` in `vision.py:142`, `voice.py:183`, `feed.py:300`, `broker.py:567–568`). `.env.example` contains placeholders only. `.gitignore` covers `.env`, `.env.local`, `.env.*.local`. No hardcoded key was found by grep across `backend/` and `frontend/` (excluding `node_modules`).
- **In process: one reported incident.** An OpenAI secret key was pasted into chat on 8 Dec 2026; the operator's record states it was revoked and replaced with a fresh key submitted via secure entry, which was then verified working. This audit cannot verify the revocation from source; the second partner should confirm the exposed key is revoked in the OpenAI dashboard and treat any key that appears in chat history as compromised. The same applies to a GitHub personal access token pasted in chat on 7 Dec 2026 (operator's record states it was revoked).

### 9.2 Supabase Row Level Security

- The schema enables RLS on all five tables with one `for all` policy per table scoped to `auth.uid()`. That is correct as a starting point. **But it currently protects nothing**: the schema is not connected, there is no auth system, and no code path populates `auth.uid()`. If the backend is ever connected with the service-role key, RLS is bypassed by design and the backend must enforce scoping itself.

### 9.3 Authentication

- **None exists.** See 3.3. This is the highest-severity finding: the deployed backend is a fully open API (including order placement and deletes) to anyone who discovers the Render URL, and the Swagger UI is public. The Vercel SSO gate protects the frontend, not the API.

### 9.4 CORS

- Origins are restricted by the `CORS_ORIGINS` env var (default `http://localhost:3000`); headers are `*`; methods are `*` at the remote head. The origin restriction is the only browser-level control, and its production value is dashboard-side and unverified. `allow_headers=["*"]` is permissive but normal for a JSON API.

### 9.5 Broker credentials

- Env-only, read at adapter construction (`OandaBroker.from_env`, `backend/broker.py:560`). The token is never logged, never returned by any endpoint, and never stored in the JSON stores. The OANDA account id (`101-001-41233579-001`, operator-reported) is an identifier, not a secret, and is safe to use in API paths.
- **Gap:** whether `OANDA_API_KEY` is set on Render is unknown; if it is set together with `LIVE_TRADING_ENABLED=true`, the live gate is armed for anyone who can call the API (see 9.3).

### 9.6 Trading execution safeguards

- The nine gates in 2.11 are real and tested. The residual risks are: no authentication (9.3), no global loss limit or kill-switch, no per-order confirmation on live position closes (design choice), no idempotency key for manual-levels orders, and no reconciliation with the broker.

### 9.7 User data privacy

- Chart images are never stored. Voice recordings are stored on local disk (gitignored) only when the trader opts in, with a visible recording indicator and a delete path (`DELETE /voice/sessions/{id}` removes transcript, recordings and journal link; journal entries survive). The journal and performance data are the trader's own trades.
- **Gaps:** no export function exists (the docs require export and delete; only delete exists); voice recordings on Render's ephemeral disk are neither backed up nor reliably deleted on redeploy; there is no privacy policy, no data-retention statement, and no consent flow beyond the recording opt-in checkbox. If the product is sold to the public, selling signals/advice may be regulated financial advice — the docs flag this, but no legal review is recorded anywhere in the repo.

### 9.8 Risks of exposing sensitive information

- The public Swagger UI (`/docs`) exposes the full API surface, including order placement, to anyone.
- Error messages are descriptive (by design, for a single-user tool) and can leak internal details such as file paths and provider configuration state (e.g. "Vision provider not configured" tells an attacker the backend has no OpenAI key).
- The frontend's error banners print the backend URL, which is fine for a single user but aids discovery for an attacker.

---

## 10. CURRENT PROJECT STATUS

| Feature | Current state | Evidence | What remains | Priority |
|---|---|---|---|---|
| Strategy CRUD + activation | Working | `backend/store.py` `StrategyStore`, `backend/main.py` routes, `test_strategies.py` 14 tests passing | Supabase migration; multi-user scoping | Medium |
| Chart screenshot analysis + vision provider | Partially working | Pipeline complete and tested with mocks (`test_analysis.py` 14 tests); vision provider refuses 503 without key; real-provider path never exercised through the backend | Set `OPENAI_API_KEY` on Render; run one real analysis end-to-end; add feed-price sanity check | High |
| Risk engine + RR enforcement | Partially working | `backend/risk_engine.py`, `test_risk_engine.py` 9 tests; worked example exact (20/40 pips, RR 1:2, $100, 0.50 lots). **Bug (addendum):** when entry == stop loss, `calculate_trade` calls `position_size_lots` with `risk_pips=0` after `validate_levels` already vetoed, raising an uncaught `ValueError` → HTTP 500; reachable via `/risk/calculate`, `/analysis/screenshot`, `/trade-plans`, monitoring ticks and the execution gate; only the backtest guards `risk_pips <= 0`. Tiny entry–SL distances that round to 0.00 pips hit the same path. Also: direct `/risk/calculate` without `strategy_id` accepts any `min_rr > 0` (e.g. 0.5) — the ≥1.0 floor applies only to saved plans. | Fix the zero-risk-pips crash (guard before sizing); consider a global daily loss limit | **Critical** |
| Trade plans + lifecycle | Partially working | `backend/trade_plans.py`, `test_trade_plans.py` 19 tests; lifecycle transitions enforced. **Correction (addendum):** the trailing rule is text only — neither `monitoring._advance_managing` nor `backtest._manage_bar` ever moves the stop loss beyond entry after TP1; the only stop-loss move implemented is to breakeven. | Implement trailing or remove the claim; end-to-end plan creation from a real vision analysis | Medium |
| Monitoring loop state machine | Partially working | `backend/monitoring.py`, `test_monitoring.py` 21 tests; tick-driven only, no live feed, no screen-sharing | Wire OANDA candles adapter; live tick path test; WebRTC/screen-sharing is a later phase | High |
| Voice sessions + commands + TTS/STT | Partially working | `backend/voice.py`, `backend/voice_commands.py`, `test_voice.py` 21 tests (mocked); risky-command refusals tested; recording opt-in. **Limitation (addendum):** risky-command matching is substring/phrase-list only (`_RISKY_COMMANDS`) — variants outside the listed phrases (e.g. "risk ten percent") are not refused, they fall through to the unknown-command reply. Continuous mode is a stored flag only; nothing enforces push-to-talk vs continuous. | Real STT/TTS call through the backend; export function; storage bucket; broaden risky-command matching | Medium |
| Journal | Working | `JournalStore`, `test_performance.py`/`test_trade_plans.py` exactly-once close semantics | Supabase table; `trade_plan_id` link in schema | Medium |
| Performance metrics | Partially working | `backend/performance.py`, `test_performance.py` 9 tests; computed from live journal only. **Bug (addendum):** `performance.py:42` `LIVE_SOURCES = {"trade_plan_close", "monitoring_exit", "voice_log"}` omits `"broker_close"`, so every paper position close (journaled at `main.py:2673,2687`) is invisible to `GET /performance` — live-trade results are silently under-counted. Live OANDA closes write no journal entry at all, so they are missing from both journal and performance. No test covers the `broker_close` → performance path. | Add `"broker_close"` to `LIVE_SOURCES` (and write journal entries on live closes); decide snapshots vs live computation | **High** |
| Backtesting engine | Partially working | `backend/backtest.py`, `test_backtest.py` 14 tests; deterministic, no lookahead, fills at next open; simulated only. **Addendum:** no daily-trade-limit enforcement in the backtest, and no slippage/commission modelling (stated in `BACKTEST_NOTE`). | Real-candle backtest via OANDA adapter; slippage/commission modelling; daily-limit enforcement | Medium |
| Market data feed — simulated | Working | `SimulatedFeed` deterministic seeded walk; labelled simulated everywhere | None (keep as the test/paper default) | Low |
| Market data feed — live (OANDA) | Not implemented | `RestFeedAdapter` generic shapes do not match OANDA; no OANDA candles adapter exists; live mode 503s | Write `OandaFeedAdapter` (pricing + candles), test against practice account | High |
| OANDA broker adapter | Partially working | `OandaBroker` v20 skeleton in `backend/broker.py`; account + live prices verified outside the backend; **no live call made through the backend**. **Addendum:** live position close writes no journal entry and closes no trade plan; `list_orders` returns PENDING orders only (filled/cancelled live orders invisible via the list endpoint); live positions report SL/TP as `0.0` and no unrealised P&L in R; `get_order` detects "not found" by substring `"404" in str(exc)` (fragile). | Practice-run checklist in `backend/README.md`: account lookup, live prices, order parsing (`orderCreateTransaction`); fix live-close journaling; fix list/position reporting | High |
| Paper broker | Working | `PaperBroker`, `test_broker.py` 16 tests; deterministic fills | Reconciliation against live broker later | Low |
| Execution gate | Working | `backend/execution.py`, `test_execution.py` 7 tests; idempotency → re-validation → routing | Idempotency key for manual-levels orders | Medium |
| Live trading safety controls | Partially working | 9 gates in place and tested; **no authentication**; no global loss limit; no kill-switch | Add auth first; then a kill-switch endpoint and a daily loss limit | **Critical** |
| Notifications | Working | `backend/notifications.py`, `test_notifications.py` 11 tests; inline creation; optional webhook | Push delivery (webhook only); no email/push | Low |
| Frontend tabs + API wiring | Working | All 10 tabs API-wired (`frontend/lib/api.ts`, 1,104 lines); no placeholder tab; `next build` passes | Browser click-through test; frontend tests; fix stale `frontend/README.md` | Medium |
| Supabase database | Not implemented | Schema file only (`supabase/schema.sql`, 5 tables); no client code; missing 6+ tables | Add missing tables, client layer, auth, storage bucket | **Critical** |
| Authentication | Not implemented | No auth anywhere; public Swagger UI; open API | Add Supabase Auth (frontend login + backend JWT verification) before any public use | **Critical** |
| Vercel frontend deployment | Partially working | Deployed but behind SSO login (HTTP 302 → Vercel login, 0 occurrences of "Trading AI") | Disable Deployment Protection for the public app (or keep it and treat the URL as private); set `NEXT_PUBLIC_API_URL`; verify build | High |
| Render backend deployment | Working | `/health` 200, version `0.8.0`; `/docs` 200 | Verify env vars (`OPENAI_API_KEY`, `OANDA_*`, `CORS_ORIGINS`); decide Docker vs native; fix hard-coded port 8000 / `$PORT` | High |
| Supabase project | Not verified | Host reachable (`/auth/v1/health` 401 "No API key"); schema application status unknown | Apply schema (after adding missing tables); confirm via dashboard | Medium |
| Domain | Not implemented | No domain configured; no registrar choice recorded | Choose domain; point DNS; configure in Vercel/Render | Low |
| Live screen-sharing / WebRTC | Not implemented | Design docs only; no code | Later phase; do not fake it | Low |
| Voice recording export | Not implemented | Docs require export; only delete exists | Add export endpoint | Low |

---

## 11. RECOMMENDED DEVELOPMENT ROADMAP

### 11.1 Critical fixes (do these before anything public)

1. **Add authentication.** Wire Supabase Auth (or another provider) into the frontend login and verify JWTs on every backend endpoint. Until this exists, the deployed API is open to anyone who finds the Render URL, and every live-trading gate is bypassable.
2. **Make the frontend publicly reachable or keep it private deliberately.** Disable Vercel Deployment Protection if the app is meant to be public; if it is meant to stay private, record that decision and stop calling the Vercel URL the production frontend.
3. **Verify the Render environment.** Confirm `OPENAI_API_KEY`, `OANDA_API_KEY`, `OANDA_ACCOUNT_ID`, and `CORS_ORIGINS` (including the Vercel origin) are set on Render. Without `CORS_ORIGINS`, the live frontend cannot call the backend from the browser.
4. **Apply the remote CORS fix locally.** Merge commit `243bca6` (`allow_methods=["*"]`) into the local tree so the local tree and the remote head match again.
5. **Fix the Dockerfile port.** Read `$PORT` (Render's convention) instead of hard-coding 8000, or record explicitly that Render is configured natively and the Dockerfile is unused. Add a healthcheck and a non-root user.
6. **Add a kill-switch and a global daily loss limit** to the execution gate, so a runaway loop or a bad plan cannot keep placing orders.

### 11.2 Database integration

1. Add the missing tables (`trade_plans`, `monitoring_sessions`, `notifications`, `backtests`, `broker_orders`, `broker_positions`) and the missing indexes, `updated_at` triggers, and the `trade_plan_id` / `monitoring_session_id` links on `journal_entries`.
2. Implement the Supabase client layer behind the store interfaces in `backend/store.py` (same method names), add `supabase-py` to `requirements.txt`, and set `SUPABASE_URL` / `SUPABASE_ANON_KEY` / `SUPABASE_SERVICE_ROLE_KEY`.
3. Move voice recordings to a private Supabase Storage bucket with per-user policies; implement delete and export.
4. Decide the performance model (live computation vs daily snapshots) and drop or populate `performance_snapshots` accordingly.
5. Migrate the seed plan from `backend/data/strategies.json` into the `strategies` table as the default plan. No other data needs migrating (runtime dir was empty at audit time).

### 11.3 Core AI functionality

1. Run one real chart analysis end-to-end through the deployed backend with the OpenAI key set, and record the result.
2. Add a feed-price sanity check on analysis screenshots (reject or flag levels that are far from the live price).
3. Add a timeout and a cost guard on the vision endpoint (per-user rate limit, maximum analyses per day).
4. Keep the strict JSON parsing and the engine-veto-wins rule; do not relax them for convenience.

### 11.4 Market data

1. Write an `OandaFeedAdapter` in `backend/feed.py` implementing the `Feed` interface against the v20 practice endpoints (`/pricing` for ticks, `/candles` for history), including the OANDA candle shape and the `complete` flag.
2. Test it against the practice account (`101-001-41233579-001`) with real prices and real candles.
3. Run the first live backtest on real OANDA candles and compare its output with the simulated backtest.
4. Only then enable live monitoring ticks.

### 11.5 Voice

1. Run one real voice turn end-to-end through the deployed backend (STT → grounded command → TTS).
2. Add the export function required by `docs/VOICE.md`.
3. Move recordings to Supabase Storage (see 11.2).
4. WebRTC live voice/screen-sharing remains a later phase; do not build it until the HTTP voice path is proven.

### 11.6 Backtesting

1. Live-candle backtest (see 11.4).
2. Add slippage and commission modelling as an explicit option (currently not modelled).
3. Add a comparison view: simulated vs live backtest on the same plan.

### 11.7 Broker practice trading

1. Follow the practice-run checklist in `backend/README.md`: account lookup through the backend, live prices through the backend, then a single small practice order, verifying the `orderCreateTransaction` / `orderFillTransaction` parsing.
2. Add reconciliation: periodically compare backend positions with OANDA positions and surface mismatches.
3. Add an idempotency key to `POST /broker/orders` for manual-levels orders.

### 11.8 Live trading (if appropriate)

**Do not enable live trading until authentication (11.1.1), the kill-switch/loss limit (11.1.6), the OANDA practice run (11.7), and a legal check on selling signals/advice are all done.** When (and only when) those are done: use a separate OANDA live account and token (practice credentials must never be reused for live), keep `LIVE_TRADING_ENABLED=false` as the default, require per-order confirmation, start with the smallest allowed size, and log every live order to the journal.

### 11.9 Deployment and monitoring

1. Add `render.yaml` and `vercel.json` to the repo so deployments are reproducible from source instead of dashboard-only settings.
2. Add structured logging and a request log; add an uptime check on `/health` and an alert on 5xx.
3. Add frontend tests (at minimum: tab rendering, API client error handling) and one end-to-end smoke test (frontend → backend `/health`).
4. Fix the stale `frontend/README.md` (it says 8 tabs and calls Journal/Performance placeholders — both wrong).
5. Set up CI (run `pytest` on every push; run `next build` on every push).

---

## 12. YOUR HONEST TECHNICAL VERDICT

### 12.1 What is genuinely working

- **The deterministic core is real and well-tested.** The risk engine, the plan lifecycle, the monitoring state machine, the backtest engine, the performance maths, the execution gate and the paper broker are implemented in code, covered by 160 passing tests, and built on a consistent principle: deterministic code, never the model, decides numbers, vetoes and state transitions. The worked example reproduces exactly (20 pips risk, 40 reward, RR 1:2, $100, 0.50 lots).
- **The backend is deployed and answering.** Render `/health` returns 200 with version `0.8.0`, matching the code. The API surface (51 endpoints) is coherent and fully typed.
- **The frontend is fully wired.** All 10 tabs call the real API; no tab is a visual placeholder. The API client is typed and contains no duplicated risk maths.
- **Safety thinking is present in the code.** The execution gate order, the live-trading gates, the 503-instead-of-fake behaviour, the recording opt-in, and the exactly-once journal semantics are all deliberate and tested.

### 12.2 What is only a visual interface (or a skeleton)

- **The live market-data feed.** The UI offers "live" mode, but no real provider is wired; live mode refuses with 503, and the generic adapter does not match OANDA.
- **The OANDA broker adapter.** A skeleton with the right endpoints and gates, but no live call has ever been made through the backend. Order parsing against the real v20 API is unverified.
- **The deployed frontend.** It exists on Vercel but serves a login page to the public; nobody outside the Vercel team can see it.
- **Supabase.** A schema file and a project host, but no client code, no auth, no data.
- **Live screen-sharing / WebRTC.** Design docs only.
- **The vision and voice paths.** Complete code, tested with mocks, but never exercised against the real provider through the backend.

### 12.3 The biggest technical blocker

**There is no authentication, and the deployed API is public.** That single gap makes every other safeguard conditional: the live-trading gates, the paper/live separation, the per-user RLS policies, and the privacy of the journal all assume a trusted single user, but the Render backend will answer anyone. The second blocker, closely behind, is **storage**: the product's data lives in JSON files on an ephemeral Render disk, so a redeploy wipes it. Both must be fixed before the product is shown to anyone else, let alone sold.

### 12.4 What to avoid

- **Do not enable live trading** (or set `LIVE_TRADING_ENABLED=true` on Render) until auth, the kill-switch, the practice run, and the legal check are done.
- **Do not put keys in chat or in the repo.** The two paste incidents are recorded in the project history; treat any pasted key as compromised and revoke it.
- **Do not relax the strict JSON parsing or the engine-veto-wins rule** to make the vision path "work better" — those are the load-bearing safety properties.
- **Do not present the Vercel URL as a live product** while Deployment Protection is on.
- **Do not sell win-rate promises.** The backtest note is correct: past performance is not a promise of future results. No system can guarantee a win rate, and selling signals/advice to the public raises financial-advice regulation questions that must be checked before taking money.
- **Do not add features on top of the JSON stores.** Every new feature that stores data should go through the Supabase layer once it exists; otherwise the migration debt grows.

### 12.5 The next five development tasks (in order)

1. **Add authentication** (Supabase Auth: frontend login + backend JWT verification on all 51 endpoints) — unblocks everything public.
2. **Verify the Render environment and the Vercel deployment** (env vars, `CORS_ORIGINS`, `NEXT_PUBLIC_API_URL`, Deployment Protection decision) — makes the deployed product actually usable.
3. **Write the OANDA feed adapter and run the first live backtest on real candles** — turns the monitoring loop from tick-driven to market-driven.
4. **Run the OANDA practice-order checklist through the backend** (account lookup → live prices → one small practice order, verifying `orderCreateTransaction` parsing) — proves the broker adapter against the real API.
5. **Migrate storage to Supabase** (missing tables, client layer, auth scoping, storage bucket for voice) — makes data survive redeploys and supports more than one user.

---

## HANDOVER NOTES FOR THE SECOND AI PARTNER

### Most important technical facts

- **Repo:** https://github.com/AdamTechboy/My-Trading-AI-by-muse, branch `main`. Remote head `243bca6` (9 Dec 2026 08:50 UTC, "Fix CORS preflight methods for deployed frontend"); local tree at audit time matches `63d6754` (Phase 7). The only diff is one line in `backend/main.py`: `allow_methods=["GET","POST","PUT","DELETE"]` (local) vs `["*"]` (remote). **Sync the local tree to the remote head before making changes, and do not push from a stale tree.**
- **Local source:** `/home/hatch/workspace/trading-ai/` — this is **not** a git checkout (no `.git` directory). The sync record `/home/hatch/workspace/trading-ai.muse-github-snapshot-sync.json` is the source of truth for what was pushed; **do not touch it**.
- **API version:** `0.8.0` (in `backend/main.py:137` and live on Render `/health`).
- **Tests:** 160 backend tests, all passing (`~/workspace/trading-ai/backend/.venv/bin/python -m pytest ~/workspace/trading-ai/backend/ -q`). Frontend has no tests.
- **Production:** frontend https://my-trading-ai-by-muse-adamtechboy.vercel.app (behind Vercel SSO login — not public); backend https://my-trading-ai-by-muse.onrender.com (`/health` 200, version `0.8.0`, `/docs` public); Supabase [supabase project url removed in R7] (host reachable; schema status unverified).
- **Provider keys:** OpenAI key verified working outside the backend (100 models, incl. `gpt-4o`, `whisper-1`, `tts-1`); OANDA practice token + account `101-001-41233579-001` verified outside the backend (live prices fetched 8 Dec 2026). Whether either key is set in the Render dashboard is **Not verified**. Keys are env-only; never paste them in chat or commit them.
- **The one rule that matters most:** deterministic code decides risk, vetoes, state and outcomes; the AI model only observes. Never let the model set a number, and never let a vetoed setup become a trade.

### Architectural decisions (do not reverse without a reason)

1. **Risk engine is the single source of truth** (`backend/risk_engine.py`). No risk maths in the frontend (`frontend/lib/api.ts`).
2. **Engine veto always wins** over the model's proposal and over the monitoring loop.
3. **No provider key → HTTP 503, never a fabricated result.** Mocks exist only in tests (`backend/vision_mock.py`, `backend/voice_mock.py`).
4. **Simulated data is labelled simulated everywhere** (feed quotes, backtest notes, voice replies).
5. **One journal** for live trade closes; backtests are stored separately and never counted in performance.
6. **Execution gate order is fixed:** idempotency → re-validation → routing. Live requires credentials + `LIVE_TRADING_ENABLED=true` + per-order confirmation, and a refused live order is never downgraded to paper.
7. **Recording is off by default**; transcript is always stored; voice is never the only record.
8. **Stores share method names** so Supabase can replace them behind the same interface (`backend/store.py` docstrings).

### Unresolved questions (for the owner, not for guessing)

- Path 1 (prove it live locally first) vs Path 2 (deploy now) — the owner has not answered. Note: the product is already deployed, so the fork is partly moot; the live proofs (real analysis, real voice turn, real-candle backtest, first practice order) are still outstanding either way.
- Supabase project creation and keys: the project host exists, but whether the schema has been applied is unverified, and the missing tables have not been designed.
- Domain name and registrar: not chosen.
- Which strategies ship first beyond ICT/SMC: not decided.
- Interaction-mode and platform defaults (both modes; MT5 + TradingView) were chosen by the first builder and not explicitly confirmed by the owner.
- Legal: whether selling signals/advice to the public is regulated financial advice in the owner's jurisdiction — not checked.

### Exact files to inspect before making changes

| Task | Files |
|---|---|
| Any API change | `backend/main.py`, `backend/models.py` |
| Any risk change | `backend/risk_engine.py`, `backend/test_risk_engine.py` |
| Any storage change | `backend/store.py`, `supabase/schema.sql` |
| Vision/analysis | `backend/analysis.py`, `backend/vision.py`, `backend/test_analysis.py` |
| Monitoring | `backend/monitoring.py`, `docs/MONITORING_LOOP.md`, `backend/test_monitoring.py` |
| Feed / market data | `backend/feed.py`, `backend/test_backtest.py` |
| Voice | `backend/voice.py`, `backend/voice_commands.py`, `docs/VOICE.md`, `backend/test_voice.py` |
| Broker / orders | `backend/broker.py`, `backend/execution.py`, `backend/test_broker.py`, `backend/test_execution.py`, `backend/README.md` (practice checklist) |
| Backtest / performance | `backend/backtest.py`, `backend/performance.py` |
| Frontend | `frontend/lib/api.ts`, `frontend/app/page.tsx`, `frontend/components/` |
| Deployment | `backend/Dockerfile`, `backend/.env.example`, `backend/requirements.txt`, `frontend/package.json` |
| Architecture / strategy docs | `docs/ARCHITECTURE.md`, `docs/STRATEGIES.md`, `docs/VOICE.md`, `docs/MONITORING_LOOP.md` |

### What the first builder would want you to know

- The local `backend/data/runtime/` directory was empty at audit time and must stay clean: test fixtures were fixed to use temp stores, but any run that writes real runtime files should be cleaned up afterwards.
- The venv at `~/workspace/trading-ai/backend/.venv/` is the working test environment (Python 3.12). The `/tmp` venv from earlier phases is gone.
- `frontend/README.md` is stale (says 8 tabs, Journal/Performance "not here yet") — do not trust it; trust `frontend/app/page.tsx` and `frontend/lib/api.ts`.
- The monitoring loop is tick-driven, not a running process. Do not assume a background worker exists.
- The remote head moved past the local tree once already (the CORS fix). Check the remote head before every push.

---

---

## ADDENDUM — FINDINGS FROM THE BACKEND AND STORAGE/SECURITY INVESTIGATORS

*Added 9 Dec 2026 ~10:50 WAT. The two remaining investigator subagents (backend, storage/security) delivered their handoffs after the main report was written. Their findings are folded in below. Where they contradict the main report, the addendum is the correction — the affected status-table rows in §10 have been updated in place and are marked "(addendum)". Nothing in this addendum was verified by running code against a live provider; the investigators read source only (tests were not re-run by them; the auditor's own 160-pass run stands).*

### A.1 New bugs found (not in the main report)

1. **Risk-engine crash: entry == stop loss → HTTP 500 (Critical).** `risk_engine.py:calculate_trade` calls `position_size_lots(amount, risk_pips=0, …)`, which raises `ValueError("risk_pips must be positive")`, *after* `validate_levels` has already produced the veto. Reachable via `POST /risk/calculate`, `/analysis/screenshot` (model-proposed levels), `/trade-plans`, monitoring ticks, and the execution gate — none of which catch `ValueError` from `calculate_trade`. Only the backtest guards `risk_pips <= 0`. Very small entry–SL distances that round to 0.00 pips via `pips_between` (2-dp rounding) hit the same path. No test covers it. **Fix:** guard `risk_pips <= 0` before sizing and return the veto instead of raising.
2. **`broker_close` trades missing from performance (High).** `performance.py:42` `LIVE_SOURCES = {"trade_plan_close", "monitoring_exit", "voice_log"}` omits `"broker_close"`, so every paper position close (journaled at `main.py:2673,2687`) is invisible to `GET /performance`. Live OANDA closes write no journal entry at all, so they are missing from both journal and performance. No test covers the `broker_close` → performance path. **Fix:** add `"broker_close"` to `LIVE_SOURCES`, and write a journal entry (and close the linked plan) on live closes.
3. **Silent data loss on corrupt JSON store files (High).** Every store's `_load()` in `backend/store.py` catches `(OSError, json.JSONDecodeError)` and returns silently with an empty in-memory store; the next `_save()` then **overwrites the corrupt file**, permanently destroying whatever was in it. No log line, no backup, no error surfaced. `StrategyStore._load()` is slightly better (skips individual corrupt plan entries) but still silent, and a malformed document falls through to the seed file, then to the built-in default plan, with no indication data was lost. Corrupt stored entries are also skipped silently in several `main.py` helpers (`_sync_trade_plan_with_session`, `_voice_context`, `_activate_plan_if_planned`, `_close_plan_with_outcome`). **Fix:** on corrupt load, refuse to start (or quarantine the file with a backup) instead of silently discarding data.
4. **Startup crash on corrupt paper balance (Medium).** `BrokerStore._load()` (`store.py:879`) does `float(data["account"].get("balance", …))` **outside** the `try` that only wraps `json.load` — a non-numeric `balance` raises `ValueError`/`TypeError` uncaught at construction (i.e. at the first `get_broker_store()` call). Same class of bug in `__init__`: `float(os.environ.get("PAPER_ACCOUNT_BALANCE", "10000"))` raises on a non-numeric env value.
5. **No concurrency control on the JSON stores (Medium).** Each store is an in-memory dict/list plus a read-modify-write whole-file rewrite. No file lock, no threading lock, no transaction. Two concurrent requests (or two uvicorn workers, each with its own in-memory copy) can interleave load/save and lose updates — last writer wins. The temp-file + `os.replace` makes a single write atomic, not the read-modify-write cycle. No `fsync()` on the temp file or directory, so a crash/power loss can lose or truncate the just-written file — and combined with bug 3, the next start would silently discard it.
6. **Live feed with key but no base URL fails opaquely (Low).** `RestFeedAdapter.from_env` accepts an empty `FEED_BASE_URL`; calls then fail as `FeedError` (502 at the API) rather than a configuration error at startup.

### A.2 Corrections to claims in the main report

- **Trailing stop — text only, not implemented.** The main report (§1 step 4, §2 trade plans, §10) described trailing after TP1 as a working management rule. It is only rule text in `derive_management_rules` (`backend/trade_plans.py:44`); neither `monitoring._advance_managing` nor `backtest._manage_bar` ever moves the stop loss beyond entry after TP1. The only stop-loss move implemented is to breakeven (entry).
- **Performance metrics — downgraded Working → Partially working** (see A.1 bug 2).
- **Risk engine — downgraded Working → Partially working** (see A.1 bug 1, plus the `min_rr` floor applying only to saved plans).
- **Trade plans — downgraded Working → Partially working** (trailing not implemented).
- **Strategy registry / multi-timeframe / Fibonacci — docs only, not code.** `docs/STRATEGIES.md` describes a JSON registry of ICT/SMC entries with killzones, premium/discount and Fibonacci rules; no registry file exists. Strategies are free-text `strategy` + condition-key strings on the saved plan, and the backtest only understands 6 condition keys (`KNOWN_CONDITIONS`). Killzones, premium/discount and Fibonacci are **not evaluated anywhere in code** (Fibonacci appears only in vision prompt text). Likewise `docs/ARCHITECTURE.md` §3 describes HTF→LTF top-down analysis; the code has only a per-tick `htf_bias` string field supplied by the caller — no HTF candle analysis exists.
- **Monitoring loop — additional confirmed behaviours:** entry-window expiry (price ran >1 risk distance past entry) abandons CONFIRMATION back to WATCHING; `stop_session` leaves an open trade plan as-is for manual management; the daily trade limit blocks new setups but never abandons an open trade; paused ticks are 409 at the API layer.
- **Voice — additional limits:** continuous mode is a stored flag only; nothing enforces push-to-talk vs continuous behaviour. Risky-command matching is substring/phrase-list only (`_RISKY_COMMANDS` in `backend/voice_commands.py`) — phrasing variants outside the listed patterns are not refused.
- **OANDA adapter — additional limits:** `list_orders` returns PENDING orders only; live positions report SL/TP as `0.0` and no unrealised P&L in R; `get_order` detects "not found" by substring `"404" in str(exc)` (fragile); TP2 is recorded locally only (no v20 equivalent); live close needs only the env flag, no per-order confirmation (deliberate "closing reduces risk" choice, but asymmetric with the order-placement gate).
- **Test coverage gaps (from test code, not re-run):** `GET /health` is exercised by no test. Live OANDA paths are tested only with stubbed HTTP, never against a real account. Live feed paths are tested only for the 503 refusal. No test covers the `broker_close` → performance path or the entry == stop-loss crash. Test counts confirmed independently: 155 `def test_*` functions, one parametrised with 6 cases, = **160 test cases** when executed — matching the auditor's 160-pass run.
- **`.gitignore` gaps (storage investigator):** `.env.production`, `.env.staging`, or any `.env.*` file **without** a `.local` suffix is **not** ignored (only `.env`, `.env.local`, `.env.*.local` are listed). No entries for `*.pem` / `*.key`. **No `.dockerignore` exists** — `backend/Dockerfile` does `COPY . .`, so a locally present `backend/.env` (or `.venv/`, `__pycache__/`) would be copied into the Docker image. `backend/.env` does not currently exist. Also: `python-dotenv` is **not** in `requirements.txt` and no `load_dotenv` call exists — a `.env` file alone does nothing; variables must be injected by the shell/container environment.
- **CORS — dead variable:** `FRONTEND_URL=http://localhost:3000` in `backend/.env.example` is **not read by any code** — `CORS_ORIGINS` is the operative variable. `allow_credentials` is not set (defaults to `False`).
- **Schema — additional defects (storage investigator, static reading; not executed against Postgres):**
  - **Apply-order defect (likely fatal on first run):** `journal_entries` is created **before** `voice_sessions` yet declares `voice_session_id uuid REFERENCES public.voice_sessions (id)` — Postgres rejects an FK to a table that does not yet exist. The file would fail part-way through a fresh apply.
  - **Single-active-plan rule unenforced:** JSON has one `active_id`; SQL has per-row `is_active boolean DEFAULT true` with no partial unique index, so multiple active plans are possible.
  - **Status-vocabulary mismatch:** JSON journal uses `open`/`closed`; the SQL check allows only `open/won/lost/breakeven/cancelled` — a `closed` row cannot be inserted as-is.
  - **ID incompatibility:** JSON ids are 12-hex-char strings (`_new_id()` = `uuid.uuid4().hex[:12]`, `store.py:47`); Supabase PKs are `uuid`. Every id must be regenerated and every cross-reference remapped on migration.
  - **Missing columns vs the JSON stores:** `journal_entries` has no `trade_plan_id`, `monitoring_session_id`, `timeframe`, `strategy_name`, or `source` (and `find_closed_for_trade_plan()` idempotency depends on `trade_plan_id`); `voice_sessions` has no `monitoring_session_id`, `status`, `turns`, or `journal_entry_ids`; `analyses` has no `filename`/`strategy_name`; `performance_snapshots` has no writer in the backend at all.
- **Store env overrides (not in the main report):** every store's file path is overridable via env vars (`TRADING_AI_STRATEGY_SEED`, `TRADING_AI_STRATEGY_FILE`, `TRADING_AI_ANALYSIS_FILE`, `TRADING_AI_TRADE_PLAN_FILE`, `TRADING_AI_MONITORING_FILE`, `TRADING_AI_VOICE_FILE`, `TRADING_AI_VOICE_DIR`, `TRADING_AI_NOTIFICATION_FILE`, `TRADING_AI_JOURNAL_FILE`, `TRADING_AI_BACKTEST_FILE`, `TRADING_AI_BROKER_FILE`; `PAPER_ACCOUNT_BALANCE` default `10000`).
- **Privacy — additional surface:** if `NOTIFY_WEBHOOK_URL` is set, every notification — including entry/SL/TP and instrument in titles/bodies — is POSTed as JSON to that URL. Voice audio and transcripts have no retention/expiry mechanism; deletion exists per-session, but **no bulk export endpoint** exists (export is mentioned only as a requirement in the `schema.sql` header comment). `VoiceSessionStore.save_recording()` (`store.py:428`) joins `audio_dir / session_id / filename` with no sanitisation — current callers use server-generated names so this is latent, not currently exploitable.
- **Zero `TODO`/`FIXME`/`XXX` markers** in application code — the gaps above are unmarked.

### A.3 Revised critical fixes (add to §11.1)

7. **Fix the entry == stop-loss crash** (`risk_engine.py`): guard `risk_pips <= 0` before sizing; return the veto. Add a regression test for entry == SL and for a sub-pip entry–SL distance.
8. **Fix the `broker_close` performance exclusion** (`performance.py:42`): add `"broker_close"` to `LIVE_SOURCES`; write journal entries on live closes. Add a test for the `broker_close` → performance path.
9. **Fix corrupt-store handling** (`store.py`): never silently discard a corrupt file — quarantine it with a backup and fail loudly, or at minimum log and preserve the original.
10. **Close the `.gitignore` / `.dockerignore` gaps:** ignore `.env.*` (all suffixes) and `*.pem`/`*.key`; add a `backend/.dockerignore` excluding `.env`, `.venv`, `__pycache__`, `data/runtime`.
11. **Fix the schema apply order** (`supabase/schema.sql`): create `voice_sessions` before `journal_entries`; add the partial unique index for one active plan per user; reconcile the journal status vocabulary; add the missing columns/tables before applying to the live project.

*End of addendum.*

*End of report. Audit conducted 9 Dec 2026, Wed. Addendum added 9 Dec 2026 ~10:50 WAT from the backend and storage/security investigator handoffs. No files were modified, no commits were made, no deployment was triggered, and no secrets were printed, copied or stored during this audit.*
