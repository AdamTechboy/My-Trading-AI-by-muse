-- Trading AI — Postgres schema, migration 002 (Step 5 Scorecard).
--
-- Applied by ``backend/db.py: run_migrations`` at startup (and by
-- ``python -m migrate``), after 001_initial. One JSONB table for
-- the scorecard collection, same shape as every other store: each
-- row is one captured ENTER call (``id`` + the whole record as
-- ``data``) — call context at capture time plus its deterministic
-- resolution against subsequent closed candles. Written with
-- IF NOT EXISTS so a re-run is safe.

create table if not exists scorecard_calls (
  id text primary key,
  data jsonb not null,
  created_at timestamptz not null default now()
);

-- Resolution lookups filter on fields inside ``data``
-- (resolution_status, instrument, called_at).
create index if not exists scorecard_calls_data_idx
  on scorecard_calls using gin (data);
