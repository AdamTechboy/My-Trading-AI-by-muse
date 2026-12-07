// API client for the Trading AI FastAPI backend.
//
// All risk numbers come from the backend (backend/risk_engine.py).
// Nothing in this file — or anywhere in the frontend — computes risk,
// position size, or risk-to-reward. The frontend only displays what
// the backend returns.
//
// The backend URL comes from NEXT_PUBLIC_API_URL and defaults to the
// local dev server. Set it in .env.local for any other environment:
//   NEXT_PUBLIC_API_URL=http://localhost:8000

export const API_URL =
  process.env.NEXT_PUBLIC_API_URL ?? "http://localhost:8000";

export interface TradingPlan {
  id: string;
  name: string;
  trading_style: string;
  market: string;
  timeframes: string[];
  strategy: string;
  entry_conditions: string[];
  excluded_conditions: string[];
  stop_loss_rule: string;
  minimum_rr: number;
  max_account_risk_percent: number;
  max_trades_per_day: number;
  active: boolean;
}

export interface TradingPlanInput {
  name: string;
  trading_style: string;
  market: string;
  timeframes: string[];
  strategy: string;
  entry_conditions: string[];
  excluded_conditions: string[];
  stop_loss_rule: string;
  minimum_rr: number;
  max_account_risk_percent: number;
  max_trades_per_day: number;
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
  pip_size: number;
  pip_value_per_lot: number;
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

async function request<T>(path: string, options?: RequestInit): Promise<T> {
  let res: Response;
  try {
    res = await fetch(`${API_URL}${path}`, {
      headers: { "Content-Type": "application/json" },
      ...options,
    });
  } catch {
    throw new ApiError(
      `Backend unreachable at ${API_URL}. Start it with: cd backend && uvicorn main:app --reload`
    );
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
