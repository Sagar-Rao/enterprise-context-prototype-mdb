#!/usr/bin/env python3
"""Change-stream listener: every business-rule change written by ingest triggers an impact report.
Run in a second terminal, then ingest docs/v2 in the first.   python watch.py
In production this is where you notify document owners (e.g. Teams or Jira) or queue an SME review."""
from poc.store import connect, TENANT
from poc import queries as Q

db = connect()
pipeline = [{"$match": {"operationType": "insert", "fullDocument.tenant": TENANT,
                        "fullDocument.kind": "CLAIM", "fullDocument.fromVersion": {"$ne": None}}}]
print("watching change_log for business-rule changes... (Ctrl+C to stop)")
seen = set()
with db.change_log.watch(pipeline) as stream:
    for ch in stream:
        c = ch["fullDocument"]
        print(f"\n[{c['ts']:%Y-%m-%d}] {c['change']}: {c['key']}  ({c['sourceId']} v{c['fromVersion']}->v{c['toVersion']})")
        if c.get("remaining"):
            print(f"   still asserted by {c['remaining']} -> possibly stale")
        if c["src"] in seen:
            continue
        seen.add(c["src"])
        r = Q.impact(db, c["src"], 3)
        print(f"   impact of {c['src']}: {len(r['impacted'])} dependants; notify owners of:")
        for d in r["docs_to_review"][:6]:
            print(f"     - {d['sourceId']} ({d['owner'] or 'owner unknown'})")
