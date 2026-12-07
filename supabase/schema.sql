-- Trading AI — Supabase schema (Postgres)
--
-- Apply in the Supabase SQL editor.
--
-- IMPORTANT: row-level security (RLS) must be enabled on every table.
-- The policies below are a starting point: each user can only read and
-- write their own rows (user_id = auth.uid()). Review them before
-- going live, and never disable RLS to "fix" a permission error.
--
-- Recordings and journal data belong to the trader. Provide export and
-- delete in the app, and delete the storage object when its row is
-- deleted.

-- ------------------------------------------------------------------
-- strategies: saved trading plans (one row per plan)
-- ------------------------------------------------------------------
create table if not exists public.strategies (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  name text not null default 'Default plan',
  trading_style text not null,
  market text not null,
  timeframes text[] not null default '{}',
  strategy text not null,
  entry_conditions text[] not null default '{}',
  excluded_conditions text[] not null default '{}',
  stop_loss_rule text not null,
  minimum_rr numeric not null,
  max_account_risk_percent numeric not null,
  max_trades_per_day integer not null,
  is_active boolean not null default true,
  created_at timestamptz not null default now(),
  updated_at timestamptz not null default now()
);

-- ------------------------------------------------------------------
-- analyses: one row per chart analysis (screenshot or live frame)
-- ------------------------------------------------------------------
create table if not exists public.analyses (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  strategy_id uuid references public.strategies (id) on delete set null,
  instrument text not null,
  timeframe text not null,
  source text not null check (source in ('screenshot', 'live_screen')),
  loop_state text not null check (loop_state in (
    'IDLE', 'WATCHING', 'WAITING', 'CONFIRMATION',
    'IN_TRADE', 'MANAGING', 'EXITED'
  )),
  verdict text not null check (verdict in ('BUY', 'SELL', 'NO_TRADE', 'WAIT')),
  rules_checked jsonb not null default '[]',
  veto_reasons text[] not null default '{}',
  entry numeric,
  stop_loss numeric,
  take_profit numeric,
  risk_pips numeric,
  reward_pips numeric,
  risk_reward_ratio numeric,
  risk_amount numeric,
  position_size_lots numeric,
  created_at timestamptz not null default now()
);

-- ------------------------------------------------------------------
-- journal_entries: analysed setups and their outcomes, in R
-- ------------------------------------------------------------------
create table if not exists public.journal_entries (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  analysis_id uuid references public.analyses (id) on delete set null,
  voice_session_id uuid references public.voice_sessions (id) on delete set null,
  instrument text not null,
  direction text not null check (direction in ('BUY', 'SELL')),
  entry numeric not null,
  stop_loss numeric not null,
  take_profit numeric not null,
  outcome_r numeric, -- realised result in R; null while the trade is open
  status text not null default 'open'
    check (status in ('open', 'won', 'lost', 'breakeven', 'cancelled')),
  notes text,
  created_at timestamptz not null default now(),
  closed_at timestamptz
);

-- ------------------------------------------------------------------
-- voice_sessions: voice-to-voice sessions and their recordings
-- ------------------------------------------------------------------
create table if not exists public.voice_sessions (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  mode text not null check (mode in ('push_to_talk', 'continuous')),
  recording_enabled boolean not null default false,
  audio_path text,      -- private Supabase storage path; null if not recorded
  transcript jsonb,     -- [{speaker, text, at}] ; null if not recorded
  started_at timestamptz not null default now(),
  ended_at timestamptz
);

-- ------------------------------------------------------------------
-- performance_snapshots: daily aggregates, computed from journal only
-- ------------------------------------------------------------------
create table if not exists public.performance_snapshots (
  id uuid primary key default gen_random_uuid(),
  user_id uuid not null references auth.users (id) on delete cascade,
  snapshot_date date not null,
  trades_closed integer not null default 0,
  wins integer not null default 0,
  losses integer not null default 0,
  total_r numeric not null default 0,
  average_r numeric,
  win_rate numeric, -- wins / trades_closed; null when no closed trades
  max_drawdown_r numeric,
  created_at timestamptz not null default now(),
  unique (user_id, snapshot_date)
);

-- ------------------------------------------------------------------
-- Row-level security: enable on every table, one policy per action.
-- ------------------------------------------------------------------
alter table public.strategies enable row level security;
alter table public.analyses enable row level security;
alter table public.journal_entries enable row level security;
alter table public.voice_sessions enable row level security;
alter table public.performance_snapshots enable row level security;

create policy "users manage own strategies"
  on public.strategies for all
  using (user_id = auth.uid()) with check (user_id = auth.uid());

create policy "users manage own analyses"
  on public.analyses for all
  using (user_id = auth.uid()) with check (user_id = auth.uid());

create policy "users manage own journal entries"
  on public.journal_entries for all
  using (user_id = auth.uid()) with check (user_id = auth.uid());

create policy "users manage own voice sessions"
  on public.voice_sessions for all
  using (user_id = auth.uid()) with check (user_id = auth.uid());

create policy "users manage own performance snapshots"
  on public.performance_snapshots for all
  using (user_id = auth.uid()) with check (user_id = auth.uid());
