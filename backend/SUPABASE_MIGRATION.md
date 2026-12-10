# Supabase backend persistence

The FastAPI service selects Supabase stores when both `SUPABASE_URL` and
`SUPABASE_SECRET_KEY` (preferred) or the legacy
`SUPABASE_SERVICE_ROLE_KEY` are configured. Without credentials, local
development and tests continue using the existing JSON stores. Set
`REQUIRE_SUPABASE=true` in production so a missing credential fails startup
instead of silently reverting to ephemeral JSON files.

## Security model

- The app currently uses its own single-user password/session-cookie auth,
  not Supabase Auth. All database requests originate from the FastAPI server.
- The Supabase secret/service-role key is server-only. Never put it in
  `NEXT_PUBLIC_*`, frontend code, source control, or browser requests.
- The nine tables have RLS enabled and no client-facing policies. The backend
  uses the privileged key only after FastAPI's `require_auth` dependency has
  authorized the request. Do not grant `anon` or `authenticated` access.
- New `sb_secret_*` keys are sent in the `apikey` header only. Legacy
  `service_role` JWTs also receive an Authorization bearer header.
- Broker access remains read-only; this persistence change does not add
  order placement or execution.

## Data model

Each domain record is stored in the existing table's `id` text primary key
and `payload` JSONB object. The adapter preserves the existing Python store
interfaces, so endpoint contracts and deterministic risk logic remain
unchanged. Strategies retain their active marker inside the JSON payload.
The default strategy is seeded once when the strategies table is empty.

## Render configuration

Set these backend service variables:

- `SUPABASE_URL` — existing project URL.
- `SUPABASE_SECRET_KEY` — existing server-only secret key (preferred).
- `REQUIRE_SUPABASE=true` — fail closed if credentials are missing.

The Render service must not receive the key as a `NEXT_PUBLIC_*` variable.
A private `voice-recordings` Supabase Storage bucket is optional; set
`SUPABASE_VOICE_BUCKET=voice-recordings` only after creating that bucket.
Without a bucket, voice transcripts persist but audio recording upload is
rejected rather than written to Render's ephemeral filesystem.

## Importing existing JSON records

Before switching a production service that may contain runtime JSON data:

1. Back up the JSON files.
2. Run `python migrate_json_to_supabase.py` from `backend/` (dry-run).
3. Review counts, then run `python migrate_json_to_supabase.py --apply`.
4. Verify table counts and sample records before enabling the production
   Supabase deployment.

The importer skips IDs already present and never overwrites or deletes rows.
It imports broker paper-account/position records and voice session metadata,
but not local audio files. Do not assume Render's local filesystem contains
durable data: this must be checked before the old deployment is retired.

## Verification

Run from `backend/`:

```bash
python -m pytest -q
python migrate_json_to_supabase.py
```

The integration tests use a mocked PostgREST transport; they do not modify
the live database. A production smoke test must additionally verify a
create/read/update/delete cycle through authenticated API routes.
