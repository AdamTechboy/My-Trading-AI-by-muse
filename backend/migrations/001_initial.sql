-- Trading AI — Postgres schema, migration 001 (initial).
--
-- Applied by ``backend/db.py: run_migrations`` at startup (and by
-- ``python -m migrate``). One JSONB table per store collection:
-- each row is one document (``id`` + the whole record as ``data``),
-- so the API shapes stay exactly the same as the JSON stores had.
-- ``app_meta`` holds the singletons that used to live inside a
-- JSON document: the strategies ``active_id`` and the paper broker
-- ``account``. ``schema_migrations`` records applied versions.
--
-- This replaces the old Supabase schema (``supabase/schema.sql``,
-- deleted in the Postgres step): that schema assumed Supabase Auth
-- (``auth.users`` foreign keys, row-level security), which the
-- product no longer uses — auth is the single-user password login
-- (Step 1), and the database is reached only from the backend
-- server via DATABASE_URL. No per-user rows, no RLS: the database
-- is private to this one trader's backend.

create table if not exists schema_migrations (
  version text primary key,
  applied_at timestamptz not null default now()
);

-- Saved trading plans (store.StrategyStore). The active plan's id
-- lives in app_meta under 'active_strategy_id'.
create table if not exists strategies (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Chart analysis log, metadata only (store.AnalysisStore). Image
-- bytes are never stored.
create table if not exists analyses (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Executable trade plans (store.TradePlanStore).
create table if not exists trade_plans (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Live monitoring sessions, incl. the instruction log
-- (store.MonitoringSessionStore).
create table if not exists monitoring_sessions (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Voice sessions, incl. the transcript (store.VoiceSessionStore).
-- Recorded audio files are still local files, not rows here.
create table if not exists voice_sessions (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- In-app notifications (store.NotificationStore).
create table if not exists notifications (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- The one journal of live trades (store.JournalStore). Backtest
-- trades never land here.
create table if not exists journal_entries (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Backtest runs, kept separate from the journal
-- (store.BacktestStore).
create table if not exists backtest_runs (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Stored paper positions (store.BrokerStore). Only paper positions
-- live here; live (OANDA) positions are read from the broker.
create table if not exists broker_positions (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Singletons: 'active_strategy_id' (text) and 'broker_account'
-- ({"balance": ..., "currency": "USD"}).
create table if not exists app_meta (
  key text primary key,
  value jsonb not null
);

-- The journal and the monitoring lookups filter on fields inside
-- ``data``; a GIN index keeps those reads from scanning the table
-- as the journal grows.
create index if not exists journal_entries_data_idx
  on journal_entries using gin (data);
create index if not exists monitoring_sessions_data_idx
  on monitoring_sessions using gin (data);
create index if not exists trade_plans_data_idx
  on trade_plans using gin (data);
