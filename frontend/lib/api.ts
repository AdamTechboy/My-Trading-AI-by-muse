// API client for the Trading AI FastAPI backend.
//
// All risk numbers come from the backend (backend/risk_engine.py).
// Nothing in this file — or anywhere in the frontend — computes risk,
// position size, or risk-to-reward. The frontend only displays what
// the backend returns.
//
// Phase R1 — first-party cookies: by default the browser calls
// /api/* on this app's own origin and Next.js rewrites proxy to
// the backend (see frontend/next.config.mjs, BACKEND_ORIGIN). The
// session cookie is first-party, so Safari/Brave/strict-Chrome
// third-party-cookie blocking cannot break login and
// SameSite=Lax works in production.
//
// Direct-API mode (local development escape hatch): set
// NEXT_PUBLIC_API_URL to the backend origin and the browser calls
// it cross-origin exactly as before R1 (backend CORS +
// COOKIE_SAMESITE=None needed in that mode over HTTPS):
//   NEXT_PUBLIC_API_URL=http://localhost:8000
// In production on Vercel NEXT_PUBLIC_API_URL must be UNSET — if
// it is set, the browser bypasses the proxy and cookies are
// third-party again.

import type { SelfTestResult } from "./self-test";
import type { SessionEvent, WorkerStatus } from "./session-events";
import type { ChartNews, StructureFacts } from "./chart-overlays";

export type { ChartNews, StructureFacts };

/** Resolve the API base: explicit direct mode, else the /api proxy. */
export function resolveApiBase(
  nextPublicApiUrl: string | undefined
): string {
  const direct = (nextPublicApiUrl ?? "").trim().replace(/\/+$/, "");
  return direct || "/api";
}

export const API_URL = resolveApiBase(process.env.NEXT_PUBLIC_API_URL);

export interface TradingPlan {
  id: string;
  name: string;
  trading_style: string;
  market: string;
  timeframes: string[];
  strategy: string;
  // Rulebook strategies the plan selects (Feature 4). Empty means
  // "derive from the legacy `strategy` text".
  strategies: string[];
  // The trader's own entry rules — these override generic rules.
  entry_rules: string;
  entry_conditions: string[];
  excluded_conditions: string[];
  stop_loss_rule: string;
  minimum_rr: number;
  max_account_risk_percent: number;
  max_trades_per_day: number;
  // Maximum net loss for the day, in R — the enforced unit
  // (Feature 3 hard guard). There is deliberately no % field: a %
  // would need a reference balance the plan does not own.
  max_daily_loss_r: number;
  sessions: string[];
  instruments: string[];
  // News-calendar guard (Step 3). Additive; older plans default
  // to on / 30 / 15 / high on the backend.
  news_filter: "on" | "off";
  news_blackout_minutes_before: number;
  news_blackout_minutes_after: number;
  news_min_impact: "high" | "medium" | "low";
  // The trader's own notes — bad habits to watch, reminders.
  notes: string;
  active: boolean;
}

export interface TradingPlanInput {
  name: string;
  trading_style: string;
  market: string;
  timeframes: string[];
  strategy: string;
  strategies: string[];
  entry_rules: string;
  entry_conditions: string[];
  excluded_conditions: string[];
  stop_loss_rule: string;
  minimum_rr: number;
  max_account_risk_percent: number;
  max_trades_per_day: number;
  max_daily_loss_r: number;
  sessions: string[];
  instruments: string[];
  news_filter: "on" | "off";
  news_blackout_minutes_before: number;
  news_blackout_minutes_after: number;
  news_min_impact: "high" | "medium" | "low";
  notes: string;
}

// ----------------------------------------------------------------------
// News / economic calendar (Step 3)
// ----------------------------------------------------------------------

export interface NewsEvent {
  name: string;
  currency: string;
  country: string;
  impact: "high" | "medium" | "low";
  starts_at_utc: string;
  actual: number | null;
  estimate: number | null;
  previous: number | null;
}

export interface NewsEventsResponse {
  status: "ok" | "blackout" | "unconfigured" | "provider_down" | "unmappable" | "off";
  blocked: boolean;
  instrument: string;
  currencies: string[];
  detail: string;
  warning: string | null;
  block_reason: string | null;
  blackout_event: NewsEvent | null;
  blackout_starts_at_utc: string | null;
  blackout_ends_at_utc: string | null;
  upcoming_events: NewsEvent[];
  display_timezone: string;
  provider: string;
  plan: {
    id: string;
    news_filter: "on" | "off";
    news_blackout_minutes_before: number;
    news_blackout_minutes_after: number;
    news_min_impact: string;
  };
}

export async function getNewsEvents(
  instrument: string
): Promise<NewsEventsResponse> {
  return request<NewsEventsResponse>(
    `/news/events?instrument=${encodeURIComponent(instrument)}`
  );
}

// ----------------------------------------------------------------------
// AI spend counter (Step 4)
// ----------------------------------------------------------------------

export interface AiUsageToday {
  date: string;
  calls: number;
  input_tokens: number;
  output_tokens: number;
  // Estimated cost only — never the provider's exact bill.
  estimated_cost_usd: number;
  daily_cap_usd: number | null;
  remaining_usd: number | null;
  estimate_note: string;
}

export async function getAiUsageToday(): Promise<AiUsageToday> {
  return request<AiUsageToday>("/ai-usage/today");
}

// Provider self-test (Step 7): one real analysis call on a synthetic
// sample chart. Verdict proves the pipeline, never trading quality —
// see lib/self-test.ts for the display labels. Spends real API
// credit; backend enforces AI_DAILY_COST_CAP + a strict rate limit.
export type { SelfTestResult } from "./self-test";

export async function runSelfTest(): Promise<SelfTestResult> {
  return request<SelfTestResult>("/analysis/self-test", {
    method: "POST",
  });
}

export interface AiCallRecord {
  role: "primary" | "second";
  provider: string;
  model: string | null;
  input_tokens: number | null;
  output_tokens: number | null;
  latency_ms: number | null;
  estimated_cost_usd: number;
  ok: boolean;
}

export interface EnsembleResult {
  configured: boolean;
  called: boolean;
  // null = no second opinion needed/called; false = WAIT.
  agreed: boolean | null;
  reason: string;
  tolerance?: number | null;
  tolerance_basis?: string;
  atr?: number | null;
}

export interface RiskCalculation {
  approved: boolean;
  direction: string;
  entry: number;
  stop_loss: number;
  take_profit: number;
  risk_pips: number;
  reward_pips: number;
  risk_reward_ratio: number;
  risk_amount: number;
  position_size_lots: number;
  symbol: string | null;
  pip_size: number;
  pip_value_per_lot: number | null;
  rate_needed: boolean;
  rate_needed_reason: string | null;
  vetoes: string[];
  strategy_enforced: {
    id: string;
    name: string;
    minimum_rr: number;
    max_account_risk_percent: number;
  } | null;
}

export interface RiskInput {
  direction: "BUY" | "SELL";
  entry: number;
  stop_loss: number;
  take_profit: number;
  account_balance: number;
  risk_percent: number;
  min_rr?: number;
  max_risk_percent?: number;
  // Instrument-aware sizing: send a symbol and the backend derives
  // pip size and pip value. pip_size / pip_value_per_lot remain as
  // manual overrides; price is needed for USDxxx pairs, quote_rate
  // for crosses, tick_value + tick_size (MT5) for indices.
  symbol?: string;
  price?: number;
  quote_rate?: number;
  tick_value?: number;
  tick_size?: number;
  pip_size?: number;
  pip_value_per_lot?: number;
  strategy_id?: string | null;
}

export class ApiError extends Error {
  status?: number;
  constructor(message: string, status?: number) {
    super(message);
    this.name = "ApiError";
    this.status = status;
  }
}

async function request<T>(
  path: string,
  options?: RequestInit & { noAuthRedirect?: boolean }
): Promise<T> {
  let res: Response;
  const { noAuthRedirect, ...fetchOptions } = options ?? {};
  const isForm = fetchOptions?.body instanceof FormData;
  try {
    res = await fetch(`${API_URL}${path}`, {
      // The session lives in a signed httpOnly cookie. Through the
      // /api proxy it is first-party (set on this origin); in
      // direct-API mode it is cross-origin. Either way it must
      // travel on every call.
      credentials: "include",
      ...(isForm ? {} : { headers: { "Content-Type": "application/json" } }),
      ...fetchOptions,
    });
  } catch {
    throw new ApiError(
      API_URL === "/api"
        ? "Backend unreachable via the /api proxy. Check BACKEND_ORIGIN " +
            "and that the backend is running (locally: cd backend && " +
            "uvicorn main:app --reload)."
        : `Backend unreachable at ${API_URL}. Start it with: cd backend && uvicorn main:app --reload`
    );
  }
  if (res.status === 401 && !noAuthRedirect && typeof window !== "undefined") {
    // Session missing or expired: send the user to the login page.
    // (The login page itself uses noAuthRedirect, so this cannot loop.)
    window.location.href = "/login";
  }
  if (!res.ok) {
    let detail = `Request failed (${res.status})`;
    try {
      const body = await res.json();
      if (typeof body?.detail === "string") detail = body.detail;
      else if (Array.isArray(body?.detail)) {
        detail = body.detail
          .map((d: { msg?: string }) => d.msg ?? JSON.stringify(d))
          .join("; ");
      }
    } catch {
      // Keep the generic message.
    }
    throw new ApiError(detail, res.status);
  }
  if (res.status === 204) return undefined as T;
  return (await res.json()) as T;
}

// ----------------------------------------------------------------------
// Authentication (Step 1)
//
// Single-user password login. The session lives in a signed httpOnly
// cookie set by the backend — nothing secret is stored in the browser.
// Every request sends credentials: "include" (see request() above),
// and a 401 anywhere else sends the user to /login.
// ----------------------------------------------------------------------

export async function login(password: string): Promise<void> {
  await request<{ authenticated: boolean }>("/auth/login", {
    method: "POST",
    body: JSON.stringify({ password }),
    noAuthRedirect: true,
  });
}

export async function logout(): Promise<void> {
  await request<{ authenticated: boolean }>("/auth/logout", {
    method: "POST",
    noAuthRedirect: true,
  });
}

export async function checkAuth(): Promise<boolean> {
  try {
    await request<{ authenticated: boolean }>("/auth/me", {
      noAuthRedirect: true,
    });
    return true;
  } catch (err) {
    if (err instanceof ApiError && err.status === 401) return false;
    throw err;
  }
}

// Settings health (Phase R5): secret-free backend /health.
export interface HealthStatus {
  status: string;
  service: string;
  version: string;
  checks: Record<string, string>;
}

export async function getHealth(): Promise<HealthStatus> {
  return request<HealthStatus>("/health", { noAuthRedirect: true });
}

export async function listStrategies(): Promise<TradingPlan[]> {
  const body = await request<{ plans: TradingPlan[] }>("/strategies");
  return body.plans;
}

export async function createStrategy(
  input: TradingPlanInput
): Promise<TradingPlan> {
  const body = await request<{ plan: TradingPlan }>("/strategies", {
    method: "POST",
    body: JSON.stringify(input),
  });
  return body.plan;
}

export async function updateStrategy(
  id: string,
  input: TradingPlanInput
): Promise<TradingPlan> {
  const body = await request<{ plan: TradingPlan }>(`/strategies/${id}`, {
    method: "PUT",
    body: JSON.stringify(input),
  });
  return body.plan;
}

export async function deleteStrategy(id: string): Promise<void> {
  await request<void>(`/strategies/${id}`, { method: "DELETE" });
}

export async function activateStrategy(id: string): Promise<TradingPlan> {
  const body = await request<{ plan: TradingPlan }>(
    `/strategies/${id}/activate`,
    { method: "POST" }
  );
  return body.plan;
}

export async function getActiveStrategy(): Promise<TradingPlan | null> {
  try {
    return await request<TradingPlan>("/strategies/active");
  } catch (err) {
    if (err instanceof ApiError && err.status === 404) return null;
    throw err;
  }
}

export async function calculateRisk(input: RiskInput): Promise<RiskCalculation> {
  return request<RiskCalculation>("/risk/calculate", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

// ----------------------------------------------------------------------
// Chart analysis (Phase 2)
// ----------------------------------------------------------------------

export interface VisionChecklistItem {
  rule: string;
  passed: boolean;
  evidence: string;
}

export interface VisionZone {
  kind: string;
  label: string;
  price_low: number | null;
  price_high: number | null;
}

export interface AnalysisLevels {
  entry: number;
  stop_loss: number;
  take_profit: number;
}

export interface AnalysisRisk {
  risk_pips: number;
  reward_pips: number;
  risk_reward_ratio: number;
  risk_amount: number;
  position_size_lots: number;
}

import type { DataFirst } from "./data-first";

export type { DataFirst };

export interface AnalysisTimeframeBias {
  timeframe: string;
  bias: string;
  reason: string;
}

export interface AnalysisFrame {
  timeframe: string;
  age_seconds: number;
  live: boolean;
}

export interface AnalysisResult {
  id: string;
  created_at: string;
  filename: string;
  // Feature 3: the co-pilot status after the hard guards
  // (NO_SETUP | WAIT | GET_READY | ENTER_BUY | ENTER_SELL | HOLD |
  // MOVE_SL | TAKE_PARTIAL | EXIT | STOP_TRADING).
  status?: string;
  verdict: "BUY" | "SELL" | "NO TRADE";
  direction: "BUY" | "SELL" | "NONE";
  instrument: string;
  timeframe: string;
  // Feature 2: what was sent (frames, with ages) and the model's
  // per-timeframe bias, in plan order. Absent on old responses.
  frames?: AnalysisFrame[];
  market_structure: string;
  narrative?: string;
  timeframe_bias?: AnalysisTimeframeBias[];
  zones: VisionZone[];
  checklist: VisionChecklistItem[];
  confidence_note: string;
  // Feature 3: the structured answer, after the guards.
  spoken_instruction?: string;
  next_check_seconds?: number | null;
  waiting_for?: string[];
  levels_to_draw?: AnalysisLevelToDraw[];
  fib_anchors?: AnalysisFibAnchor[];
  trade?: AnalysisTrade | null;
  management?: string;
  confidence?: number;
  warnings?: string[];
  levels: AnalysisLevels | null;
  risk: AnalysisRisk | null;
  vetoes: string[];
  reasons: string[];
  // Measured structure. Source priority (Step 2): MT5 bridge
  // candles sent with the call, then OANDA candles the server
  // fetched itself for the plan, then screenshots only (null).
  // Absent on old responses.
  // Phase R6: full measured structure incl. exact candles for the
  // overlay chart (additive; older responses may lack candles).
  structure?: StructureFacts | null;
  structure_source?: "mt5_bridge" | "oanda" | "simulated" | "feed" | null;
  // News guard result (blackout + upcoming events) for chart markers.
  news?: ChartNews | null;
  structure_error?: string | null;
  // Step 4 multi-model ensemble + spend tracking. Additive;
  // absent on old responses.
  ensemble?: EnsembleResult;
  // Phase R4 data-first: fact layer, conflicts, both readings,
  // screenshot-only banner/checklist. Additive; absent on old
  // responses.
  data_first?: DataFirst;
  ai_calls?: AiCallRecord[];
  ai_usage_today?: AiUsageToday;
  // Step 5: id of the captured scorecard call when the final
  // status was ENTER_BUY/ENTER_SELL, else null.
  scorecard_call_id?: string | null;
  strategy_enforced: {
    id: string;
    name: string;
    minimum_rr: number;
    max_account_risk_percent: number;
  };
}

export interface AnalysisLevelToDraw {
  label: string;
  price: number;
  kind: string;
}

export interface AnalysisFibAnchor {
  from: number | null;
  to: number | null;
  note: string;
}

export interface AnalysisTrade {
  entry: number | null;
  stop_loss: number | null;
  take_profits: number[];
  invalidation: number | null;
}

export interface AnalysisRecord {
  id: string;
  created_at: string;
  filename: string;
  size_bytes: number;
  strategy_id: string;
  strategy_name: string;
  instrument: string;
  timeframe: string;
  verdict: string;
  direction: string;
  reasons: string[];
}

export interface AnalyseOptions {
  strategy_id?: string | null;
  // Feature 3: the monitoring session this call belongs to. When
  // given, the backend sends the session's previous 5 instructions
  // and any open trade with the call, so the AI stays consistent.
  monitoring_session_id?: string | null;
  // Feature 8 follow-up: MT5 bridge candles for the live timeframe,
  // as a JSON string {"symbol","timeframe","candles":[...]}. The
  // backend measures structure from them and returns it as
  // `structure`. Null/absent means the backend falls back to
  // server-fetched OANDA candles for the plan, then screenshots
  // only (`structure: null`).
  candles_json?: string | null;
  account_balance?: number;
  risk_percent?: number;
  pip_size?: number;
  pip_value_per_lot?: number;
}

export async function analyseScreenshot(
  file: File,
  opts: AnalyseOptions = {}
): Promise<AnalysisResult> {
  const form = new FormData();
  form.append("file", file);
  if (opts.strategy_id) form.append("strategy_id", opts.strategy_id);
  if (opts.monitoring_session_id)
    form.append("monitoring_session_id", opts.monitoring_session_id);
  if (opts.candles_json) form.append("candles_json", opts.candles_json);
  if (opts.account_balance !== undefined)
    form.append("account_balance", String(opts.account_balance));
  if (opts.risk_percent !== undefined)
    form.append("risk_percent", String(opts.risk_percent));
  if (opts.pip_size !== undefined)
    form.append("pip_size", String(opts.pip_size));
  if (opts.pip_value_per_lot !== undefined)
    form.append("pip_value_per_lot", String(opts.pip_value_per_lot));
  return request<AnalysisResult>("/analysis/screenshot", {
    method: "POST",
    body: form,
  });
}

export async function listAnalyses(limit = 20): Promise<AnalysisRecord[]> {
  const body = await request<{ analyses: AnalysisRecord[] }>(
    `/analyses?limit=${limit}`
  );
  return body.analyses;
}

// ----------------------------------------------------------------------
// Multi-timeframe analysis (Feature 2)
//
// One call sends the live frame plus one captured snapshot per other
// timeframe in the plan, each labelled with its timeframe and age.
// The backend sorts them into the plan's timeframe order (highest
// first) and reads top-down; the response carries the per-timeframe
// bias alongside the usual verdict.
// ----------------------------------------------------------------------

export interface MultiTimeframeFrameInput {
  file: File;
  timeframe: string;
  ageSeconds: number;
}

export async function analyseMultiTimeframe(
  frames: MultiTimeframeFrameInput[],
  liveTimeframe: string,
  opts: AnalyseOptions = {}
): Promise<AnalysisResult> {
  const form = new FormData();
  for (const frame of frames) {
    form.append("files", frame.file);
    form.append("timeframes", frame.timeframe);
    form.append("age_seconds", String(frame.ageSeconds));
  }
  form.append("live_timeframe", liveTimeframe);
  if (opts.strategy_id) form.append("strategy_id", opts.strategy_id);
  if (opts.monitoring_session_id)
    form.append("monitoring_session_id", opts.monitoring_session_id);
  if (opts.candles_json) form.append("candles_json", opts.candles_json);
  if (opts.account_balance !== undefined)
    form.append("account_balance", String(opts.account_balance));
  if (opts.risk_percent !== undefined)
    form.append("risk_percent", String(opts.risk_percent));
  if (opts.pip_size !== undefined)
    form.append("pip_size", String(opts.pip_size));
  if (opts.pip_value_per_lot !== undefined)
    form.append("pip_value_per_lot", String(opts.pip_value_per_lot));
  return request<AnalysisResult>("/analysis/multi-timeframe", {
    method: "POST",
    body: form,
  });
}

// ----------------------------------------------------------------------
// Trade plans (Phase 3)
// ----------------------------------------------------------------------

export interface ManagementRules {
  breakeven_trigger: number;
  breakeven_action: string;
  partial_target: number;
  partial_percent: number;
  partial_action: string;
  trailing_trigger: number;
  trailing_rule: string;
  exit_rule: string;
}

export interface TradePlan {
  id: string;
  created_at: string;
  updated_at: string;
  analysis_id: string | null;
  strategy_id: string;
  strategy_name: string;
  direction: "BUY" | "SELL";
  instrument: string;
  timeframe: string;
  entry: number;
  stop_loss: number;
  take_profit: number;
  take_profit_2: number | null;
  invalidation: number;
  account_balance: number;
  risk_percent: number;
  pip_size: number;
  pip_value_per_lot: number;
  risk_pips: number;
  reward_pips: number;
  risk_reward_ratio: number;
  risk_amount: number;
  position_size_lots: number;
  reward_pips_2: number | null;
  risk_reward_ratio_2: number | null;
  management: ManagementRules;
  status: "planned" | "active" | "managed" | "closed";
  outcome_r: number | null;
  closed_at: string | null;
  status_history: { status: string; at: string }[];
  notes: string;
}

export interface TradePlanCreateInput {
  analysis_id?: string | null;
  strategy_id?: string | null;
  direction?: "BUY" | "SELL";
  instrument?: string;
  timeframe?: string;
  entry?: number;
  stop_loss?: number;
  take_profit?: number;
  take_profit_2?: number | null;
  invalidation?: number | null;
  account_balance?: number;
  risk_percent?: number;
  pip_size?: number;
  pip_value_per_lot?: number;
  partial_percent?: number;
  notes?: string;
}

export async function createTradePlan(
  input: TradePlanCreateInput
): Promise<TradePlan> {
  const body = await request<{ trade_plan: TradePlan }>("/trade-plans", {
    method: "POST",
    body: JSON.stringify(input),
  });
  return body.trade_plan;
}

export async function listTradePlans(
  status?: string
): Promise<TradePlan[]> {
  const query = status ? `?status=${encodeURIComponent(status)}` : "";
  const body = await request<{ trade_plans: TradePlan[] }>(
    `/trade-plans${query}`
  );
  return body.trade_plans;
}

export async function getTradePlan(id: string): Promise<TradePlan> {
  return request<TradePlan>(`/trade-plans/${id}`);
}

export async function updateTradePlanStatus(
  id: string,
  status: TradePlan["status"],
  outcome_r?: number
): Promise<TradePlan> {
  const body = await request<{ trade_plan: TradePlan }>(
    `/trade-plans/${id}/status`,
    {
      method: "POST",
      body: JSON.stringify(
        outcome_r === undefined ? { status } : { status, outcome_r }
      ),
    }
  );
  return body.trade_plan;
}

export async function deleteTradePlan(id: string): Promise<void> {
  await request<void>(`/trade-plans/${id}`, { method: "DELETE" });
}

// ----------------------------------------------------------------------
// Monitoring loop (Phase 4)
// ----------------------------------------------------------------------

export interface MonitoringInstructionEntry {
  at: string;
  state: string;
  instruction: string;
  rule: string;
  reasons: string[];
}

export interface MonitoringConditionStatus {
  rule: string;
  passed: boolean;
  evidence: string;
}

export interface MonitoringSession {
  id: string;
  created_at: string;
  updated_at: string;
  strategy_id: string;
  strategy_name: string;
  trade_plan_id: string | null;
  instrument: string;
  timeframe: string;
  feed_mode: "simulated" | "live";
  feed_label: string;
  state:
    | "IDLE"
    | "WATCHING"
    | "WAITING"
    | "CONFIRMATION"
    | "IN_TRADE"
    | "MANAGING"
    | "EXITED";
  stopped: boolean;
  direction: string | null;
  conditions: MonitoringConditionStatus[];
  missing_conditions: string[];
  watch_for: string;
  kill_conditions: string[];
  levels: {
    entry: number;
    stop_loss: number;
    take_profit: number;
    take_profit_2: number | null;
  } | null;
  risk: {
    risk_pips: number;
    reward_pips: number;
    risk_reward_ratio: number;
    risk_amount: number;
    position_size_lots: number;
  } | null;
  trade: {
    direction: string;
    entry: number;
    stop_loss: number;
    original_stop_loss?: number;
    trailing_stop?: number;
    take_profit: number;
    take_profit_2: number | null;
    invalidation: number;
    breakeven_trigger: number;
    partial_target: number;
    partial_percent: number;
    risk_pips: number;
    risk_reward_ratio: number;
    risk_reward_ratio_2: number | null;
    partial_taken: boolean;
    breakeven_moved: boolean;
  } | null;
  vetoes: string[];
  reasons: string[];
  trades_today: number;
  last_price: number | null;
  price_simulated: boolean;
  outcome_r: number | null;
  exit_reason: string | null;
  account_balance: number;
  risk_percent: number;
  pip_size: number;
  pip_value_per_lot: number;
  simulation_prices: number[] | null;
  simulation_seed: number;
  simulation_start_price: number;
  feed_cursor: number;
  invalidation: number | null;
  instruction_log: MonitoringInstructionEntry[];
  // Phase R3: server worker status + market event feed (SSE).
  worker?: WorkerStatus;
  events?: SessionEvent[];
  paused?: boolean;
}

export interface MonitoringSessionCreateInput {
  strategy_id?: string | null;
  trade_plan_id?: string | null;
  instrument?: string | null;
  timeframe?: string | null;
  feed_mode?: "simulated" | "live";
  account_balance?: number;
  risk_percent?: number;
  pip_size?: number;
  pip_value_per_lot?: number;
  trades_today?: number;
  simulation_prices?: number[] | null;
  simulation_seed?: number;
  simulation_start_price?: number;
}

export interface MonitoringTickConditionInput {
  rule: string;
  passed: boolean;
  evidence?: string;
}

export interface MonitoringTickInput {
  price?: number | null;
  conditions?: MonitoringTickConditionInput[] | null;
  direction?: "BUY" | "SELL" | "NONE" | null;
  entry?: number | null;
  stop_loss?: number | null;
  take_profit?: number | null;
  htf_bias?: "bullish" | "bearish" | "neutral" | "conflicting" | null;
  excluded_present?: string[];
  vision_conflicts_feed?: boolean;
  instrument_identifiable?: boolean;
  invalidation?: number | null;
  screenshot_analysis_id?: string | null;
  // MT5 bridge candles for the Step 6 trailing stop.
  candles_json?: string | null;
}

export async function createMonitoringSession(
  input: MonitoringSessionCreateInput
): Promise<MonitoringSession> {
  const body = await request<{ session: MonitoringSession }>(
    "/monitoring/sessions",
    { method: "POST", body: JSON.stringify(input) }
  );
  return body.session;
}

export async function listMonitoringSessions(): Promise<MonitoringSession[]> {
  const body = await request<{ sessions: MonitoringSession[] }>(
    "/monitoring/sessions"
  );
  return body.sessions;
}

export async function getMonitoringSession(
  id: string
): Promise<MonitoringSession> {
  return request<MonitoringSession>(`/monitoring/sessions/${id}`);
}

export async function monitoringTick(
  id: string,
  input: MonitoringTickInput
): Promise<MonitoringSession> {
  return request<MonitoringSession>(`/monitoring/sessions/${id}/tick`, {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export interface SessionFrameResponse {
  analysis: AnalysisResult;
  session: MonitoringSession;
  verdict: string | null;
  status: string | null;
  transition: { from: string; to: string } | null;
  duplicate: boolean;
  idempotency_key: string;
  frame_hash: string;
}

/**
 * Phase R3: ONE idempotent frame submission replaces the old
 * two-call capture path (screenshot analysis, then tick). The
 * server analyses and advances the session atomically; a duplicate
 * key returns the recorded result with no double spend/transition.
 */
export async function submitSessionFrame(
  sessionId: string,
  frames: MultiTimeframeFrameInput[],
  opts: {
    clientTimestamp: string;
    idempotencyKey: string;
    liveTimeframe?: string | null;
    candles_json?: string | null;
  }
): Promise<SessionFrameResponse> {
  const form = new FormData();
  for (const frame of frames) {
    form.append("files", frame.file);
    form.append("timeframes", frame.timeframe);
    form.append("age_seconds", String(frame.ageSeconds));
  }
  form.append("client_timestamp", opts.clientTimestamp);
  form.append("idempotency_key", opts.idempotencyKey);
  if (opts.liveTimeframe) form.append("live_timeframe", opts.liveTimeframe);
  if (opts.candles_json) form.append("candles_json", opts.candles_json);
  return request<SessionFrameResponse>(
    `/monitoring/sessions/${sessionId}/frame`,
    { method: "POST", body: form }
  );
}

/** SSE URL for worker events + live state (first-party /api proxy). */
export function sessionEventsUrl(sessionId: string): string {
  return `${API_URL}/monitoring/sessions/${encodeURIComponent(sessionId)}/events`;
}

export async function confirmMonitoringEntry(
  id: string
): Promise<MonitoringSession> {
  return request<MonitoringSession>(
    `/monitoring/sessions/${id}/confirm-entry`,
    { method: "POST" }
  );
}

export async function declineMonitoringEntry(
  id: string
): Promise<MonitoringSession> {
  return request<MonitoringSession>(`/monitoring/sessions/${id}/decline`, {
    method: "POST",
  });
}

// Feature 11: the trader took the AI's entry in their broker.
// The app never places trades — this only records that the user
// took it, from the session's validated levels.
export interface TookTradeResponse {
  session: MonitoringSession;
  journal_entry: JournalEntry;
  already_taken: boolean;
}

export async function tookTrade(id: string): Promise<TookTradeResponse> {
  return request<TookTradeResponse>(
    `/monitoring/sessions/${id}/took-trade`,
    { method: "POST" }
  );
}

// Feature 11: the trader closed the open trade at an exit price.
// The outcome in R is computed by the backend risk engine.
export interface CloseTradeResponse {
  session: MonitoringSession;
  journal_entry: JournalEntry | null;
  outcome_r: number | null;
}

export async function closeTrade(
  id: string,
  exitPrice: number
): Promise<CloseTradeResponse> {
  return request<CloseTradeResponse>(
    `/monitoring/sessions/${id}/close-trade`,
    { method: "POST", body: JSON.stringify({ exit_price: exitPrice }) }
  );
}

export async function stopMonitoringSession(
  id: string
): Promise<MonitoringSession> {
  return request<MonitoringSession>(`/monitoring/sessions/${id}/stop`, {
    method: "POST",
  });
}

export async function resetMonitoringSession(
  id: string
): Promise<MonitoringSession> {
  return request<MonitoringSession>(`/monitoring/sessions/${id}/reset`, {
    method: "POST",
  });
}

// ----------------------------------------------------------------------
// Voice (Phase 5)
// ----------------------------------------------------------------------

// HTTP-based voice: the browser records audio (MediaRecorder,
// push-to-talk), the backend transcribes it, the grounded command
// handler answers from live state, and the reply is synthesised and
// returned as base64 audio alongside the reply text. Full WebRTC
// transport is a later phase and is not faked here. The transcript is
// always kept and shown — voice is never the only record.

export interface VoiceTurn {
  speaker: "trader" | "assistant";
  text: string;
  at: string;
  audio_file: string | null;
}

export interface VoiceSession {
  id: string;
  created_at: string;
  updated_at: string;
  ended_at: string | null;
  status: "active" | "ended";
  monitoring_session_id: string | null;
  recording_enabled: boolean;
  mode: "push_to_talk" | "continuous";
  turns: VoiceTurn[];
  journal_entry_ids: string[];
}

export interface VoiceTurnResponse {
  transcript: string;
  reply_text: string;
  reply_audio_base64: string;
  audio_content_type: string;
  command: string;
  action: string | null;
  session: VoiceSession;
}

export interface SpeakResponse {
  text: string;
  audio_base64: string;
  audio_content_type: string;
}

export async function createVoiceSession(input: {
  monitoring_session_id?: string | null;
  recording_enabled?: boolean;
  mode?: "push_to_talk" | "continuous";
}): Promise<VoiceSession> {
  const body = await request<{ session: VoiceSession }>("/voice/sessions", {
    method: "POST",
    body: JSON.stringify(input),
  });
  return body.session;
}

export async function listVoiceSessions(
  limit = 20
): Promise<VoiceSession[]> {
  const body = await request<{ sessions: VoiceSession[] }>(
    `/voice/sessions?limit=${limit}`
  );
  return body.sessions;
}

export async function getVoiceSession(id: string): Promise<VoiceSession> {
  return request<VoiceSession>(`/voice/sessions/${id}`);
}

export async function sendVoiceTurn(
  id: string,
  audio: Blob
): Promise<VoiceTurnResponse> {
  const form = new FormData();
  form.append("file", audio, "voice.webm");
  return request<VoiceTurnResponse>(`/voice/sessions/${id}/turns`, {
    method: "POST",
    body: form,
  });
}

export async function sendVoiceCommand(
  id: string,
  text: string
): Promise<VoiceTurnResponse> {
  return request<VoiceTurnResponse>(`/voice/sessions/${id}/commands`, {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

export async function endVoiceSession(id: string): Promise<VoiceSession> {
  return request<VoiceSession>(`/voice/sessions/${id}/end`, {
    method: "POST",
  });
}

export async function deleteVoiceSession(id: string): Promise<void> {
  await request<void>(`/voice/sessions/${id}`, { method: "DELETE" });
}

export async function speakText(text: string): Promise<SpeakResponse> {
  return request<SpeakResponse>("/voice/speak", {
    method: "POST",
    body: JSON.stringify({ text }),
  });
}

/** Decode a base64 audio payload into a playable blob URL. */
export function audioBase64ToUrl(
  base64: string,
  contentType: string
): string {
  const bytes = Uint8Array.from(atob(base64), (c) => c.charCodeAt(0));
  return URL.createObjectURL(new Blob([bytes], { type: contentType }));
}

// ----------------------------------------------------------------------
// Notifications (Phase 5)
// ----------------------------------------------------------------------

export interface Notification {
  id: string;
  created_at: string;
  type: "confirmation" | "management" | "exit" | "analysis";
  title: string;
  body: string;
  monitoring_session_id: string | null;
  trade_plan_id: string | null;
  analysis_id: string | null;
  read: boolean;
}

export async function listNotifications(
  unreadOnly = false,
  limit = 50
): Promise<Notification[]> {
  const query = unreadOnly ? "?unread_only=1" : `?limit=${limit}`;
  const body = await request<{ notifications: Notification[] }>(
    `/notifications${query}`
  );
  return body.notifications;
}

export async function markNotificationRead(
  id: string
): Promise<Notification> {
  return request<Notification>(`/notifications/${id}/read`, {
    method: "POST",
  });
}

export async function markAllNotificationsRead(): Promise<{
  marked_read: number;
}> {
  return request<{ marked_read: number }>("/notifications/read-all", {
    method: "POST",
  });
}

// ----------------------------------------------------------------------
// Journal + performance + backtests (Phase 6)
//
// The journal is the one record of every live trade (trade-plan
// closes, monitoring exits, voice logs). Performance is computed
// only from those logged trades — never seeded, simulated, or
// presented as a promise. Backtest trades live separately and are
// never counted in live performance.
// ----------------------------------------------------------------------

export interface JournalEntry {
  id: string;
  created_at: string;
  instrument: string;
  timeframe: string | null;
  direction: string;
  entry: number | null;
  stop_loss: number | null;
  take_profit: number | null;
  // Feature 11: lots from the validated risk calculation, and the
  // exit price the trader closed at. Both are backend-recorded.
  lots?: number | null;
  exit_price?: number | null;
  // Feature 12: the AI's own words for the trade (its latest
  // instruction, or the linked analysis's spoken instruction;
  // empty when the AI never spoke about it), and the trading
  // session in effect when the trade was logged.
  ai_notes?: string | null;
  session?: string | null;
  strategy_name: string | null;
  outcome_r: number | null;
  status: "open" | "closed";
  closed_at: string | null;
  source: string | null;
  trade_plan_id: string | null;
  monitoring_session_id: string | null;
  voice_session_id: string | null;
  analysis_id: string | null;
  note?: string | null;
}

export async function listJournal(filters?: {
  strategy?: string;
  instrument?: string;
}): Promise<JournalEntry[]> {
  const params = new URLSearchParams();
  if (filters?.strategy) params.set("strategy", filters.strategy);
  if (filters?.instrument) params.set("instrument", filters.instrument);
  const query = params.toString();
  const body = await request<{ entries: JournalEntry[] }>(
    `/journal${query ? `?${query}` : ""}`
  );
  return body.entries;
}

export async function getJournalEntry(id: string): Promise<JournalEntry> {
  return request<JournalEntry>(`/journal/${id}`);
}

export async function deleteJournalEntry(id: string): Promise<void> {
  await request<void>(`/journal/${id}`, { method: "DELETE" });
}

export interface PerformanceBreakdown {
  trades: number;
  wins: number;
  losses: number;
  win_rate: number;
  total_r: number;
  average_r: number;
}

export interface CumulativeRPoint {
  trade: number;
  cumulative_r: number;
  journal_entry_id: string | null;
}

export interface PerformanceSummary {
  total_trades: number;
  wins: number;
  losses: number;
  breakeven: number;
  win_rate: number;
  total_r: number;
  average_r: number;
  average_win_r: number;
  average_loss_r: number;
  max_drawdown_r: number;
  max_consecutive_losses: number;
  cumulative_r: CumulativeRPoint[];
  by_strategy: Record<string, PerformanceBreakdown>;
  by_instrument: Record<string, PerformanceBreakdown>;
  // Feature 12: results by trading session (Asian / London /
  // New York / Off-hours, derived from when each trade was logged).
  by_session: Record<string, PerformanceBreakdown>;
  open_trades: number;
  note: string;
}

export async function getPerformance(): Promise<PerformanceSummary> {
  return request<PerformanceSummary>("/performance");
}

// ----------------------------------------------------------------------
// Scorecard (Step 5): measured accuracy of every ENTER call the
// app presented, taken or not, resolved deterministically against
// subsequent closed candles. This measured hit rate — always with
// its sample size — is the only probability the app displays;
// there is no predicted win rate anywhere.
// ----------------------------------------------------------------------

export interface ScorecardGroup {
  calls: number;
  resolved: number;
  expired: number;
  unresolved: number;
  hits: number;
  // Hits / finally-resolved calls only; null when none resolved.
  hit_rate: number | null;
  hit_rate_wilson_95: { low: number; high: number } | null;
  expectancy_r: number | null;
  total_r: number;
  sample_size: number;
  too_few_to_judge: boolean;
  sample_label: string;
}

export interface ScorecardCall {
  id: string;
  analysis_id: string;
  monitoring_session_id: string | null;
  called_at: string;
  status: string;
  direction: string;
  instrument: string;
  timeframe: string;
  entry: number;
  stop_loss: number;
  tp1: number | null;
  tp2: number | null;
  strategies: string[];
  strategy_name: string;
  session: string;
  primary_provider: string | null;
  primary_model: string | null;
  second_provider: string | null;
  second_model: string | null;
  second_agreed: boolean | null;
  htf_bias: string | null;
  ltf_bias: string | null;
  htf_ltf_aligned: boolean | null;
  resolution_timeframe: string;
  resolution_source: string | null;
  expiry_bars: number;
  resolution_status: "unresolved" | "resolved" | "expired";
  outcome: string | null;
  first_hit: string | null;
  hit_tp1: boolean;
  exit_price: number | null;
  outcome_r: number | null;
  realised_partial_r: number;
  bars_to_resolution: number | null;
  resolved_at: string | null;
  resolution_seconds: number | null;
  unresolved_reason: string | null;
}

export interface ScorecardSummary {
  overall: ScorecardGroup;
  outcome_counts: Record<string, number>;
  by_strategy: Record<string, ScorecardGroup>;
  by_session: Record<string, ScorecardGroup>;
  by_instrument: Record<string, ScorecardGroup>;
  by_model: Record<string, ScorecardGroup>;
  by_second_model: Record<string, ScorecardGroup>;
  by_htf_ltf_alignment: Record<string, ScorecardGroup>;
  min_sample_for_judgement: number;
  default_expiry_bars: number;
  note: string;
  calls: ScorecardCall[];
  resolution_attempt: {
    source: string;
    attempted: number;
    resolved: number;
    expired: number;
    errors: string[];
  };
}

export async function getScorecard(): Promise<ScorecardSummary> {
  return request<ScorecardSummary>("/scorecard");
}

/**
 * Resolve unresolved ENTER calls now. With `candlesJson` (the MT5
 * bridge payload fetched in the browser) matching calls resolve
 * against those closed candles; without it the backend fetches
 * OANDA candles itself.
 */
export async function resolveScorecard(
  candlesJson?: string
): Promise<ScorecardSummary> {
  return request<ScorecardSummary>("/scorecard/resolve", {
    method: "POST",
    body: JSON.stringify({ candles_json: candlesJson ?? null }),
  });
}

export interface BacktestTrade {
  entry_bar: number;
  entry_time: string;
  signal_bar: number;
  exit_bar: number;
  exit_time: string;
  direction: string;
  entry: number;
  stop_loss: number;
  take_profit: number;
  invalidation: number;
  risk_pips: number;
  risk_reward_ratio: number;
  risk_amount: number;
  position_size_lots: number;
  partial_taken: boolean;
  partial_price: number | null;
  partial_r: number;
  // Feature 12: spread + slippage charged against the entry fill.
  fill_cost_pips: number;
  exit_price: number;
  exit_reason: string;
  outcome_r: number;
  conditions: { rule: string; passed: boolean; evidence: string }[];
}

export interface BacktestSignal {
  bar: number;
  time: string;
  direction: string;
  conditions: { rule: string; passed: boolean; evidence: string }[];
  outcome: "taken" | "vetoed" | "blocked" | "skipped" | "pending";
  reasons: string[];
}

export interface BacktestRun {
  id: string;
  created_at: string;
  strategy_id: string;
  strategy_name: string;
  instrument: string;
  timeframe: string;
  candle_source: string;
  candle_origin: string;
  candle_count: number;
  candles_start: string | null;
  candles_end: string | null;
  // Feature 12: the adverse fill costs applied to this run, in
  // pips — 0.0 is an explicit zero, recorded on the run.
  spread_pips: number;
  slippage_pips: number;
  trades: BacktestTrade[];
  signals: BacktestSignal[];
  metrics: PerformanceSummary;
  unevaluated_conditions: string[];
  note: string;
}

export interface BacktestInput {
  strategy_id?: string | null;
  instrument: string;
  timeframe: string;
  candle_source: "simulated" | "live" | "supplied";
  // Feature 12: MT5 bridge candles, oldest first, when
  // candle_source is "supplied" — fetched by the frontend with
  // getBridgeCandles, which the backend cannot reach itself.
  candles?: import("./mt5-bridge").MT5Candle[];
  candle_limit: number;
  account_balance?: number;
  risk_percent?: number;
  pip_size?: number;
  pip_value_per_lot?: number;
  // Feature 12: adverse fill costs, in pips. Both default to an
  // explicit 0.0 on the backend when omitted.
  spread_pips?: number;
  slippage_pips?: number;
}

export async function runBacktest(input: BacktestInput): Promise<BacktestRun> {
  return request<BacktestRun>("/backtests", {
    method: "POST",
    body: JSON.stringify(input),
  });
}

export async function listBacktests(): Promise<BacktestRun[]> {
  const body = await request<{ backtests: BacktestRun[] }>("/backtests");
  return body.backtests;
}

export async function getBacktest(id: string): Promise<BacktestRun> {
  return request<BacktestRun>(`/backtests/${id}`);
}

// ----------------------------------------------------------------------
// Broker (read-only since Decision D2, 10 Dec 2026)
//
// The app never places, modifies or cancels orders. This section is
// only the read-only broker desk: status, the paper account, the
// OANDA practice account, and open positions. Paper is simulated,
// labelled PAPER everywhere, never presented as real trading. Live
// (OANDA practice) reads need credentials configured on the
// backend (503 without them).
// ----------------------------------------------------------------------

export interface BrokerPosition {
  id: string;
  broker: "paper" | "live";
  simulated: boolean;
  label: string;
  order_id: string | null;
  trade_plan_id: string | null;
  strategy_name: string | null;
  direction: "BUY" | "SELL";
  instrument: string;
  units_lots: number;
  entry_price: number;
  stop_loss: number;
  take_profit: number;
  status: "open" | "closed";
  last_price: number;
  unrealised_pnl_r: number | null;
  risk_amount: number | null;
  risk_reward_ratio: number | null;
  exit_price: number | null;
  exit_reason: string | null;
  outcome_r: number | null;
  realised_amount: number | null;
  created_at: string;
  updated_at: string;
  closed_at: string | null;
}

export interface BrokerStatus {
  paper: { available: boolean; label: string };
  live: {
    configured: boolean;
    label: string;
  };
  warning: string;
}

export interface BrokerAccount {
  broker: "paper" | "live";
  simulated: boolean;
  label: string;
  balance: number | string | null;
  currency: string | null;
  open_positions?: number;
  nav?: number | string | null;
  margin_available?: number | string | null;
  note: string;
}

export async function getBrokerStatus(): Promise<BrokerStatus> {
  return request<BrokerStatus>("/broker/status");
}

export async function getBrokerAccount(
  broker: "paper" | "live" = "paper"
): Promise<BrokerAccount> {
  return request<BrokerAccount>(`/broker/account?broker=${broker}`);
}

export async function listBrokerPositions(
  broker: "paper" | "live" = "paper",
  openOnly = false
): Promise<BrokerPosition[]> {
  const body = await request<{ positions: BrokerPosition[] }>(
    `/broker/positions?broker=${broker}${openOnly ? "&open_only=true" : ""}`
  );
  return body.positions;
}


// ----------------------------------------------------------------------
// Safety / kill switch (Step 6)
// ----------------------------------------------------------------------

export interface SafetyStatus {
  kill_switch: boolean;
  kill_switch_source: "env" | "ui" | null;
  kill_switch_env_forced: boolean;
  kill_switch_ui: boolean;
}

export async function getSafetyStatus(): Promise<SafetyStatus> {
  return request<SafetyStatus>("/safety/status");
}

export async function setKillSwitch(
  enabled: boolean
): Promise<SafetyStatus> {
  return request<SafetyStatus>("/safety/kill-switch", {
    method: "POST",
    body: JSON.stringify({ enabled }),
  });
}
