"""The demo questions, as MongoDB aggregations. Every function returns plain dicts (used by demo.py and app.py)."""
import re, time
from .ontology import IMPACT_RELS, CLAIM_RELS, REQUIRED_PRODUCT_CLAIMS, ACTIVE_LIFECYCLES, NEIGHBOR_RELS
from .store import TENANT

OPEN = {"validTo": None}
GAP_CUES = re.compile(r"not (?:built|defined|documented|decided|screen)\w*|\bTBD\b|to be decided|pending|missing|\?\s*$", re.I)


def as_of_filter(as_of):
    if as_of is None:
        return {"validTo": None}
    return {"validFrom": {"$lte": as_of}, "$or": [{"validTo": None}, {"validTo": {"$gt": as_of}}]}


def names(db, ids):
    return {e["_id"]: e["name"] for e in db.entities.find({"_id": {"$in": list(ids)}})}


# ---------------------------------------------------------------- 1. impact analysis ($graphLookup)
CASCADE_RELS = [r for r in IMPACT_RELS if r not in ("REFERS_TO", "MENTIONS", "REFERENCES")]
SOFT = ["REFERS_TO", "MENTIONS"]


def impact_pipeline(entity_id, max_depth=3, as_of=None):
    """Reverse traversal: who depends on entity_id.
    Stage A: structural/business-rule cascade, up to max_depth hops (the "what breaks" chain).
    Stage B: one-line textual mentions of the seed or anything in the cascade (the "who should re-read" list)."""
    t = as_of_filter(as_of)
    return [
        {"$match": {"_id": entity_id}},
        {"$graphLookup": {"from": "edges", "startWith": "$_id", "connectFromField": "impTo", "connectToField": "impFrom",
                          "as": "cascade", "maxDepth": max_depth - 1, "depthField": "depth",
                          "restrictSearchWithMatch": {"tenant": TENANT, "rel": {"$in": CASCADE_RELS}, **t}}},
        {"$graphLookup": {"from": "edges", "startWith": {"$concatArrays": [["$_id"], "$cascade.impTo"]},
                          "connectFromField": "impTo", "connectToField": "impFrom", "as": "mentions", "maxDepth": 0,
                          "restrictSearchWithMatch": {"tenant": TENANT, "rel": {"$in": SOFT}, **t}}},
        {"$project": {"edges": {"$concatArrays": ["$cascade", "$mentions"]}}},
        {"$unwind": "$edges"},                               # one doc per edge: avoids the 16MB document limit
        {"$replaceRoot": {"newRoot": "$edges"}},
        {"$project": {"src": 1, "rel": 1, "dst": 1, "impFrom": 1, "impTo": 1, "depth": 1, "kind": 1, "confidence": 1,
                      "sources": "$evidence.sourceId", "quote": "$evidence.quote"}},
    ]


def impact(db, entity_id, max_depth=3, as_of=None):
    t0 = time.perf_counter()
    rows = list(db.entities.aggregate(impact_pipeline(entity_id, max_depth, as_of)))
    ms = round((time.perf_counter() - t0) * 1000, 1)
    hits, mentions, graph = {}, {}, []
    for r in rows:
        if r.get("depth") is not None and r["rel"] in CASCADE_RELS and r["impTo"] != entity_id:
            h = hits.setdefault(r["impTo"], {"entity": r["impTo"], "hop": r["depth"] + 1, "via": [], "sources": set(),
                                             "confidence": set()})
            h["hop"] = min(h["hop"], r["depth"] + 1)
            h["via"].append(f'{r["src"]} {r["rel"]} {r["dst"]}')
            graph.append({"from": r["impFrom"], "to": r["impTo"], "rel": r["rel"], "src": r["src"], "dst": r["dst"],
                          "hop": r["depth"] + 1, "quote": (r.get("quote") or [""])[0], "sources": r["sources"]})
            h["sources"].update(r["sources"])
            h["confidence"].add(r["confidence"])
    for r in rows:
        if r["rel"] in SOFT and r["impTo"] and r["impTo"] not in hits and r["impTo"] != entity_id:
            m = mentions.setdefault(r["impTo"], {"entity": r["impTo"], "mentions": set(), "sources": set(), "quote": r["quote"][0] if r["quote"] else ""})
            m["mentions"].add(r["dst"])
            m["sources"].update(r["sources"])
    nm = names(db, list(hits) + list(mentions) + [entity_id])
    docs = {}
    for h in list(hits.values()) + list(mentions.values()):
        h["name"] = nm.get(h["entity"], h["entity"])
        h["sources"] = sorted(h["sources"])
        for k in ("confidence", "mentions"):
            if k in h:
                h[k] = sorted(h[k])
        for s in h["sources"]:
            docs.setdefault(s, set()).add(h["entity"])
    owners = {s["sourceId"]: s.get("owner") for s in db.sources.find({"tenant": TENANT, "sourceId": {"$in": list(docs)}})}
    return {"entity": entity_id, "name": nm.get(entity_id, entity_id), "ms": ms, "rows": len(rows),
            "edges": graph,
            "impacted": sorted(hits.values(), key=lambda h: (h["hop"], h["entity"])),
            "mentioned_by": sorted(mentions.values(), key=lambda m: m["entity"]),
            "docs_to_review": [{"sourceId": s, "owner": owners.get(s), "entities": len(v)}
                               for s, v in sorted(docs.items(), key=lambda kv: (-len(kv[1]), kv[0]))]}


# ---------------------------------------------------------------- 2. conflicts across sources
def conflicts(db, as_of=None):
    """For each (entity, claim relation), compare what each source says. Different sets -> conflict.
    Also flags claims that the authoritative source retracted but another source still asserts (stale doc)."""
    rows = _conflict_rows(db, as_of)
    out = []
    for r in rows:
        sets = {s["source"]: sorted(s["values"]) for s in r["bySource"]}
        if len({tuple(v) for v in sets.values()}) > 1:
            out.append({"entity": r["_id"]["src"], "rel": r["_id"]["rel"], "bySource": sets})
    return out


def _conflict_rows(db, as_of):
    """Two $group stages: (entity, rel, source) -> values, then (entity, rel) -> [per-source values].
    With as_of, the evidence that was valid on that date is used (current + retired evidence, filtered by date)."""
    if as_of is None:
        ev = [{"$unwind": "$evidence"}]
    else:
        ev = [{"$project": {"src": 1, "rel": 1, "dst": 1, "evidence": {"$concatArrays": ["$evidence", "$retiredEvidence"]}}},
              {"$unwind": "$evidence"},
              {"$match": {"evidence.assertedAt": {"$lte": as_of},
                          "$or": [{"evidence.retiredAt": {"$exists": False}}, {"evidence.retiredAt": {"$gt": as_of}}]}}]
    return db.edges.aggregate([
        {"$match": {"tenant": TENANT, "rel": {"$in": CLAIM_RELS}, **as_of_filter(as_of)}}, *ev,
        {"$group": {"_id": {"src": "$src", "rel": "$rel", "source": "$evidence.sourceId"}, "values": {"$addToSet": "$dst"}}},
        {"$group": {"_id": {"src": "$_id.src", "rel": "$_id.rel"},
                    "bySource": {"$push": {"source": "$_id.source", "values": "$values"}}}},
    ])


def flow_disagreements(db):
    """Same event, different named producer: e.g. who triggers fcu-service (CC platform vs CDS service)?
    Resolved when one producer is PART_OF the other (granularity difference, not a real conflict)."""
    rows = db.edges.aggregate([
        {"$match": {"tenant": TENANT, "rel": "TRIGGERED_BY", **OPEN}},
        {"$group": {"_id": "$src", "senders": {"$push": {"sender": "$dst", "sources": "$evidence.sourceId"}}}}])
    part_of = {(e["src"], e["dst"]) for e in db.edges.find({"tenant": TENANT, "rel": "PART_OF", **OPEN})}
    out = []
    for r in rows:
        senders = [s["sender"] for s in r["senders"]]
        for i, a in enumerate(senders):
            for b in senders[i + 1:]:
                if (a, b) in part_of or (b, a) in part_of:
                    child, parent = (a, b) if (a, b) in part_of else (b, a)
                    out.append({"receiver": r["_id"], "resolved": True, "detail": f"{child} PART_OF {parent}",
                                "senders": {s["sender"]: s["sources"] for s in r["senders"] if s["sender"] in (a, b)}})
    return out


# ---------------------------------------------------------------- 3. gap report
def gaps(db, product_id=None):
    prods = list(db.edges.find({"tenant": TENANT, "rel": "LIFECYCLE", **OPEN, **({"src": product_id} if product_id else {})}))
    out = []
    for p in prods:
        pid = p["src"]
        have = {e["rel"] for e in db.edges.find({"tenant": TENANT, "src": pid, "rel": {"$in": CLAIM_RELS}, **OPEN})}
        missing = [r for r in REQUIRED_PRODUCT_CLAIMS if r not in have]
        cues = []
        al = [x.lower() for x in _aliases(db, pid) if len(x) > 3]
        path_rx = "|".join(re.escape(x) for x in al) or "^$"
        for c in db.chunks.find({"tenant": TENANT, "validTo": None,
                                 "$or": [{"entities": pid}, {"path": {"$regex": path_rx, "$options": "i"}}]}):
            about = any(x in c["path"].lower() for x in al)          # chunk from a doc/section about this product
            prose = "\n".join(l for l in c["text"].splitlines() if not l.strip().startswith("|"))
            for sent in re.split(r"(?<=[.!?])\s+|\n+", prose):
                if len(sent) > 25 and GAP_CUES.search(sent) and (about or any(x in sent.lower() for x in al)):
                    cues.append({"sourceId": c["sourceId"], "path": c["path"], "text": sent.strip()[:220]})
        if missing or (product_id and cues):
            out.append({"product": pid, "lifecycle": p["dst"], "severity":
                        "HIGH" if p["dst"] in ACTIVE_LIFECYCLES and missing else "INFO",
                        "missing_rules": missing, "open_items_in_text": cues})
    return out


def _aliases(db, eid):
    e = db.entities.find_one({"_id": eid}) or {}
    return [a.lstrip("=") for a in e.get("aliases", [])] or [eid]


# ---------------------------------------------------------------- 4. integration gaps
def transport_gaps(db):
    """One row per documented hop (source + trigger) whose transport is UNKNOWN."""
    hops = {}
    for r in db.edges.find({"tenant": TENANT, "rel": "TRIGGERED_BY", **OPEN}):
        for ev in r["evidence"]:
            if str((ev.get("attrs") or {}).get("transport", "")).upper().startswith("UNKNOWN"):
                h = hops.setdefault((ev["sourceId"], ev["attrs"].get("trigger")),
                                    {"sourceId": ev["sourceId"], "trigger": ev["attrs"].get("trigger"), "senders": set(), "receivers": set()})
                h["senders"].add(r["dst"])
                h["receivers"].add(r["src"])
    return [{**h, "senders": sorted(h["senders"]), "receivers": sorted(h["receivers"])}
            for h in sorted(hops.values(), key=lambda h: (h["sourceId"], str(h["trigger"])))]


def topic_drift(db):
    """Docs vs code for Kafka topics: topic only in docs (code not updated), or code still uses a topic the docs dropped."""
    out = []
    for t in db.entities.find({"tenant": TENANT, "type": "topic"}):
        es = list(db.edges.find({"tenant": TENANT, "dst": t["_id"], "rel": {"$in": ["PUBLISHES", "CONSUMES", "USES"]}, **OPEN}))
        code = [e for e in es if any(ev["origin"] == "code" for ev in e["evidence"])]
        docs = [e for e in es if any(ev["origin"] == "structured" for ev in e["evidence"])]
        retired = [e for e in db.edges.find({"tenant": TENANT, "dst": t["_id"], "rel": {"$in": ["PUBLISHES", "CONSUMES", "USES"]}})
                   if e.get("retiredEvidence")]
        if docs and not code:
            out.append({"topic": t["name"], "issue": "in docs, not in code",
                        "docs": sorted({ev["sourceId"] for e in docs for ev in e["evidence"]})})
        if code and not docs and retired:
            out.append({"topic": t["name"], "issue": "code still uses it, docs dropped it",
                        "code_users": sorted({f'{e["src"]} {e["rel"]}' for e in code}),
                        "dropped_by": sorted({ev["sourceId"] for e in retired for ev in e["retiredEvidence"]})})
    return out


def code_doc_drift(db):
    """Business claim in docs that should be backed by code config but is not (e.g. Prism-only routing)."""
    route = list(db.edges.find({"tenant": TENANT, "rel": "FCU_ROUTE", "dst": "route:prism-only", **OPEN}))
    if not any(ev["origin"] == "code" for e in route for ev in e["evidence"]):
        return []
    return [{"product": e["src"], "claim": "FCU_ROUTE = Prism only", "docs": [ev["sourceId"] for ev in e["evidence"]],
             "issue": "not in code config prism.only.products"}
            for e in route if not any(ev["origin"] == "code" for ev in e["evidence"]) and e["src"].startswith("product:")]


# ---------------------------------------------------------------- 5. change log + time travel
def changes(db, run_id):
    return list(db.change_log.find({"tenant": TENANT, "runId": run_id, "kind": {"$in": ["STRUCT", "CLAIM"]}}))


def run_ids(db):
    return [r["_id"] for r in runs(db)]


def runs(db):
    return sorted(db.runs.find({"tenant": TENANT}), key=lambda r: (r["ts"], r["startedAt"]))


def stale_assertions(db, run_id):
    """Evidence removed by one source while another still asserts it: the other doc is probably stale."""
    return [{"edge": c["key"], "retractedBy": c["sourceId"], "stillAssertedBy": c["remaining"]}
            for c in db.change_log.find({"tenant": TENANT, "runId": run_id, "change": "evidence_removed",
                                         "kind": {"$in": ["STRUCT", "CLAIM"]}})]


def facts(db, entity_id, as_of=None):
    """Edges valid at as_of, with the sources that asserted them AT THAT TIME (evidence + retired evidence)."""
    out = []
    for e in db.edges.find({"tenant": TENANT, "src": entity_id, "rel": {"$in": NEIGHBOR_RELS}, **as_of_filter(as_of)}):
        evs = e["evidence"] + e.get("retiredEvidence", [])
        if as_of:
            evs = [x for x in evs if x["assertedAt"] <= as_of and (x.get("retiredAt") is None or x["retiredAt"] > as_of)]
        else:
            evs = e["evidence"]
        out.append({**e, "evidenceAt": evs})
    return sorted(out, key=lambda e: (e["rel"], e["dst"]))


# ---------------------------------------------------------------- 6. GraphRAG context pack
def context_pack(db, question, embedder, offline=False, k=6, hops=2):
    from .search import hybrid_search
    hits = hybrid_search(db, question, embedder, TENANT, k=k, offline=offline)
    seeds = []
    for h in hits:
        for e in [h.get("anchor")] + h.get("entities", []):
            if e and e not in seeds and not e.startswith("doc:"):
                seeds.append(e)
    seeds = seeds[:12]
    rows = db.entities.aggregate([
        {"$match": {"_id": {"$in": seeds}}},
        {"$graphLookup": {"from": "edges", "startWith": "$_id", "connectFromField": "dst", "connectToField": "src",
                          "as": "out", "maxDepth": hops - 1, "depthField": "depth",
                          "restrictSearchWithMatch": {"tenant": TENANT, "validTo": None, "rel": {"$in": NEIGHBOR_RELS}}}},
        {"$unwind": "$out"}, {"$replaceRoot": {"newRoot": "$out"}}])
    facts_ = {}
    for r in rows:
        facts_[r["key"]] = {"fact": f'{r["src"]} {r["rel"]} {r["dst"]}', "confidence": r["confidence"],
                            "sources": sorted({ev["sourceId"] for ev in r["evidence"]})}
    return {"question": question, "passages": [{"sourceId": h["sourceId"], "v": h["sourceVersion"], "path": h["path"],
                                                "text": h["text"][:400]} for h in hits],
            "graph_facts": list(facts_.values())[:40]}


# ---------------------------------------------------------------- 7. explorer helpers (web app)
TYPE_ORDER = ["product", "platform", "module", "service", "topic", "status", "rule", "decision", "initiative",
              "incident", "api", "journey", "step", "variant", "flag", "concept", "role", "route", "allocation",
              "lifecycle", "class", "org", "action", "doc"]


def search_entities(db, q, limit=25):
    q = (q or "").strip()
    if not q:
        return []
    rx = {"$regex": re.escape(q), "$options": "i"}
    rows = list(db.entities.find({"tenant": TENANT, "$or": [{"_id": rx}, {"name": rx}, {"aliases": rx}]}))
    ql = q.lower()

    def score(e):
        exact = ql == e["name"].lower() or ql in [a.lstrip("=").lower() for a in e.get("aliases", [])]
        t = TYPE_ORDER.index(e["type"]) if e["type"] in TYPE_ORDER else 99
        return (not exact, not e["name"].lower().startswith(ql), t, len(e["_id"]))
    return [{"id": e["_id"], "name": e["name"], "type": e["type"]} for e in sorted(rows, key=score)[:limit]]


def entity_view(db, eid, as_of=None):
    e = db.entities.find_one({"_id": eid})
    if not e:
        return None
    t = as_of_filter(as_of)

    def pack(edge):
        evs = edge["evidence"] + edge.get("retiredEvidence", []) if as_of else edge["evidence"]
        if as_of:
            evs = [x for x in evs if x["assertedAt"] <= as_of and (x.get("retiredAt") is None or x["retiredAt"] > as_of)]
        return {"key": edge["key"], "src": edge["src"], "rel": edge["rel"], "dst": edge["dst"], "kind": edge["kind"],
                "confidence": edge["confidence"], "origin": edge["origin"], "validFrom": edge["validFrom"],
                "validTo": edge["validTo"],
                "evidence": [{"sourceId": x["sourceId"], "quote": x.get("quote", ""), "origin": x["origin"],
                              "confidence": x["confidence"], "v": x.get("sourceVersion")} for x in evs],
                "retired": [{"sourceId": x["sourceId"], "retiredAt": x.get("retiredAt"), "quote": x.get("quote", "")}
                            for x in edge.get("retiredEvidence", [])]}
    out = [pack(x) for x in db.edges.find({"tenant": TENANT, "src": eid, **t})]
    inc = [pack(x) for x in db.edges.find({"tenant": TENANT, "dst": eid, **t})]
    history = [pack(x) for x in db.edges.find({"tenant": TENANT, "src": eid, "kind": "CLAIM", "validTo": {"$ne": None}})]
    ids = {x["dst"] for x in out} | {x["src"] for x in inc}
    chunks = [{"sourceId": c["sourceId"], "v": c["sourceVersion"], "path": c["path"], "text": c["text"][:600]}
              for c in db.chunks.find({"tenant": TENANT, "current": True, "$or": [{"anchor": eid}, {"entities": eid}]})][:12]
    return {"entity": {"id": e["_id"], "name": e["name"], "type": e["type"], "aliases": e.get("aliases", []),
                       "attrs": e.get("attrs", {}), "definedIn": e.get("definedIn", [])},
            "names": names(db, ids), "out": sorted(out, key=lambda x: (x["kind"] != "CLAIM", x["rel"], x["dst"])),
            "in": sorted(inc, key=lambda x: (x["kind"] == "SOFT", x["rel"], x["src"])),
            "history": history, "chunks": chunks}


def overview(db):
    c = lambda col, q=None: db[col].count_documents({"tenant": TENANT, **(q or {})})
    kinds = {k: c("edges", {"validTo": None, "kind": k}) for k in ("STRUCT", "CLAIM", "SOFT")}
    types = {}
    for e in db.entities.find({"tenant": TENANT}):
        types[e["type"]] = types.get(e["type"], 0) + 1
    return {"sources": c("sources", {"status": {"$ne": "deleted"}}), "entities": c("entities"),
            "edgesOpen": c("edges", {"validTo": None}), "edgesClosed": c("edges", {"validTo": {"$ne": None}}),
            "chunks": c("chunks", {"current": True}), "changes": c("change_log"), "edgeKinds": kinds,
            "entityTypes": dict(sorted(types.items(), key=lambda kv: -kv[1]))}
