#!/usr/bin/env python3
"""Ingest a docs folder into MongoDB.   python ingest.py --docs docs/v1 --as-of 2026-10-20
Re-run with the next drop:            python ingest.py --docs docs/v2 --as-of 2026-11-20
Add --offline to use the in-memory stand-in (no MongoDB needed), --reset to start clean."""
import argparse, datetime as dt, os, sys
from poc.store import connect, is_offline, ingest
from poc.search import get_embedder
from poc.queries import changes, stale_assertions

ap = argparse.ArgumentParser()
ap.add_argument("--docs", required=True)
ap.add_argument("--as-of", help="YYYY-MM-DD business date of this drop (default: now)")
ap.add_argument("--offline", action="store_true")
ap.add_argument("--reset", action="store_true", help="drop all PoC collections first")
ap.add_argument("--no-embed", action="store_true")
ap.add_argument("--snapshot", action="store_true", help="folder is the whole library: retire sources missing from it")
ap.add_argument("--force", action="store_true", help="re-extract unchanged files too (e.g. after a glossary change)")
a = ap.parse_args()

db = connect(offline=a.offline)
a.offline = is_offline(db)
if a.reset:
    if a.offline:
        db.drop_all()
    else:
        from poc.store import COLLECTIONS
        for c in COLLECTIONS:              # delete_many keeps the search indexes
            db[c].delete_many({})
    print("reset done")
as_of = dt.datetime.fromisoformat(a.as_of) if a.as_of else None
emb = None if a.no_embed else get_embedder()
print(f"Ingesting {a.docs} (embedder: {emb.name if emb else 'none'})")
run_id, stats = ingest(db, a.docs, as_of=as_of, embedder=emb, snapshot=a.snapshot, force=a.force)
print(f"\nRun {run_id}: " + ", ".join(f"{k}={v}" for k, v in stats.items() if k not in ("errors", "ambiguous")))
ch = changes(db, run_id)
ch = [c for c in ch if c["fromVersion"] is not None]          # first-time sources are not "changes"
if ch:
    print("\nStructural / business-rule changes in this run:")
    for c in ch:
        if c["change"] != "evidence_added":
            print(f'  {c["change"]:17s} {c["key"]}   [{c["sourceId"]} v{c["fromVersion"]}->v{c["toVersion"]}]')
    for s in stale_assertions(db, run_id):
        print(f'  ! possibly STALE: {s["stillAssertedBy"]} still assert {s["edge"]} (retracted by {s["retractedBy"]})')
if a.offline:
    print(f"\n(offline store saved to {os.environ.get('POC_OFFLINE_DB', '.offline_db.pkl')})")
