"""MongoDB persistence + versioned, evidence-based ingest.

Collections (one tenant field everywhere so many business units can share a cluster):
  sources     one doc per file: current hash/version + version history
  entities    one doc per node (_id = entity id, e.g. "product:ucl"), aliases, definedIn
  edges       one doc per edge *interval*: {src, rel, dst, evidence[], validFrom, validTo}
              -> an edge is open while at least one source asserts it; closed (never deleted) when none does
  chunks      text chunks (+ optional embedding) for hybrid search, linked to entities
  change_log  every edge/evidence change per ingest run: drives impact analysis + alerts
  runs        one doc per ingest run (stats, errors, timing)
  source_versions  raw content of every ingested version (for diffs and audit)
"""
COLLECTIONS = ("sources", "source_versions", "entities", "edges", "chunks", "change_log", "runs")
import datetime as dt, os, time, uuid
from .ontology import STRUCT_RELS, CLAIM_RELS, SOFT_RELS, ORIGIN_RANK, CONF_RANK, IMPACT_UPWARD, NO_IMPACT_INTO
from .pipeline import load_docs, resolve_all, run

TENANT = os.environ.get("POC_TENANT", "piramal")
NO_TRAVERSE_SRC = {"doc", "platform", "org"}   # soft mentions from hub nodes do not propagate impact


def rel_kind(rel):
    return "CLAIM" if rel in CLAIM_RELS else "SOFT" if rel in SOFT_RELS else "STRUCT"


def impact_dir(src, rel, dst):
    """(impFrom, impTo): a change to impFrom impacts impTo. None = this edge does not carry impact."""
    if rel == "REFERENCES":
        return None, None
    if rel in IMPACT_UPWARD:
        return (src, dst) if _type(dst) not in NO_IMPACT_INTO else (None, None)
    if rel_kind(rel) == "SOFT" and _type(src) in NO_TRAVERSE_SRC:
        return None, None
    return dst, src


def is_offline(db):
    from .minimongo import Database
    return isinstance(db, Database)


def connect(uri=None, db_name=None, offline=False):
    if offline or os.environ.get("POC_OFFLINE") == "1":
        from .minimongo import Database
        return Database(os.environ.get("POC_OFFLINE_DB", ".offline_db.pkl"))
    from pymongo import MongoClient
    uri = uri or os.environ.get("MONGODB_URI", "mongodb://localhost:27017/?directConnection=true")
    return MongoClient(uri)[db_name or os.environ.get("POC_DB", "enterprise_context")]


def ensure_indexes(db):
    db.edges.create_index([("tenant", 1), ("dst", 1), ("rel", 1), ("validTo", 1)])   # reverse traversal (impact)
    db.edges.create_index([("tenant", 1), ("src", 1), ("rel", 1), ("validTo", 1)])   # forward traversal
    db.edges.create_index([("tenant", 1), ("impFrom", 1), ("rel", 1), ("validTo", 1)])  # impact traversal
    db.edges.create_index([("tenant", 1), ("key", 1), ("validTo", 1)])
    db.edges.create_index([("tenant", 1), ("evidence.sourceId", 1), ("validTo", 1)])
    db.chunks.create_index([("tenant", 1), ("sourceId", 1), ("validTo", 1)])
    db.chunks.create_index([("tenant", 1), ("entities", 1)])
    db.change_log.create_index([("tenant", 1), ("runId", 1)])
    db.entities.create_index([("tenant", 1), ("aliases", 1)])
    db.runs.create_index([("tenant", 1), ("ts", 1)])
    db.source_versions.create_index([("tenant", 1), ("sourceId", 1), ("version", 1)])


def _best(evidence):
    if not evidence:
        return None, None
    b = max(evidence, key=lambda e: (ORIGIN_RANK.get(e["origin"], 0), CONF_RANK.get(e["confidence"], 0)))
    return b["origin"], b["confidence"]


def _type(eid):
    return eid.split(":", 1)[0]


def last_run(db):
    runs = sorted(db.runs.find({"tenant": TENANT}), key=lambda r: (r["ts"], r["startedAt"]))
    return runs[-1] if runs else None


def ingest(db, folder, as_of=None, run_id=None, embedder=None, log=print, snapshot=False, force=False, label=None):
    """Ingest a folder.
    * unchanged files (same hash) are skipped, unless force=True (re-extract everything, e.g. after a glossary change)
    * snapshot=True: the folder is the WHOLE library, so sources missing from it are retired (their edges lose evidence)
    * files that fail to parse are reported and keep their last good version"""
    started = dt.datetime.now(dt.timezone.utc).replace(tzinfo=None)
    t0 = time.perf_counter()
    if as_of is None:
        lr = last_run(db)
        as_of = max(started, lr["ts"] + dt.timedelta(seconds=1)) if lr else started
    run_id = run_id or f"run-{as_of:%Y%m%d}-{uuid.uuid4().hex[:6]}"
    ensure_indexes(db)
    errors = []
    docs = load_docs(folder, errors)
    existing = db.entities.find({"tenant": TENANT})
    defs, res = resolve_all(docs, existing)
    changed, present = [], {d.source_id for d in docs} | {e["sourceId"] for e in errors}
    for d in docs:
        cur = db.sources.find_one({"_id": f"{TENANT}|{d.source_id}"}) or {}
        same = cur.get("currentHash") == d.hash
        if same and not force:
            continue
        version = cur.get("currentVersion", 0) + (0 if same else 1)
        changed.append((d.source_id, d, version, cur.get("currentVersion"), "reextract" if same else ("modified" if cur else "new")))
    if snapshot:
        for s in db.sources.find({"tenant": TENANT, "status": {"$ne": "deleted"}}):
            if s["sourceId"] not in present:
                changed.append((s["sourceId"], None, s["currentVersion"] + 1, s["currentVersion"], "deleted"))
    for e in errors:
        log(f"  ! {e['sourceId']}: {e['error']}  (kept last good version)")
    outs = run([d for _, d, _, _, _ in changed if d], res)

    # entities: upsert definitions (aliases accumulate; never deleted)
    for o in outs.values():
        for k, v in o.new_entities.items():
            defs.setdefault(k, v)
    for eid, e in defs.items():
        db.entities.update_one({"_id": eid}, {
            "$set": {"tenant": TENANT, "type": e["type"], "name": e["name"], "attrs": e.get("attrs", {})},
            "$addToSet": {"aliases": {"$each": e.get("aliases", [])}, "definedIn": {"$each": e.get("definedIn", [])}},
            "$setOnInsert": {"firstSeen": as_of}}, upsert=True)

    stats = {"sources": 0, "new": 0, "modified": 0, "deleted": 0, "reextract": 0, "edge_added": 0, "edge_closed": 0,
             "evidence_added": 0, "evidence_removed": 0, "chunks": 0, "errors": errors}
    for sid, d, version, prev, status in changed:
        o = outs.get(sid)
        new = o.edges if o else {}
        chunks = o.chunks if o else []
        stats["sources"] += 1
        stats[status] += 1
        old = {e["key"]: e for e in db.edges.find({"tenant": TENANT, "validTo": None, "evidence.sourceId": sid})}
        for key, ev in new.items():
            ev = {**ev, "sourceVersion": version, "assertedAt": as_of}
            src, rel, dst = key.split("|")
            if key in old:      # still asserted: refresh this source's evidence, keep "asserted since"
                prev_ev = next(x for x in old[key]["evidence"] if x["sourceId"] == sid)
                ev["assertedAt"] = prev_ev.get("assertedAt", as_of)
                db.edges.update_one({"_id": old[key]["_id"]}, {"$pull": {"evidence": {"sourceId": sid}}})
                db.edges.update_one({"_id": old[key]["_id"]}, {"$push": {"evidence": ev}})
                _refresh_best(db, old[key]["_id"])
                continue
            open_edge = db.edges.find_one({"tenant": TENANT, "key": key, "validTo": None})
            if open_edge:      # another source already asserts it: corroboration
                db.edges.update_one({"_id": open_edge["_id"]}, {"$push": {"evidence": ev}})
                _refresh_best(db, open_edge["_id"])
                _log(db, run_id, as_of, sid, prev, version, "evidence_added", key, ev)
                stats["evidence_added"] += 1
            else:
                n = db.edges.count_documents({"tenant": TENANT, "key": key})
                imp_from, imp_to = impact_dir(src, rel, dst)
                db.edges.insert_one({
                    "_id": f"{TENANT}|{key}|{n}", "tenant": TENANT, "key": key, "src": src, "rel": rel, "dst": dst,
                    "kind": rel_kind(rel), "srcType": _type(src), "dstType": _type(dst),
                    "impFrom": imp_from, "impTo": imp_to,
                    "evidence": [ev], "retiredEvidence": [], "origin": ev["origin"], "confidence": ev["confidence"],
                    "validFrom": as_of, "validTo": None})
                _log(db, run_id, as_of, sid, prev, version, "edge_added", key, ev)
                stats["edge_added"] += 1
        for key, e in old.items():
            if key in new:
                continue
            mine = [x for x in e["evidence"] if x["sourceId"] == sid]
            rest = [x for x in e["evidence"] if x["sourceId"] != sid]
            retired = [{**x, "retiredAt": as_of, "retiredByVersion": version} for x in mine]
            upd = {"$set": {"evidence": rest}}
            if not rest:
                upd["$set"]["validTo"] = as_of
            db.edges.update_one({"_id": e["_id"]}, upd)
            for r in retired:
                db.edges.update_one({"_id": e["_id"]}, {"$push": {"retiredEvidence": r}})
            _refresh_best(db, e["_id"])
            change = "edge_closed" if not rest else "evidence_removed"
            _log(db, run_id, as_of, sid, prev, version, change, key, mine[0] if mine else {},
                 remaining=[x["sourceId"] for x in rest])
            stats[change] += 1
        # chunks: close previous version's chunks, add the new ones
        db.chunks.update_many({"tenant": TENANT, "sourceId": sid, "validTo": None},
                              {"$set": {"validTo": as_of, "current": False}})
        texts = [c["text"] for c in chunks]
        vecs = embedder.embed(texts) if (embedder and texts) else [None] * len(texts)
        for i, (c, v) in enumerate(zip(chunks, vecs)):
            doc = {"tenant": TENANT, "sourceId": sid, "sourceVersion": version, "validFrom": as_of, "validTo": None,
                   "current": True, **c}
            if v is not None:
                doc["embedding"] = v
                doc["embeddingModel"] = embedder.name
            db.chunks.update_one({"_id": f"{TENANT}|{sid}|v{version}|{i}"}, {"$set": doc}, upsert=True)
        stats["chunks"] += len(chunks)
        if d is None:
            db.sources.update_one({"_id": f"{TENANT}|{sid}"}, {
                "$set": {"status": "deleted", "currentHash": None, "currentVersion": version, "lastIngested": as_of},
                "$push": {"versions": {"version": version, "hash": None, "ingestedAt": as_of, "runId": run_id,
                                       "deleted": True, "edges": 0, "chunks": 0}}})
            log(f"  - {sid} v{version}: deleted from library, {len(old)} edges lost this source's evidence")
            continue
        upd = {"$set": {"tenant": TENANT, "sourceId": sid, "kind": d.kind, "title": d.title, "owner": d.owner,
                        "status": "active", "currentHash": d.hash, "currentVersion": version,
                        "contentDate": d.content_date, "lastIngested": as_of, "edgeCount": len(new),
                        "chunkCount": len(chunks)}}
        if status != "reextract":
            upd["$push"] = {"versions": {"version": version, "hash": d.hash, "ingestedAt": as_of, "runId": run_id,
                                         "edges": len(new), "chunks": len(chunks)}}
            db.source_versions.update_one({"_id": f"{TENANT}|{sid}|v{version}"}, {"$set": {
                "tenant": TENANT, "sourceId": sid, "version": version, "hash": d.hash, "content": d.text,
                "ingestedAt": as_of, "runId": run_id}}, upsert=True)
        db.sources.update_one({"_id": f"{TENANT}|{sid}"}, upd, upsert=True)
        log(f"  + {sid} v{version} ({status}): {len(new)} edges, {len(chunks)} chunks")
    if res.ambiguous:
        log(f"  ! {len(res.ambiguous)} ambiguous aliases (first wins): " +
            "; ".join(f"{a}->{k} (not {r})" for a, k, r in res.ambiguous[:5]))
    stats["ambiguous"] = [{"alias": a, "kept": k, "rejected": r} for a, k, r in res.ambiguous]
    stats["durationMs"] = round((time.perf_counter() - t0) * 1000)
    db.runs.update_one({"_id": run_id}, {"$set": {"tenant": TENANT, "ts": as_of, "startedAt": started,
                                                   "folder": str(folder), "label": label, "stats": stats}}, upsert=True)
    if is_offline(db):
        db.save()
    return run_id, stats


def _refresh_best(db, _id):
    e = db.edges.find_one({"_id": _id})
    o, c = _best(e["evidence"])
    if o:
        db.edges.update_one({"_id": _id}, {"$set": {"origin": o, "confidence": c}})


def _log(db, run_id, as_of, sid, prev, version, change, key, ev, **extra):
    src, rel, dst = key.split("|")
    db.change_log.insert_one({"tenant": TENANT, "runId": run_id, "ts": as_of, "sourceId": sid,
                              "fromVersion": prev, "toVersion": version, "change": change, "key": key,
                              "src": src, "rel": rel, "dst": dst, "kind": rel_kind(rel),
                              "quote": ev.get("quote", ""), **extra})
