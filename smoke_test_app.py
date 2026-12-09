#!/usr/bin/env python3
"""End-to-end smoke test of the running web app (works against real MongoDB or POC_OFFLINE=1).
   python app.py            # terminal 1
   python smoke_test_app.py # terminal 2   (WARNING: edits the library and RESETS the demo at the end)
Covers: library, entity search/view, impact ($graphLookup), quality, v2 drop + ingest, stale + conflicts, time travel,
version diffs, an SME edit that resolves a conflict, invalid YAML, a deleted doc, a new uploaded doc, ask, change feed."""
import argparse, json, os, sys, urllib.request, urllib.parse, time, threading
ap = argparse.ArgumentParser(); ap.add_argument("--url", default="http://localhost:" + os.environ.get("PORT", "8000")); A = ap.parse_args()
B = A.url.rstrip("/")
os.chdir(os.path.dirname(os.path.abspath(__file__)))
def call(path, body=None, method=None):
    req = urllib.request.Request(B + path, data=json.dumps(body).encode() if body is not None else None,
                                 headers={"Content-Type": "application/json"}, method=method or ("POST" if body is not None else "GET"))
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read())
    except urllib.error.HTTPError as e:
        return e.code, json.loads(e.read())
ok = 0; bad = 0
def check(name, cond, info=""):
    global ok, bad
    ok += bool(cond); bad += (not cond)
    print(("PASS " if cond else "FAIL ") + name + ("" if cond else f"  -> {str(info)[:300]}"))

# SSE listener in background
events = []
def sse():
    with urllib.request.urlopen(B + "/api/events", timeout=120) as r:
        for line in r:
            if line.startswith(b"data:"):
                events.append(json.loads(line[5:]))
threading.Thread(target=sse, daemon=True).start()

s, st = call("/api/status"); check("status", s == 200 and st["overview"]["sources"] == 20 and st["pending"] == 0, st)
s, html = 200, urllib.request.urlopen(B + "/").read().decode(); check("index.html served", "app.js" in html)
check("app.js served", b"drawColumns" in urllib.request.urlopen(B + "/app.js").read())
s, lib = call("/api/library"); check("library 20 files, all unchanged", len(lib["files"]) == 20 and all(f["status"] == "unchanged" for f in lib["files"]), lib["files"][:2])
check("real docs flagged not simulated", sum(1 for f in lib["files"] if f["simulated"] is False) == 4, [f["path"] for f in lib["files"] if not f["simulated"]])
s, e = call("/api/entities?q=ucl"); check("entity search", e[0]["id"] == "product:ucl", e)
s, v = call("/api/entity?id=product%3Aucl"); check("entity view UCL has MANAGER_REVIEW_ON claims", sum(1 for x in v["out"] if x["rel"] == "MANAGER_REVIEW_ON") == 3)
s, im = call("/api/impact?id=status%3Arefer&hops=3"); check("impact refer: 9 dependants, edges for drawing, pipeline", len(im["impacted"]) == 9 and im["edges"] and im["pipeline"][1].get("$graphLookup"), (len(im["impacted"])))
s, im4 = call("/api/impact?id=status%3Arefer&hops=4"); check("4 hops >= 3 hops", len(im4["impacted"]) >= 9)
s, q = call("/api/quality"); check("quality v1: 0 conflicts, 3 flows, 5 transport", len(q["conflicts"]) == 0 and len(q["flows"]) == 3 and len(q["transport"]) == 5, {k: len(v) for k, v in q.items()})
s, d = call("/api/doc?path=platforms%2Ffcu_Manager.yaml"); check("doc read", s == 200 and "managerReviewTriggers" in d["content"] and d["versions"][0]["version"] == 1)

# apply the v2 drop and ingest
s, r = call("/api/drop", {"name": "v2"}); check("drop v2 copied 3", len(r["copied"]) == 3, r)
s, lib = call("/api/library"); check("3 pending modified", sum(1 for f in lib["files"] if f["status"] == "modified") == 3)
s, df = call("/api/diff?path=enterprise%2Fproduct_catalogue.md"); check("diff library vs ingested shows Gold Loan PILOT", any("PILOT" in l and l.startswith("+") for l in df["diff"]), df["diff"][:8])
s, r = call("/api/ingest", {"asOf": "2026-11-20"}); check("ingest v2: 3 docs", r["stats"]["sources"] == 3 and r["stats"]["modified"] == 3, r)
rid = r["runId"]
s, run = call(f"/api/run?id={rid}"); check("run detail: stale fcu_Manager + impacts", any(x["stillAssertedBy"] == ["platforms/fcu_Manager.yaml"] for x in run["stale"]) and run["impacts"], run["stale"])
s, q = call("/api/quality"); check("quality v2: UCL conflict + topic drift 2 + code drift 1", len(q["conflicts"]) == 1 and len(q["topicDrift"]) == 2 and len(q["codeDrift"]) == 1, {k: len(v) for k, v in q.items()})
s, v = call("/api/entity?id=product%3Agold-loan&asOf=2026-11-01"); check("time travel gold loan planned", any(x["rel"] == "LIFECYCLE" and x["dst"] == "lifecycle:planned" for x in v["out"]))
s, v = call("/api/entity?id=product%3Agold-loan"); check("now gold loan pilot + history", any(x["dst"] == "lifecycle:pilot" for x in v["out"]) and v["history"])
s, df = call("/api/diff?path=enterprise%2Fproduct_catalogue.md&a=1&b=2"); check("version diff v1->v2", any("Refer" in l for l in df["diff"]))
s, q01 = call("/api/quality?asOf=2026-11-01"); check("quality as of 2026-11-01: no conflicts", len(q01["conflicts"]) == 0, q01["conflicts"])

# a user edit: SME fixes fcu_Manager.yaml (removes Refer for UCL) -> conflict disappears, edge closes
s, d = call("/api/doc?path=platforms%2Ffcu_Manager.yaml")
txt = d["content"]
old = '''    - product: "PL & UCL"
      managerReviewTriggers: [Suspect Fraud, Negative, Refer]
      noManagerReview: [Positive]'''
assert old in txt, "anchor not found"
new = '''    - product: "PL"
      managerReviewTriggers: [Suspect Fraud, Negative, Refer]
      noManagerReview: [Positive]
    - product: "UCL"
      managerReviewTriggers: [Suspect Fraud, Negative]
      noManagerReview: [Refer, Positive]'''
s, r = call("/api/doc", {"path": "platforms/fcu_Manager.yaml", "content": txt.replace(old, new)}); check("save edited doc", r.get("ok"), r)
s, r = call("/api/ingest", {}); check("ingest edit: 1 modified", r["stats"]["modified"] == 1, r["stats"])
s, run = call(f"/api/run?id={r['runId']}")
check("UCL Refer edge closed after SME fix", any(c["change"] == "edge_closed" and c["key"] == "product:ucl|MANAGER_REVIEW_ON|status:refer" for c in run["changes"]), [c["key"] for c in run["changes"]][:10])
s, q = call("/api/quality"); check("conflict resolved", len(q["conflicts"]) == 0, q["conflicts"])

# bad YAML: error reported, last good version kept
s, r = call("/api/doc", {"path": "platforms/leo.yaml", "content": "name: [broken"}); check("save rejects invalid YAML", r.get("ok") is False and "YAML" in r["error"], r)
open(os.environ.get("POC_WORKSPACE", "workspace") + "/platforms/leo.yaml", "a").write("\n  bad: [unclosed\n")   # edited outside the app
s, r = call("/api/ingest", {}); check("ingest reports parse error, no deletion", r["stats"]["errors"] and r["stats"]["deleted"] == 0, r["stats"])
s, v = call("/api/entity?id=platform%3Aleo"); check("LEO edges kept", len(v["out"]) > 0)

# delete a doc -> its edges lose evidence
s, r = call("/api/doc?path=incidents%2FINC-FCU-2026-0915_postmortem.md", method="DELETE"); check("delete doc", r.get("ok"))
s, r = call("/api/ingest", {}); check("ingest deletion", r["stats"]["deleted"] == 1, r["stats"])
s, v = call("/api/entity?id=incident%3Ainc-fcu-2026-0915"); check("incident entity has no open outgoing edges", len(v["out"]) == 0, len(v["out"]))

# new uploaded doc linking things by one line
s, r = call("/api/doc", {"path": "meetings/mom_gold_followup_2026-11-22.txt", "content": "# MOM: Gold Loan follow-up (SIMULATED)\nDate: 2026-11-22\nDECISION D1: Gold Loan manager review triggers are Suspect Fraud and Negative.\nAI-1: LEO team to build gold purity triggers before pilot go-live.\n"})
s, r = call("/api/ingest", {}); check("ingest new doc", r["stats"]["new"] == 1, r["stats"])
s, v = call("/api/entity?id=product%3Agold-loan"); check("gold loan linked from new MOM", any("mom_gold_followup" in x["src"] or "mom-2026-11-22" in x["src"] for x in v["in"]), [x["src"] for x in v["in"]][:12])

s, a = call("/api/ask", {"q": "Which Agency statuses send a UCL case to FCU Manager review?"})
check("ask returns passages+facts", a["passages"] and a["graph_facts"], list(a))
s, st = call("/api/status")
if st.get("llm"):
    check("LLM answer (no error)", a["answer"] and not a["answer"].get("error") and a["answer"].get("text"), a["answer"])
else:
    check("no LLM configured -> no answer", a["answer"] is None, a["answer"])
print(f"   search: {st['search']}\n   embeddings: {st['embedder']}\n   LLM: {st.get('llmInfo')}\n   ask retrieval: {a.get('retrieval')}")
s, r = call("/api/entity?id=nope%3Ax"); check("404 unknown entity", s == 404)
s, r = call("/api/doc", {"path": "../evil.txt", "content": "x"}); check("path traversal blocked", s == 400, r)
time.sleep(2.5)
check("SSE delivered hello + change events", any(e["type"] == "hello" for e in events) and sum(e["type"] == "change" for e in events) > 10, len(events))
s, r = call("/api/reset", {}); check("reset", r["stats"]["sources"] == 20)
s, lib = call("/api/library"); check("after reset all unchanged", all(f["status"] == "unchanged" for f in lib["files"]) and len(lib["files"]) == 20)
print(f"\n{ok} passed, {bad} failed")
sys.exit(1 if bad else 0)
