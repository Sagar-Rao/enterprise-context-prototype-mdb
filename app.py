#!/usr/bin/env python3
"""Enterprise Context prototype: web app over MongoDB.   python app.py   ->  http://localhost:8000

The app manages a document LIBRARY (./workspace). Edit / upload / delete docs in the browser (or drop files into
./workspace with any editor or a git pull), then click "Ingest changes": the graph, vectors and change log in
MongoDB are updated incrementally and every view (impact, quality, time travel, ask) reflects the new state.

PROTOTYPE - NOT PRODUCTION READY: single-user, no authentication, no TLS. See PROTOTYPE-NOTICE.md.

Env: MONGODB_URI, POC_DB, POC_TENANT, EMBED_API_KEY / EMBED_BASE_URL / EMBED_MODEL (optional, your embedding endpoint),
LLM_API_KEY / LLM_BASE_URL / LLM_MODEL (optional, your OpenAI-compatible chat endpoint; all three required),
POC_OFFLINE=1 (in-memory stand-in, no MongoDB), HOST (default 127.0.0.1), PORT (default 8000)."""
import datetime as dt, difflib, hashlib, json, os, shutil, sys, threading, time, traceback, urllib.error, urllib.request
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from urllib.parse import urlparse, parse_qs

ROOT = Path(__file__).resolve().parent
sys.path.insert(0, str(ROOT))
from poc.store import connect, ingest, is_offline, ensure_indexes, TENANT, COLLECTIONS   # noqa: E402
from poc import queries as Q                                                              # noqa: E402
from poc.search import get_embedder, search_index_definitions, http_error_text, HashEmbedder  # noqa: E402
from poc.pipeline import EXTS                                                             # noqa: E402

WORKSPACE = Path(os.environ.get("POC_WORKSPACE", ROOT / "workspace"))
WEB = ROOT / "web"
SEED_DATE = dt.datetime(2026, 10, 20)
DROPS = {p.name: p for p in sorted((ROOT / "docs").iterdir()) if p.is_dir() and p.name != "v1"}

DB = None
MAX_BODY = 5 * 1024 * 1024    # prototype guard on request size
EMB = None
LOCK = threading.RLock()          # serialises writes (and everything when using the in-memory stand-in)
STATE = {"search": "client-side (starting)", "search_ready": False, "mode": None, "startup_error": None}
LLM = {"status": "off (set LLM_API_KEY, LLM_BASE_URL, LLM_MODEL)", "no_temperature": False}
SEARCH_THREAD = {"t": None}


# ---------------------------------------------------------------- helpers
def jdefault(o):
    if isinstance(o, (dt.datetime, dt.date)):
        return o.isoformat()
    if isinstance(o, set):
        return sorted(o)
    return str(o)


def parse_date(s):
    if not s:
        return None
    return dt.datetime.fromisoformat(s[:19]) if "T" in s else dt.datetime.fromisoformat(s[:10])


def safe_path(rel):
    rel = (rel or "").replace("\\", "/").strip("/")
    p = (WORKSPACE / rel).resolve()
    if not rel or WORKSPACE.resolve() not in p.parents or p.suffix.lower() not in EXTS:
        raise ValueError(f"invalid document path: {rel!r} (allowed: {', '.join(EXTS)} under the library)")
    return p


def sha(text):
    return hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def library_status():
    """Workspace files vs what MongoDB last ingested: unchanged / modified / new / deleted (pending ingest)."""
    srcs = {s["sourceId"]: s for s in DB.sources.find({"tenant": TENANT})}
    files = {}
    if WORKSPACE.exists():
        for p in sorted(WORKSPACE.rglob("*")):
            if p.is_file() and p.suffix.lower() in EXTS and not any(x.startswith(".") for x in p.relative_to(WORKSPACE).parts):
                files[str(p.relative_to(WORKSPACE)).replace("\\", "/")] = p
    out = []
    for sid, p in files.items():
        text = p.read_text(encoding="utf-8", errors="replace")
        s = srcs.get(sid)
        if not s or s.get("status") == "deleted":
            st = "new"
        elif s["currentHash"] != sha(text):
            st = "modified"
        else:
            st = "unchanged"
        out.append({"path": sid, "status": st, "bytes": len(text.encode()), "version": (s or {}).get("currentVersion"),
                    "owner": (s or {}).get("owner"), "title": (s or {}).get("title"), "edges": (s or {}).get("edgeCount"),
                    "chunks": (s or {}).get("chunkCount"), "lastIngested": (s or {}).get("lastIngested"),
                    "simulated": "SIMULATED" in text[:600]})
    for sid, s in srcs.items():
        if sid not in files and s.get("status") != "deleted":
            out.append({"path": sid, "status": "deleted", "version": s["currentVersion"], "owner": s.get("owner"),
                        "title": s.get("title"), "edges": s.get("edgeCount"), "chunks": s.get("chunkCount"),
                        "lastIngested": s.get("lastIngested")})
    return sorted(out, key=lambda r: r["path"])


def _search_index_worker():
    """Create the Atlas Vector Search + Atlas Search indexes and wait until they are queryable.
    Atlas Local starts mongod before mongot, so the first attempts can fail with OperationFailure: keep retrying.
    Also rebuilds chunks_vector when the embedder's dimensions changed (e.g. after configuring EMBED_*)."""
    from pymongo.errors import OperationFailure
    from pymongo.operations import SearchIndexModel
    defs = search_index_definitions(EMB.dims)
    names = [d["name"] for d in defs]
    deadline, attempt = time.time() + 900, 0
    while time.time() < deadline:
        attempt += 1
        try:
            if "chunks" not in DB.list_collection_names():
                DB.create_collection("chunks")
            have = {i["name"]: i for i in DB.chunks.list_search_indexes()}
            vec = have.get("chunks_vector")
            if vec:
                fields = (vec.get("latestDefinition") or vec.get("definition") or {}).get("fields") or []
                dims = next((f.get("numDimensions") for f in fields if f.get("type") == "vector"), None)
                if dims and dims != EMB.dims:
                    STATE["search"] = f"client-side for now · rebuilding chunks_vector ({dims} -> {EMB.dims} dims)"
                    DB.chunks.drop_search_index("chunks_vector")
                    for _ in range(60):            # Atlas Local: never re-create a name that still exists
                        time.sleep(2)
                        if "chunks_vector" not in {i["name"] for i in DB.chunks.list_search_indexes()}:
                            break
                    continue
            for d in defs:
                if d["name"] not in have:
                    DB.chunks.create_search_index(SearchIndexModel(definition=d["definition"], name=d["name"], type=d["type"]))
            st = {i["name"]: i for i in DB.chunks.list_search_indexes()}
            if all(st.get(n, {}).get("queryable") for n in names):
                STATE["search"], STATE["search_ready"] = "Atlas Vector Search + Atlas Search", True
                print("  search: Atlas Vector Search + Atlas Search indexes are queryable")
                return
            STATE["search"] = "client-side for now · Atlas indexes building: " + \
                ", ".join(f"{n} {st.get(n, {}).get('status', 'PENDING')}" for n in names)
        except OperationFailure as ex:
            if ex.code == 31082:               # SearchNotEnabled: plain mongod, not Atlas / Atlas Local
                STATE["search"] = ("client-side · this server has no Atlas Search. Use the mongodb/mongodb-atlas-local "
                                   "image (docker compose) or an Atlas cluster")
                return
            STATE["search"] = f"client-side for now · waiting for Atlas Search (attempt {attempt}): {str(ex)[:140]}"
        except Exception as ex:
            STATE["search"] = f"client-side for now · waiting for Atlas Search (attempt {attempt}): {type(ex).__name__}: {str(ex)[:120]}"
        time.sleep(5)
    STATE["search"] = f"client-side · Atlas Search not ready after 15 min ({STATE['search'].split(' · ', 1)[-1]})"


def ensure_search_indexes():
    """Start (once) the background worker that makes the Atlas Search indexes ready."""
    if is_offline(DB):
        STATE["search"] = "client-side (offline stand-in)"
        return
    if STATE["search_ready"]:
        return
    t = SEARCH_THREAD["t"]
    if t and t.is_alive():
        return
    SEARCH_THREAD["t"] = threading.Thread(target=_search_index_worker, daemon=True)
    SEARCH_THREAD["t"].start()


def reembed_if_needed():
    """Re-embed chunks that were embedded by a different model (e.g. after configuring EMBED_*)."""
    q = {"embeddingModel": {"$ne": EMB.name}}
    todo = [(c["_id"], c["text"]) for c in DB.chunks.find(q)]
    if not todo:
        return 0
    print(f"Re-embedding {len(todo)} chunks with {EMB.name} ...")
    for i in range(0, len(todo), 64):
        batch = todo[i:i + 64]
        for (cid, _), v in zip(batch, EMB.embed([t for _, t in batch])):
            DB.chunks.update_one({"_id": cid}, {"$set": {"embedding": v, "embeddingModel": EMB.name}})
    if is_offline(DB):
        DB.save()
    print(f"  re-embedded {len(todo)} chunks")
    return len(todo)


def reset_library():
    """Wipe the PoC collections, restore ./workspace from docs/v1 and ingest it as of 2026-10-20."""
    with LOCK:
        if is_offline(DB):
            DB.drop_all()
        else:
            for c in COLLECTIONS:          # delete_many (not drop) keeps the Atlas Search / Vector Search indexes
                DB[c].delete_many({"tenant": TENANT} if c != "runs" else {"tenant": TENANT})
        if WORKSPACE.exists():
            shutil.rmtree(WORKSPACE)
        shutil.copytree(ROOT / "docs" / "v1", WORKSPACE)
        run_id, stats = ingest(DB, WORKSPACE, as_of=SEED_DATE, embedder=EMB, snapshot=True, label="Initial load (docs/v1)",
                               log=lambda *a: None)
        ensure_search_indexes()
        return run_id, stats


def llm_config():
    key = os.environ.get("LLM_API_KEY", "").strip()
    base = os.environ.get("LLM_BASE_URL", "").strip().rstrip("/")
    model = os.environ.get("LLM_MODEL", "").strip()
    if not (key and base and model):          # no built-in endpoint: all three must be configured
        return "", base, model
    for suffix in ("/chat/completions", "/chat"):
        if base.endswith(suffix):
            base = base[: -len(suffix)]
    return key, base, model


def llm_chat(msgs, timeout=90):
    """OpenAI-compatible /chat/completions. Sends both auth styles (Bearer + api-key) so common gateways work
    unchanged. Retries without temperature for models that only accept the default."""
    key, base, model = llm_config()
    body = {"model": model, "messages": msgs}
    if not LLM["no_temperature"]:
        body["temperature"] = 0
    req = urllib.request.Request(f"{base}/chat/completions", data=json.dumps(body).encode(), headers={
        "Content-Type": "application/json", "Authorization": f"Bearer {key}", "api-key": key})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r:
            return json.loads(r.read())["choices"][0]["message"]["content"]
    except urllib.error.HTTPError as ex:
        msg = http_error_text(ex)
        if ex.code == 400 and "temperature" in msg.lower() and not LLM["no_temperature"]:
            LLM["no_temperature"] = True
            return llm_chat(msgs, timeout)
        raise RuntimeError(msg)
    except urllib.error.URLError as ex:
        raise RuntimeError(f"cannot reach {urlparse(base).netloc}: {ex.reason}")


def llm_probe():
    key, base, model = llm_config()
    if not key:
        LLM["status"] = "off (set LLM_API_KEY, LLM_BASE_URL, LLM_MODEL)"
        return
    where = f"{model} @ {urlparse(base).netloc}"
    LLM["status"] = f"checking {where} …"
    try:
        llm_chat([{"role": "user", "content": "Reply with the single word OK."}], timeout=30)
        LLM["status"] = f"on · {where}"
    except Exception as ex:
        LLM["status"] = f"error · {where}: {str(ex)[:200]}"
    print(f"  LLM: {LLM['status']}")


def llm_answer(question, pack):
    key, base, model = llm_config()
    if not key:
        return None
    ctx = "\n".join(f"[P{i + 1}] ({p['sourceId']} v{p['v']} > {p['path']}) {p['text']}" for i, p in enumerate(pack["passages"]))
    facts = "\n".join(f"[F{i + 1}] {f['fact']} (confidence {f['confidence']}; sources {', '.join(f['sources'])})"
                      for i, f in enumerate(pack["graph_facts"]))
    msgs = [{"role": "system", "content": "You answer questions about the company's business processes using ONLY the "
             "passages [P#] and knowledge-graph facts [F#] given. Cite every claim with [P#] or [F#]. If sources "
             "disagree, say so and name both sources. If the answer is not in the context, say what is missing."},
            {"role": "user", "content": f"Question: {question}\n\nPassages:\n{ctx}\n\nGraph facts:\n{facts}"}]
    try:
        text = llm_chat(msgs)
        LLM["status"] = f"on · {model} @ {urlparse(base).netloc}"
        return {"model": model, "text": text}
    except Exception as ex:
        LLM["status"] = f"error · {model} @ {urlparse(base).netloc}: {str(ex)[:200]}"
        return {"model": model, "error": str(ex)[:300]}


# ---------------------------------------------------------------- API
def api(method, path, qs, body):
    g = lambda k, d=None: (qs.get(k) or [d])[0]
    as_of = parse_date(g("asOf"))

    if path == "/api/status":
        return {"mode": STATE["mode"], "tenant": TENANT, "search": STATE["search"], "searchReady": STATE["search_ready"],
                "embedder": EMB.describe(), "llm": bool(llm_config()[0]), "llmInfo": LLM["status"],
                "drops": list(DROPS), "overview": Q.overview(DB), "runs": len(Q.runs(DB)),
                "pending": sum(1 for f in library_status() if f["status"] != "unchanged"),
                "lastRun": (Q.runs(DB) or [{}])[-1].get("ts"), "seedDate": SEED_DATE}

    if path == "/api/library":
        return {"files": library_status(), "drops": {k: sorted(str(p.relative_to(v)).replace("\\", "/")
                                                            for p in v.rglob("*") if p.is_file()) for k, v in DROPS.items()}}

    if path == "/api/doc" and method == "GET":
        sid = g("path")
        p = safe_path(sid)
        s = DB.sources.find_one({"_id": f"{TENANT}|{sid}"}) or {}
        return {"path": sid, "content": p.read_text(encoding="utf-8") if p.exists() else None,
                "versions": s.get("versions", []), "owner": s.get("owner"), "status": s.get("status"),
                "entities": sorted({e for c in DB.chunks.find({"tenant": TENANT, "sourceId": sid, "current": True})
                                    for e in c.get("entities", [])}),
                "edges": [{"key": e["key"], "rel": e["rel"], "kind": e["kind"]} for e in
                          DB.edges.find({"tenant": TENANT, "validTo": None, "evidence.sourceId": sid})][:400]}

    if path == "/api/doc" and method == "POST":
        p = safe_path(body.get("path"))
        content = body.get("content", "")
        if p.suffix.lower() in (".yaml", ".yml"):
            import yaml
            try:
                yaml.safe_load(content)
            except Exception as ex:
                return {"ok": False, "error": f"YAML error: {ex}"}
        if p.suffix.lower() == ".json":
            try:
                json.loads(content)
            except Exception as ex:
                return {"ok": False, "error": f"JSON error: {ex}"}
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(content, encoding="utf-8")
        return {"ok": True, "path": body.get("path")}

    if path == "/api/doc" and method == "DELETE":
        p = safe_path(g("path"))
        if p.exists():
            p.unlink()
        return {"ok": True}

    if path == "/api/diff":
        sid = g("path")
        a, b = g("a"), g("b", "workspace")
        def text(v):
            if v == "workspace":
                p = safe_path(sid)
                return p.read_text(encoding="utf-8") if p.exists() else ""
            d = DB.source_versions.find_one({"_id": f"{TENANT}|{sid}|v{v}"})
            return d["content"] if d else ""
        if a is None:
            s = DB.sources.find_one({"_id": f"{TENANT}|{sid}"}) or {}
            a = str(s.get("currentVersion") or 0)
        lines = list(difflib.unified_diff(text(a).splitlines(), text(b).splitlines(),
                                          f"{sid} (v{a})", f"{sid} ({'library' if b == 'workspace' else 'v' + b})", lineterm="", n=2))
        return {"a": a, "b": b, "diff": lines}

    if path == "/api/ingest":
        with LOCK:
            run_id, stats = ingest(DB, WORKSPACE, as_of=parse_date(body.get("asOf")), embedder=EMB, snapshot=True,
                                   force=bool(body.get("force")), label=body.get("label") or "Library ingest",
                                   log=lambda *a: None)
        return {"runId": run_id, "stats": stats}

    if path == "/api/drop":
        name = body.get("name")
        if name not in DROPS:
            raise ValueError(f"unknown drop {name}")
        copied = []
        for p in DROPS[name].rglob("*"):
            if p.is_file():
                rel = p.relative_to(DROPS[name])
                (WORKSPACE / rel).parent.mkdir(parents=True, exist_ok=True)
                shutil.copy2(p, WORKSPACE / rel)
                copied.append(str(rel).replace("\\", "/"))
        return {"copied": sorted(copied)}

    if path == "/api/reset":
        run_id, stats = reset_library()
        return {"runId": run_id, "stats": stats}

    if path == "/api/entities":
        return Q.search_entities(DB, g("q"))

    if path == "/api/entity":
        v = Q.entity_view(DB, g("id"), as_of)
        if not v:
            raise KeyError(f"unknown entity {g('id')}")
        return v

    if path == "/api/impact":
        eid, hops = g("id"), int(g("hops", "3"))
        if not DB.entities.find_one({"_id": eid}):
            raise KeyError(f"unknown entity {eid}")
        r = Q.impact(DB, eid, hops, as_of)
        ids = {eid} | {e["from"] for e in r["edges"]} | {e["to"] for e in r["edges"]} | {m["entity"] for m in r["mentioned_by"]}
        r["names"] = Q.names(DB, ids)
        r["pipeline"] = Q.impact_pipeline(eid, hops, as_of)
        return r

    if path == "/api/runs":
        out = []
        for r in reversed(Q.runs(DB)):
            st = r["stats"]
            out.append({"id": r["_id"], "ts": r["ts"], "label": r.get("label"), "stats": {k: v for k, v in st.items() if k != "ambiguous"},
                        "claims": DB.change_log.count_documents({"tenant": TENANT, "runId": r["_id"], "kind": "CLAIM",
                                                                 "fromVersion": {"$ne": None}})})
        return out

    if path == "/api/run":
        rid = g("id")
        ch = [c for c in Q.changes(DB, rid) if c["fromVersion"] is not None]
        for c in ch:
            c.pop("_id", None)
        seeds = []
        for c in ch:
            if c["kind"] == "CLAIM" and c["src"] not in seeds:
                seeds.append(c["src"])
        impacts = []
        for s in seeds:
            r = Q.impact(DB, s, 3)
            impacts.append({"entity": s, "name": r["name"], "dependants": len(r["impacted"]), "mentions": len(r["mentioned_by"]),
                            "docs": r["docs_to_review"][:8]})
        run = DB.runs.find_one({"_id": rid}) or {}
        return {"run": {"id": rid, "ts": run.get("ts"), "label": run.get("label"), "stats": run.get("stats")},
                "changes": ch, "stale": Q.stale_assertions(DB, rid), "impacts": impacts}

    if path == "/api/quality":
        return {"conflicts": Q.conflicts(DB, as_of), "flows": Q.flow_disagreements(DB), "gaps": Q.gaps(DB),
                "transport": Q.transport_gaps(DB), "topicDrift": Q.topic_drift(DB), "codeDrift": Q.code_doc_drift(DB)}

    if path == "/api/ask":
        ensure_search_indexes()            # no-op once ready; restarts the worker if it gave up
        q = (body.get("q") or "").strip()
        if not q:
            raise ValueError("empty question")
        t0 = time.perf_counter()
        atlas = STATE["search_ready"] and not is_offline(DB)
        pack = Q.context_pack(DB, q, EMB, offline=not atlas)
        pack["ms"] = round((time.perf_counter() - t0) * 1000)
        pack["retrieval"] = (f"Atlas $vectorSearch + $search · {EMB.name}" if atlas else f"client-side ranking · {EMB.name}")
        pack["answer"] = llm_answer(q, pack)
        return pack

    raise KeyError(f"no route {method} {path}")


# ---------------------------------------------------------------- HTTP
class H(BaseHTTPRequestHandler):
    server_version = "EnterpriseContextPoC/1.0"

    def log_message(self, fmt, *args):
        if "/api/events" not in (args[0] if args else ""):
            sys.stderr.write("  %s %s\n" % (self.command, self.path[:120]))

    def _send(self, code, payload, ctype="application/json"):
        data = payload if isinstance(payload, bytes) else json.dumps(payload, default=jdefault).encode()
        self.send_response(code)
        self.send_header("Content-Type", ctype)
        self.send_header("Content-Length", str(len(data)))
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        self.wfile.write(data)

    def _handle(self, method):
        u = urlparse(self.path)
        if u.path == "/api/events":
            return self._events()
        if u.path.startswith("/api/"):
            body = {}
            n = int(self.headers.get("Content-Length") or 0)
            if n > MAX_BODY:
                return self.send_error(413, "request body too large")
            if n:
                body = json.loads(self.rfile.read(n) or b"{}")
            try:
                if is_offline(DB) or method != "GET":
                    with LOCK:
                        res = api(method, u.path, parse_qs(u.query), body)
                else:
                    res = api(method, u.path, parse_qs(u.query), body)
                return self._send(200, res)
            except (KeyError, ValueError) as ex:
                return self._send(404 if isinstance(ex, KeyError) else 400, {"error": str(ex).strip("'\"")})
            except Exception as ex:
                traceback.print_exc()
                return self._send(500, {"error": f"{type(ex).__name__}: {ex}"})
        f = (WEB / (u.path.lstrip("/") or "index.html")).resolve()
        if WEB.resolve() not in f.parents or not f.is_file():
            f = WEB / "index.html"
        ctype = {".html": "text/html; charset=utf-8", ".js": "application/javascript; charset=utf-8",
                 ".css": "text/css; charset=utf-8", ".svg": "image/svg+xml"}.get(f.suffix, "application/octet-stream")
        self._send(200, f.read_bytes(), ctype)

    def _events(self):
        """Server-sent events: one message per new change_log entry. Uses a MongoDB change stream on Atlas / Atlas
        Local (replica set); falls back to polling on the offline stand-in."""
        self.send_response(200)
        self.send_header("Content-Type", "text/event-stream")
        self.send_header("Cache-Control", "no-store")
        self.end_headers()
        def emit(obj):
            self.wfile.write(f"data: {json.dumps(obj, default=jdefault)}\n\n".encode())
            self.wfile.flush()
        try:
            emit({"type": "hello", "via": "polling" if is_offline(DB) else "change stream"})
            if not is_offline(DB):
                pipeline = [{"$match": {"operationType": "insert", "fullDocument.tenant": TENANT}}]
                with DB.change_log.watch(pipeline, max_await_time_ms=10000) as stream:
                    while True:
                        ch = stream.try_next()
                        if ch is None:
                            emit({"type": "ping"})
                            continue
                        c = ch["fullDocument"]
                        c.pop("_id", None)
                        emit({"type": "change", "change": c})
            else:
                with LOCK:
                    seen = DB.change_log.count_documents({})
                while True:
                    time.sleep(1)
                    with LOCK:
                        rows = DB.change_log.docs[seen:]
                        seen = len(DB.change_log.docs)
                    for c in rows[:200]:
                        c = {k: v for k, v in c.items() if k != "_id"}
                        emit({"type": "change", "change": c})
                    if not rows:
                        emit({"type": "ping"})
        except (BrokenPipeError, ConnectionResetError):
            pass
        except Exception as ex:
            try:
                emit({"type": "error", "error": f"{type(ex).__name__}: {ex}"})
            except Exception:
                pass

    def do_GET(self):
        self._handle("GET")

    def do_POST(self):
        self._handle("POST")

    def do_DELETE(self):
        self._handle("DELETE")


def main():
    global DB, EMB
    DB = connect()
    EMB = get_embedder()
    if is_offline(DB):
        STATE["mode"] = "offline in-memory stand-in (POC_OFFLINE=1): for rehearsal only"
    else:
        for i in range(90):                # docker compose up may still be starting (first start ~1 min)
            try:
                DB.command("ping")
                break
            except Exception as ex:
                err = ex
                if i == 0:
                    print("waiting for MongoDB ...")
                time.sleep(2)
        else:
            sys.exit(f"Cannot reach MongoDB at {os.environ.get('MONGODB_URI', 'mongodb://localhost:27017')}: {err}\n"
                     f"Start it with `docker compose up -d` (or set MONGODB_URI to an Atlas cluster).")
        hello = DB.client.admin.command("hello")
        STATE["mode"] = f"MongoDB {DB.client.server_info().get('version')} · db {DB.name}" + \
                        (" · replica set (change streams on)" if hello.get("setName") else " · standalone (no change streams)")
        ensure_indexes(DB)
    if DB.sources.count_documents({}) == 0 or not WORKSPACE.exists():
        print("Empty database / library: loading docs/v1 as of 2026-10-20 ...")
        run_id, stats = reset_library()
        print(f"  {stats['sources']} docs, {stats['edge_added']} edges, {stats['chunks']} chunks in {stats['durationMs']} ms")
    else:
        try:
            reembed_if_needed()
        except Exception as ex:            # e.g. embedding endpoint key/network problem: fall back so the demo still runs
            print(f"  ! re-embedding with {EMB.name} failed ({ex}); falling back to local hash embedder")
            EMB = HashEmbedder()
            EMB.note = f"embedding endpoint failed during re-embed: {str(ex)[:140]}"
            reembed_if_needed()
        ensure_search_indexes()
    threading.Thread(target=llm_probe, daemon=True).start()
    port = int(os.environ.get("PORT", "8000"))
    print("\n  PROTOTYPE - not production ready (no auth, no TLS). See PROTOTYPE-NOTICE.md.")
    print(f"\n  Enterprise Context prototype on http://localhost:{port}\n  {STATE['mode']}\n  search: {STATE['search']}"
          f"\n  embedder: {EMB.describe()}\n  LLM: {'checking …' if llm_config()[0] else 'off (retrieval only)'}\n")
    host = os.environ.get("HOST", "127.0.0.1")   # loopback by default: the prototype has no authentication
    ThreadingHTTPServer((host, port), H).serve_forever()


if __name__ == "__main__":
    main()
