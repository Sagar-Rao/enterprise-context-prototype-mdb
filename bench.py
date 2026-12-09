#!/usr/bin/env python3
"""Synthetic $graphLookup benchmark at customer scale, in a SEPARATE database (enterprise_context_bench).
   python bench.py --nodes 200000 --fanout 4      (fan-out = avg dependants per node)
Prints p50/p95 latency and result size for 2/3/4-hop impact queries. Use it to decide whether a dedicated graph DB
is needed: compare against the customer's real query shapes, not only random graphs."""
import argparse, random, statistics, time
from poc.store import connect

ap = argparse.ArgumentParser()
ap.add_argument("--nodes", type=int, default=100000)
ap.add_argument("--fanout", type=float, default=4)
ap.add_argument("--queries", type=int, default=50)
ap.add_argument("--offline", action="store_true")
a = ap.parse_args()
import os
os.environ.setdefault("POC_DB", "enterprise_context_bench")
db = connect(db_name="enterprise_context_bench", offline=a.offline) if not a.offline else connect(offline=True)
random.seed(7)
db.edges.drop()
print(f"loading {a.nodes} nodes x {a.fanout} edges ...")
batch, n = [], 0
for i in range(a.nodes):
    for _ in range(max(1, int(random.expovariate(1 / a.fanout)))):     # skewed fan-out, like real docs
        j = random.randrange(a.nodes)
        if j != i:
            batch.append({"tenant": "bench", "impFrom": f"n{i}", "impTo": f"n{j}", "rel": "REFERS_TO" if j % 3 else "PART_OF",
                          "validTo": None})
            n += 1
    if len(batch) >= 10000:
        db.edges.insert_many(batch); batch = []
if batch:
    db.edges.insert_many(batch)
db.edges.create_index([("tenant", 1), ("impFrom", 1), ("rel", 1), ("validTo", 1)])
print(f"{n} edges loaded")
for hops in (2, 3, 4):
    t, sizes = [], []
    for _ in range(a.queries):
        s = f"n{random.randrange(a.nodes)}"
        t0 = time.perf_counter()
        rows = list(db.edges.aggregate([
            {"$match": {"tenant": "bench", "impFrom": s}}, {"$limit": 1},
            {"$graphLookup": {"from": "edges", "startWith": "$impFrom", "connectFromField": "impTo", "connectToField": "impFrom",
                              "as": "p", "maxDepth": hops - 1, "restrictSearchWithMatch": {"tenant": "bench", "validTo": None}}},
            {"$project": {"n": {"$size": "$p"}}}]))
        t.append((time.perf_counter() - t0) * 1000)
        sizes.append(rows[0]["n"] if rows else 0)
    t.sort()
    print(f"{hops} hops: p50 {statistics.median(t):7.1f} ms   p95 {t[int(len(t) * .95) - 1]:7.1f} ms   "
          f"median edges reached {int(statistics.median(sizes))}")
