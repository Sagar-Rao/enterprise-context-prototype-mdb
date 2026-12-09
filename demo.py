#!/usr/bin/env python3
"""Demo questions for the customer.   python demo.py <scenario> [args]   (add --offline to run without MongoDB)

  impact <entity|alias> [--hops 3] [--as-of YYYY-MM-DD]   what breaks if X changes?  ($graphLookup, reverse)
  whatchanged [runId]                                     changes in the latest ingest run + their impact
  conflicts                                               sources that disagree on business rules
  flows                                                   same event described by different producers
  gaps [product]                                          missing FCU rules for live/pilot/planned products
  integration                                             UNKNOWN transports + topic docs-vs-code drift
  facts <entity> [--as-of YYYY-MM-DD]                     the rules for an entity at a point in time
  ask "<question>"                                        hybrid search + graph -> context pack for an LLM
  explain <entity>                                        print the raw $graphLookup pipeline (for mongosh)
"""
import argparse, datetime as dt, json, sys
from poc.store import connect, is_offline
from poc import queries as Q
from poc.search import get_embedder
from poc.pipeline import load_docs, resolve_all

ap = argparse.ArgumentParser(usage=__doc__)
ap.add_argument("scenario")
ap.add_argument("arg", nargs="?")
ap.add_argument("--hops", type=int, default=3)
ap.add_argument("--as-of")
ap.add_argument("--offline", action="store_true")
ap.add_argument("--json", action="store_true")
a = ap.parse_args()
db = connect(offline=a.offline)
a.offline = is_offline(db)
as_of = dt.datetime.fromisoformat(a.as_of) if a.as_of else None


def resolve(x):
    if db.entities.find_one({"_id": x}):
        return x
    e = db.entities.find_one({"aliases": x}) or db.entities.find_one({"name": x})
    if e:
        return e["_id"]
    from poc.resolver import Resolver
    r = Resolver()
    for e in db.entities.find({}):
        for al in e.get("aliases", []):
            r.add(al, e["_id"])
    hit = r.lookup(x) or (r.ids(x) or [None])[0]
    if not hit:
        sys.exit(f"unknown entity: {x}")
    return hit


def h(t):
    print("\n" + t + "\n" + "-" * len(t))


def show_impact(eid):
    r = Q.impact(db, eid, a.hops, as_of)
    h(f"Impact of a change to {r['name']} ({eid}): {len(r['impacted'])} dependants within {a.hops} hops, "
      f"{len(r['mentioned_by'])} more items mention them")
    for hop in range(1, a.hops + 1):
        rows = [i for i in r["impacted"] if i["hop"] == hop]
        if not rows:
            continue
        print(f"  hop {hop}: {len(rows)}")
        for i in rows[:14]:
            print(f"    {i['entity'][:68]:68s} <- {i['via'][0][:90]}")
        if len(rows) > 14:
            print(f"    ... +{len(rows) - 14} more")
    if r["mentioned_by"]:
        print(f"  mentioned by (one-line links; re-read, do not cascade): {len(r['mentioned_by'])}")
        for m in r["mentioned_by"][:10]:
            print(f"    {m['entity'][:68]:68s} mentions {m['mentions']}")
        if len(r["mentioned_by"]) > 10:
            print(f"    ... +{len(r['mentioned_by']) - 10} more")
    print("  documents to review (owner):")
    for d in r["docs_to_review"][:12]:
        print(f"    {d['sourceId']:52s} {d['owner'] or '-':28s} {d['entities']} affected entities")
    return r


if a.scenario == "impact":
    show_impact(resolve(a.arg))

elif a.scenario == "explain":
    print(json.dumps(Q.impact_pipeline(resolve(a.arg), a.hops), indent=2, default=str))

elif a.scenario == "whatchanged":
    run = a.arg or Q.run_ids(db)[-1]
    ch = [c for c in Q.changes(db, run) if c["fromVersion"] is not None]
    h(f"Changes in {run}: {len(ch)} structural / business-rule changes")
    for c in ch:
        print(f"  {c['change']:17s} {c['key']}\n  {'':17s} {c['sourceId']} v{c['fromVersion']}->v{c['toVersion']}: \"{c['quote'][:110]}\"")
    for s in Q.stale_assertions(db, run):
        print(f"  ! POSSIBLY STALE: {', '.join(s['stillAssertedBy'])} still asserts {s['edge']} (dropped by {s['retractedBy']})")
    seeds = []
    for c in ch:
        if c["kind"] == "CLAIM" and c["src"] not in seeds:
            seeds.append(c["src"])
    for s in seeds:
        show_impact(s)

elif a.scenario == "conflicts":
    rows = Q.conflicts(db, as_of)
    h(f"Business-rule conflicts between sources: {len(rows)}")
    for c in rows:
        print(f"  {c['entity']} {c['rel']}")
        for s, v in c["bySource"].items():
            print(f"     {s:45s} says {v}")

elif a.scenario == "flows":
    h("Same event, different producer named in different docs")
    for f in Q.flow_disagreements(db):
        print(f"  {f['receiver']} is triggered by {list(f['senders'])}  -> resolved: {f['detail']}")
        for s, src in f["senders"].items():
            print(f"     {s:45s} per {src}")

elif a.scenario == "gaps":
    pid = resolve(a.arg) if a.arg else None
    rows = Q.gaps(db, pid)
    h(f"FCU rule gaps{' for ' + pid if pid else ''}: {len(rows)}")
    for g in rows:
        print(f"  [{g['severity']}] {g['product']} ({g['lifecycle']}) missing: {g['missing_rules'] or 'none'}")
        for c in g["open_items_in_text"][:8]:
            print(f"       open item in {c['sourceId']}: \"{c['text']}\"")

elif a.scenario == "integration":
    rows = Q.transport_gaps(db)
    h(f"Integration hops with UNKNOWN transport: {len(rows)}")
    for r in rows:
        print(f"  [{r['sourceId']}] {r['trigger']}\n      {', '.join(r['senders'])} -> {', '.join(r['receivers'])}")
    rows = Q.topic_drift(db)
    h(f"Kafka topic drift, docs vs code: {len(rows)}")
    for r in rows:
        print("  " + json.dumps(r))
    rows = Q.code_doc_drift(db)
    h(f"Business rules in docs not yet in code config: {len(rows)}")
    for r in rows:
        print("  " + json.dumps(r))

elif a.scenario == "facts":
    eid = resolve(a.arg)
    h(f"Rules for {eid} as of {a.as_of or 'now'}")
    for e in Q.facts(db, eid, as_of):
        print(f"  {e['rel']:18s} {e['dst']:40s} {e['confidence']:9s} since {e['validFrom']:%Y-%m-%d} "
              f"{'until ' + format(e['validTo'], '%Y-%m-%d') if e['validTo'] else ''} {sorted({x['sourceId'] for x in e['evidenceAt']})}")

elif a.scenario == "ask":
    pack = Q.context_pack(db, a.arg, get_embedder(), offline=a.offline)
    if a.json:
        print(json.dumps(pack, indent=2, default=str))
    else:
        h(f"Context pack for: {a.arg}")
        print("  passages (hybrid search):")
        for p in pack["passages"]:
            print(f"    [{p['sourceId']} v{p['v']}] {p['path']}\n        {p['text'][:200]}")
        print("  graph facts (2 hops from the entities in those passages):")
        for f in pack["graph_facts"][:25]:
            print(f"    {f['fact']:90s} {f['confidence']:9s} {f['sources']}")
else:
    sys.exit(__doc__)
