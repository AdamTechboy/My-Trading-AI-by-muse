"""Safely import local JSON runtime records into Supabase.

Dry-run is the default. Use --apply only after backing up the JSON files.
Existing database IDs are skipped; this script never deletes or overwrites.
Run from the backend directory: python migrate_json_to_supabase.py [--apply]
"""
from __future__ import annotations

import argparse
import json
from pathlib import Path

from supabase_store import _TableStore

ROOT = Path(__file__).resolve().parent
RUNTIME = ROOT / "data" / "runtime"


def read_doc(path: Path, key: str) -> list[dict]:
    if not path.exists():
        return []
    with path.open(encoding="utf-8") as stream:
        doc = json.load(stream)
    records = doc.get(key, [])
    if not isinstance(records, list):
        raise ValueError(f"{path} must contain a list under {key!r}")
    return [item for item in records if isinstance(item, dict) and item.get("id")]


def collect() -> dict[str, list[dict]]:
    result: dict[str, list[dict]] = {}

    # Use runtime strategy data when present, otherwise the committed seed.
    strategy_path = RUNTIME / "strategies.json"
    if not strategy_path.exists():
        strategy_path = ROOT / "data" / "strategies.json"
    strategy_records: list[dict] = []
    if strategy_path.exists():
        with strategy_path.open(encoding="utf-8") as stream:
            doc = json.load(stream)
        active_id = doc.get("active_id")
        for plan in doc.get("plans", []):
            if isinstance(plan, dict) and plan.get("id"):
                strategy_records.append({**plan, "_active": plan["id"] == active_id})
    result["strategies"] = strategy_records

    for table, filename, key in [
        ("analyses", "analyses.json", "analyses"),
        ("trade_plans", "trade_plans.json", "trade_plans"),
        ("monitoring_sessions", "monitoring_sessions.json", "sessions"),
        ("voice_sessions", "voice_sessions.json", "sessions"),
        ("notifications", "notifications.json", "notifications"),
        ("journal_entries", "journal.json", "entries"),
        ("backtests", "backtests.json", "runs"),
    ]:
        result[table] = read_doc(RUNTIME / filename, key)

    broker: list[dict] = []
    broker_path = RUNTIME / "broker.json"
    if broker_path.exists():
        with broker_path.open(encoding="utf-8") as stream:
            doc = json.load(stream)
        account = doc.get("account")
        if isinstance(account, dict):
            broker.append({"id": "__paper_account__", "record_type": "paper_account", **account})
        for position in doc.get("positions", []):
            if isinstance(position, dict) and position.get("id"):
                broker.append({"record_type": "paper_position", **position})
    result["broker_records"] = broker
    return result


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--apply", action="store_true", help="write records to Supabase (default is dry-run)")
    args = parser.parse_args()

    datasets = collect()
    total = 0
    for table, records in datasets.items():
        total += len(records)
        print(f"{table}: {len(records)} local record(s)")
    print(f"Total: {total}. Mode: {'APPLY' if args.apply else 'DRY RUN'}.")

    if not args.apply:
        print("No data written. Re-run with --apply after reviewing the counts and backing up source JSON.")
        return

    imported = skipped = 0
    for table, records in datasets.items():
        store = _TableStore(table)
        for record in records:
            record_id = str(record["id"])
            if store.get(record_id) is not None:
                skipped += 1
                continue
            store.save(record, record_id=record_id)
            imported += 1
    print(f"Import complete: {imported} inserted, {skipped} existing IDs skipped.")
    print("Voice audio files are not imported; only session metadata/transcripts are handled.")


if __name__ == "__main__":
    main()
