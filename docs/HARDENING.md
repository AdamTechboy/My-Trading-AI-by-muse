# Step 6 — Trailing stop + hardening

## Trailing stop (one rule, three callers)

`backend/trailing.py:trailed_stop` is the single implementation used by
the live monitor, the backtest and scorecard resolution, so all three
tell the same story:

1. At TP1: 50% partial, stop to **breakeven = entry exactly** (no
   spread/fee offset — actual fill costs are unknown to the monitor,
   the partial already banked profit, scorecard candles are mid-price).
2. From the next bar/tick: trail behind the most recent **confirmed
   LTF swing** (swing low for BUY, swing high for SELL) from the
   existing structure engine (`structure._confirmed_swings`, 2-bar
   lookback; confirmed only after the two following bars close — no
   lookahead, no second swing definition). In practice that means a
   pullback must form and confirm before the stop moves; a straight
   run with no pullback keeps the breakeven stop.
3. Stop sits `TRAILING_BUFFER_PIPS = 2.0` pips beyond the swing (same
   buffer the backtest puts beyond invalidation).
4. Favour-only: a candidate that loosens the stop, or sits beyond the
   latest close, is ignored.
5. No candles → stop kept, instruction says trailing is unavailable.
   A swing is never fabricated. Monitor candle source: MT5 bridge
   `candles_json` on the tick, else OANDA closed candles server-side.
6. Monitor emits `MOVE_SL — move the stop loss to <exact price>`
   (frontend price-formatter precision). It is an instruction to the
   human; the app never places/modifies/cancels orders.
7. Scorecard R updated consistently: TP1-then-trailed-stop =
   `0.5·R(TP1) + 0.5·R(trailed stop)`; `stop_path` recorded. Backtest
   records `stop_path` + `final_stop_loss`; a gap through any stop
   exits at the bar open in backtest and scorecard alike. Same-bar
   stop+target stays pessimistic (stop first) everywhere.

## Kill switch

- Env `TRADING_KILL_SWITCH=true` forces STOP_TRADING regardless of UI.
- UI toggle (Settings / cockpit) persists in Postgres `app_meta`
  (`SafetyStore`) — restart never silently re-enables trading.
- Blocks ENTER and GET_READY (analysis → `STOP_TRADING`, monitoring
  setup → WATCHING with STOP TRADING instruction, confirm-entry /
  took-trade → 409). **Open-trade management (HOLD / MOVE_SL /
  TAKE_PARTIAL / EXIT) is never blocked.**
- `GET /safety/status`, `POST /safety/kill-switch` (auth-gated).

## Daily loss limit

Plan field `max_daily_loss_r` (existing, default 2.0R, set on the plan
editor — not invented by this step). Computed from closed journal
trades on the **Africa/Lagos** day (`analysis.day_totals`, fixed from
UTC in this step; naive stamps read as UTC). At or beyond the limit
blocks: analysis ENTER **and GET_READY** downgrade to WAIT (nothing to
get ready for at the limit), monitoring setups blocked, confirm/took
409. Open-trade management unaffected.

## Rate limiting

- Analysis (`/analysis/screenshot`, `/analysis/multi-timeframe`):
  `ANALYSIS_RATE_LIMIT_PER_MINUTE`, default **30/min** per client.
  Monitor cadence floor is 20s (8s trade open/GET READY) ≈ 7.5/min
  max per session, so 30 is 4× headroom including manual calls.
- Voice (turns/commands/speak): `VOICE_RATE_LIMIT_PER_MINUTE`,
  default **60/min**. Monitoring ticks are deliberately not limited.
- Over limit: 429 + `Retry-After`. Windows are in-memory (restart
  clearing them is harmless; spend cap + lockout persist).
- Login lockout: `LOGIN_MAX_FAILED_ATTEMPTS` (default 5) failures →
  `LOGIN_LOCKOUT_MINUTES` (default 15) lock, persisted in `app_meta`,
  correct password also refused during the lock (429 + Retry-After),
  success clears the count. Global (single-user): an attacker could
  lock the owner out for 15 minutes — accepted tradeoff, documented.

## Docs lockdown

`/docs`, `/redoc`, `/openapi.json`, `/docs/oauth2-redirect` → 404 in
production. `API_DOCS_ENABLED=true|false` overrides; unset = dev on,
production off (`ENVIRONMENT=production` or `RENDER` set).

## Health

`GET /health` (public): `{status: ok|degraded, checks: {database,
auth, feed, calendar, ai_primary, ai_second, kill_switch}}`.
Config-presence only plus a 30s-cached DB ping; no live provider
calls, no keys/connection strings/model names. Degraded still HTTP
200 so an unconfigured optional provider never restart-loops Render.

## Env vars added (names only)

`TRADING_KILL_SWITCH`, `ANALYSIS_RATE_LIMIT_PER_MINUTE`,
`VOICE_RATE_LIMIT_PER_MINUTE`, `LOGIN_MAX_FAILED_ATTEMPTS`,
`LOGIN_LOCKOUT_MINUTES`, `API_DOCS_ENABLED`. All optional with the
defaults above; nothing must be set for the app to run.
